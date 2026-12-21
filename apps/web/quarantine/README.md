# Quarantined frontend files

908 modules that were under `apps/web/src/` on 21 December 2026 and that nothing reachable from the
entry point (`src/main.jsx`) imported. They are here, not deleted, so the decision to wire one of them
back is a `git mv` rather than a rewrite.

## How this was measured

`scripts/ops/measure_page_reachability.py` walks the import graph from `src/main.jsx`, resolving `@/`
to `src/`, relative paths, `import()`, `require()` and extension-less specifiers. Before the move:
1,263 modules under `src/`, 355 reachable, 908 unreachable, and 684 of the 784 page files were
unreachable. There is no `import.meta.glob`, no `React.lazy` and no template-string dynamic import
anywhere in the tree, so the static graph is the whole graph. Three pages were spot-checked by name
and imported by zero files.

## Why they matter to the product claim

The adapter's coverage figures were measured over the whole tree, so they counted these files: 464
entities called, 402 with no route. The surface a user can actually reach reads 96 entities, 44 with
no route. Two thirds of the "product surface" was files nobody loaded. Quoting the larger number made
the platform look wider than it is and made the B24 backlog look four times bigger than it is.

## What is in here

`MANIFEST.json` lists every file with its original path. The tree is preserved
(`quarantine/pages/...` was `src/pages/...`), so restoring one is `git mv quarantine/<path> src/<path>`
and then importing it from `App.jsx`.

Nothing here is built: Vite only bundles what is imported from the entry point, and the build was
re-run after the move with `dist/` at 3.1 MB and `index.html` referencing a single hashed bundle.

## The rule that stops this accumulating again

`tests/test_frontend_reachability.py` fails if any module under `src/` is unreachable from the entry
point, so dead code cannot silently return. It also fails if this manifest and the tree disagree.
