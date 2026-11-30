#!/usr/bin/env python3
"""A retired account must hold no credential at all, and its retirement must be attributable.

Twenty retired accounts were holding working bcrypt digests. Login already refuses an inactive account at all three
branches, so nothing could authenticate with them - but a disabled row carrying a password hash is still a credential
sitting in a database, one bug away from mattering. The platform's own marker for an unusable credential is '!'.

Each revocation writes an audit row naming the account, so "every retirement is attributable" becomes measurable rather
than assumed.

  python3 retire_account_credentials.py            # dry run
  python3 retire_account_credentials.py --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import asyncpg

USABLE = "password_hash IS NOT NULL AND password_hash NOT IN ('', '!')"


async def main_async(a) -> int:
    dsn = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute("SELECT set_config('gds.tenant_id', $1::text, false)", a.tenant)
        rows = await conn.fetch(
            f"""SELECT id, tenant_id, email, created_at FROM users
                 WHERE NOT is_active AND {USABLE}
                 ORDER BY email"""
            # The STATE is what matters, not whether a record exists: six retired accounts carried a revocation audit
            # row AND a working hash, because the row was written by an earlier run whose neutralisation did not
            # persist. Selecting on the record alone left them holding credentials while the script reported zero.
        )
        print(f"{len(rows)} retired account(s) hold a usable credential and no revocation record")
        for r in rows:
            print(f"  {r['email']}")
            if not a.apply:
                continue
            await conn.execute("UPDATE users SET password_hash = '!' WHERE id = $1", r["id"])
            already = await conn.fetchval(
                "SELECT count(*) FROM audit_events WHERE action = 'user.credential.revoked' "
                "AND detail->>'email' = $1", r["email"])
            if already:
                continue
            await conn.execute(
                """INSERT INTO audit_events (id, tenant_id, user_id, action, detail)
                   VALUES (gen_random_uuid(), $1, $2, 'user.credential.revoked', CAST($3 AS jsonb))""",
                r["tenant_id"], r["id"],
                json.dumps({
                    "email": r["email"],
                    "reason": "account is retired; the credential was removed so a disabled account holds no secret",
                    "previous_algorithm": "bcrypt",
                    "recorded_by": "retire_account_credentials.py",
                }),
            )
        if not a.apply:
            print("dry run - pass --apply to revoke")
        else:
            print(f"revoked {len(rows)} credential(s), each with an audit row")
        remaining = await conn.fetchval(
            f"SELECT count(*) FROM users WHERE NOT is_active AND {USABLE}")
        print(f"retired accounts still holding a credential: {remaining}")
    finally:
        await conn.close()
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--tenant", default=os.environ.get("GDS_TENANT_ID", "2ec10dd0-e48e-4043-8c88-5998ba5e23b0"))
    p.add_argument("--apply", action="store_true")
    return asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
