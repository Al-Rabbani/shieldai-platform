"""A commit drops the tenant, so a script that commits and then keeps querying reads nothing.

This trap has now been found FIVE times in this repository (M1's OWASP scanner, M6's retest sweep,
the pentest agent's own loop, the A1 runner, and the alert path), and every time it looked like good
news: a FORCE-RLS read on an unbound session returns zero rows and succeeds, so "no findings", "no
authorised targets" and "no drift" are what a blind query reports. It is the single most expensive
mistake in this codebase and the only reason it was caught before was somebody reading the file.

`bind_tenant` is TRANSACTION-LOCAL (set_config with is_local=false on a NullPool connection, so it is
gone at the next checkout), and a commit ends the transaction. `use_tenant` is the engine-level begin
listener that rebinds every transaction and is the correct tool for anything that commits more than
once. So the rule is mechanical:

    after a commit, the tenant is gone until something rebinds it

This test reads the AST of every script that opens a SQLAlchemy session and applies that rule, walking
branches properly so an early `return` after a commit (drift_scan.py's capture-and-exit path) is not
mistaken for a script that keeps querying.

WHAT IT DOES NOT COVER: a script whose whole body delegates to a library function that binds internally
(retest_sweep -> retest_sweeper, slo_check -> slo_api.build_report) has no commit of its own to check,
and a script that never binds at all but reads as a superuser through psql is a different (deliberate)
pattern. Neither is flagged here; the DSN-psycopg guard in tests/test_autonomy_rls_binding.py covers the
second family.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH = [ROOT / "apps/api", ROOT / "scripts/ops"]

BIND_NAMES = {"bind_tenant", "bind", "use_tenant", "rebind_tenant"}
SESSION_HINTS = ("async_session_factory", "SessionLocal", "sessionmaker")
TERMINATORS = {"exit", "abort"}


class _Walk:
    """Ordered walk of a function body, tracking whether a commit has dropped the tenant.

    The rule is deliberately narrow: flag a query only when a COMMIT has already happened on this path
    and nothing has rebound the tenant since. That is the five-time bug exactly. A query issued before
    any bind at all is a different question (provision_assessment_sandbox.py opens a session in the
    registration context on purpose, where no tenant exists yet) and is not flagged here.
    """

    def __init__(self, session_vars: set[str] | None = None) -> None:
        self.violations: list[tuple[int, str]] = []
        self.session_vars = session_vars or set()
        self.unbound_writes: list[tuple[int, str]] = []

    # -- event classification -------------------------------------------------
    @staticmethod
    def _call_name(node: ast.Call) -> str:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return ""

    @classmethod
    def _sql_text(cls, node: ast.Call) -> str:
        """The SQL, including when it is wrapped in text("...") or select(...)."""
        for arg in node.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                return arg.value
            if isinstance(arg, ast.JoinedStr):
                return "".join(v.value for v in arg.values if isinstance(v, ast.Constant))
            if isinstance(arg, ast.Call):
                inner = cls._sql_text(arg)
                if inner:
                    return inner
        return ""

    def _is_bind(self, node: ast.Call) -> bool:
        if self._call_name(node) in BIND_NAMES:
            return True
        # The bind itself is often an inline set_config.
        return "set_config" in self._sql_text(node) and "gds.tenant_id" in self._sql_text(node)

    def _is_commit(self, node: ast.Call) -> bool:
        return self._call_name(node) == "commit"

    def _is_query(self, node: ast.Call) -> bool:
        return self._call_name(node) in {"execute", "scalars", "executemany", "fetchone", "fetchall"}

    def _call(self, call: ast.Call, lineno: int, bound: bool, committed: bool):
        if self._is_bind(call):
            return True, committed
        if self._is_commit(call):
            return False, True
        if self._is_query(call):
            sql = self._sql_text(call).lstrip().upper()
            if committed and not bound:
                self.violations.append((lineno, sql[:80]))
            # A blind DELETE or UPDATE is worse than a blind read: it matches no rows and commits
            # anyway, so the caller is told the cleanup happened. This is how prove:// reservations
            # would have survived every proof run and kept counting against the concurrency limit.
            elif not bound and sql.startswith(("DELETE", "UPDATE")):
                self.unbound_writes.append((lineno, sql[:80]))
        return bound, committed

    # -- walk -----------------------------------------------------------------
    def body(self, statements: list[ast.stmt], bound: bool, committed: bool = False):
        """Walk statements in order. Returns (bound, committed, whether this path terminates)."""
        for node in statements:
            result = self._statement(node, bound, committed)
            if result is not None:
                bound, committed, stops = result
                if stops:
                    return bound, committed, True
        return bound, committed, False

    @staticmethod
    def _unwrap(value):
        """`await db.execute(...)` is an Await wrapping the Call, not a Call.

        This is not a detail: the first version of this guard tested `isinstance(value, ast.Call)`
        directly, so it never saw a single awaited statement, never saw the commit, and passed the
        whole tree for the wrong reason. test_the_guard_actually_catches_the_trap is what caught it.
        """
        while isinstance(value, (ast.Await, ast.Expr)):
            value = value.value
        return value

    def _statement(self, node: ast.stmt, bound: bool, committed: bool):
        if isinstance(node, (ast.Return, ast.Raise)):
            return bound, committed, True
        if isinstance(node, ast.Expr):
            call = self._unwrap(node.value)
            if isinstance(call, ast.Call):
                return self._call(call, node.lineno, bound, committed) + (False,)
            return bound, committed, False
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            call = self._unwrap(node.value)
            if not isinstance(call, ast.Call):
                return bound, committed, False
            return self._call(call, node.lineno, bound, committed) + (False,)

        if isinstance(node, ast.AsyncWith):
            inner = bound
            for item in node.items:
                call = item.context_expr
                if isinstance(call, ast.Call) and self._call_name(call) in {"use_tenant", "tenant"}:
                    inner = True
            end, end_c, stops = self.body(node.body, inner, committed)
            return (bound, committed, True) if stops else (end, end_c, False)

        if isinstance(node, ast.With):
            end, end_c, stops = self.body(node.body, bound, committed)
            return (bound, committed, True) if stops else (end, end_c, False)

        if isinstance(node, ast.If):
            # A branch that terminates cannot reach what follows, so the state after the `if` is the
            # state before it. That is what keeps drift_scan's capture-then-return path from looking
            # like a script that committed and kept querying.
            end, end_c, stops = self.body(node.body, bound, committed)
            after_b, after_c = (bound, committed) if stops else (end, end_c)
            if node.orelse:
                e2, c2, s2 = self.body(node.orelse, bound, committed)
                if not s2 and not stops:
                    after_b, after_c = e2, c2
            return after_b, after_c, False

        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            end, end_c, stops = self.body(node.body, bound, committed)
            return ((bound, committed, False) if stops else (end, end_c, False))

        if isinstance(node, ast.Try):
            end, end_c, stops = self.body(node.body, bound, committed)
            after_b, after_c = (bound, committed) if stops else (end, end_c)
            for handler in node.handlers:
                hb, hc, hs = self.body(handler.body, bound, committed)
                if not hs:
                    after_b, after_c = hb, hc
            return after_b, after_c, False

        return bound, committed, False


def _session_vars(tree: ast.AST) -> set[str]:
    """The names that actually hold a SQLAlchemy session, so a raw psycopg cursor is never mistaken
    for one. run_deterministic_scan.py holds ONE psycopg connection for the whole script and binds it
    once at session level, where a commit does NOT drop the setting - flagging that would be noise."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncWith):
            for item in node.items:
                call = item.context_expr
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                        and call.func.id in {"async_session_factory", "SessionLocal"}):
                    target = item.optional_vars
                    if isinstance(target, ast.Name):
                        names.add(target.id)
    return names


def _session_scripts() -> list[pathlib.Path]:
    found = []
    for base in SEARCH:
        for path in sorted(base.glob("*.py")):
            source = path.read_text(errors="ignore")
            if any(hint in source for hint in SESSION_HINTS):
                found.append(path)
    return found


def _violations(path: pathlib.Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(errors="ignore"))
    walk = _Walk(_session_vars(tree))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            walk.body(node.body, False)
    return walk.violations


def _unbound_writes(path: pathlib.Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(errors="ignore"))
    walk = _Walk(_session_vars(tree))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            walk.body(node.body, False)
    return walk.unbound_writes


def test_no_script_writes_through_a_session_it_never_bound():
    offenders = {}
    for path in _session_scripts():
        found = _unbound_writes(path)
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert not offenders, (
        "these DELETE/UPDATE statements run on a session that was never bound, so under FORCE ROW "
        "LEVEL SECURITY they match zero rows and commit anyway: " + repr(offenders))


def test_no_script_queries_after_a_commit_without_rebinding():
    offenders = {}
    for path in _session_scripts():
        found = _violations(path)
        if found:
            offenders[str(path.relative_to(ROOT))] = found
    assert not offenders, (
        "these queries run after a commit without rebinding the tenant, so under FORCE ROW LEVEL "
        "SECURITY they return zero rows and succeed: " + repr(offenders))


def test_the_proof_cleanup_binds_before_it_deletes():
    """pentest_task_reservations is FORCE-RLS: an unbound DELETE removes nothing and still commits."""
    source = (ROOT / "scripts/ops/prove_scan_concurrency.py").read_text()
    body = source.split("async def _cleanup", 1)[1].split("async def ", 1)[0]
    assert "bind_tenant(db, tenant_id)" in body, "the cleanup deletes through an unbound session"
    assert body.index("bind_tenant") < body.index("DELETE FROM pentest_task_reservations")


def test_the_guard_actually_catches_the_trap():
    """A guard that cannot fail is a comment. This is the shape that has cost five incidents."""
    trap = ast.parse(
        "async def main():\n"
        "    await bind_tenant(db, tenant)\n"
        "    await db.execute(text('SELECT 1'))\n"
        "    await db.commit()\n"
        "    await db.execute(text('SELECT 2'))\n"
    )
    walk = _Walk({'db'})
    for node in ast.walk(trap):
        if isinstance(node, ast.AsyncFunctionDef):
            walk.body(node.body, False)
    assert walk.violations, "the guard failed to flag a query after a commit"


def test_the_guard_allows_an_early_return_after_a_commit():
    """drift_scan.py captures a baseline, commits and exits. The path after the `if` never ran."""
    ok = ast.parse(
        "async def main():\n"
        "    await bind_tenant(db, tenant)\n"
        "    if row is None:\n"
        "        await db.execute(text('INSERT 1'))\n"
        "        await db.commit()\n"
        "        return 0\n"
        "    await db.execute(text('SELECT 2'))\n"
        "    await db.commit()\n"
    )
    walk = _Walk({'db'})
    for node in ast.walk(ok):
        if isinstance(node, ast.AsyncFunctionDef):
            walk.body(node.body, False)
    assert not walk.violations, walk.violations


def test_the_guard_accepts_a_rebind_and_a_set_config():
    ok = ast.parse(
        "async def main():\n"
        "    await bind_tenant(db, tenant)\n"
        "    await db.commit()\n"
        "    await db.execute(text(\"SELECT set_config('gds.tenant_id', :t, true)\"))\n"
        "    await db.execute(text('SELECT 2'))\n"
    )
    walk = _Walk({'db'})
    for node in ast.walk(ok):
        if isinstance(node, ast.AsyncFunctionDef):
            walk.body(node.body, False)
    assert not walk.violations, walk.violations
