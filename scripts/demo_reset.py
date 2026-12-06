#!/usr/bin/env python3
"""Reset the platform to a clean demo state. DESTRUCTIVE: it empties the control plane and the demo data.

  SLUICE_ENV=demo SLUICE_DATABASE_URL=... [SLUICE_DATA_DATABASE_URL=...] [DEMO_PASSWORD=...] scripts/demo-reset --yes

It refuses to run unless SLUICE_ENV is demo, dev or test, and unless --yes is given. The password for all demo accounts comes from
DEMO_PASSWORD (at least 12 characters), or a random one is made and printed once.
"""
import argparse
import os
import secrets
import sys

from sluice_database import demo
from sluice_database.engine import make_engine

SAFE_ENVS = {"demo", "dev", "test"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="confirm that you want the data erased")
    args = ap.parse_args(argv)
    env = os.environ.get("SLUICE_ENV", "")
    if env not in SAFE_ENVS:
        print(f"refusing to run: SLUICE_ENV is {env!r}, it must be one of {sorted(SAFE_ENVS)}", file=sys.stderr)
        return 2
    if not args.yes:
        print("this erases the platform's data. Run again with --yes.", file=sys.stderr)
        return 2
    url = os.environ.get("SLUICE_DATABASE_URL")
    if not url:
        print("set SLUICE_DATABASE_URL", file=sys.stderr)
        return 2
    password = os.environ.get("DEMO_PASSWORD") or secrets.token_urlsafe(12)
    engine = make_engine(url)
    with engine.begin() as c:
        out = demo.reset_control(c, password)
    if os.environ.get("SLUICE_DATA_DATABASE_URL"):
        with make_engine(os.environ["SLUICE_DATA_DATABASE_URL"]).begin() as c:
            demo.reset_data(c)
    print("demo reset done. Accounts (same password for all):")
    for email in out["users"]:
        print(f"  {email}")
    if not os.environ.get("DEMO_PASSWORD"):
        print(f"password: {password}   (shown once)")
    print("view_max_rows and throttle_factor were set to demo values only where they were still unset.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
