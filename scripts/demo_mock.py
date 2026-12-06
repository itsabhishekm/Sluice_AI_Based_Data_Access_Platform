#!/usr/bin/env python3
"""Fill a demo system with a full set of mock data. DESTRUCTIVE: it empties the control plane and the demo data first.

  SLUICE_ENV=demo SLUICE_DATABASE_URL=... SLUICE_DATA_DATABASE_URL=... [DEMO_PASSWORD=...] python scripts/demo_mock.py --yes

What you get: 2 admins and 10 researchers, a catalog of 2 databases and 4 tables with synthetic rows in the data plane, approved access
with knowledge maps, 9 saved views (all built, 8 with an API key), chat history, requests in every state (submitted, more information
asked, declined and appealed), 2 open drift flags and 1 open collusion flag. Everything goes through the platform's own functions
(requests, decisions, profiler, maps, view builds, drift rules), so the screens show what real use would show.
All values are made up. Nothing here is real data.
"""
import argparse
import os
import sys

from sluice_database import demo_mock
from sluice_database.engine import make_engine
from sluice_worker import handlers

SAFE_ENVS = {"demo", "dev", "test"}
DEFAULT_PASSWORD = "demo-password-123"   # for demo systems only: this tool refuses to run unless SLUICE_ENV is demo, dev or test


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="confirm that you want the data erased")
    args = ap.parse_args(argv)
    if os.environ.get("SLUICE_ENV", "") not in SAFE_ENVS:
        print(f"refusing to run: SLUICE_ENV must be one of {sorted(SAFE_ENVS)}", file=sys.stderr)
        return 2
    if not args.yes:
        print("this erases the platform's data. Run again with --yes.", file=sys.stderr)
        return 2
    if not (os.environ.get("SLUICE_DATABASE_URL") and os.environ.get("SLUICE_DATA_DATABASE_URL")):
        print("set SLUICE_DATABASE_URL and SLUICE_DATA_DATABASE_URL", file=sys.stderr)
        return 2
    password = os.environ.get("DEMO_PASSWORD") or DEFAULT_PASSWORD   # a fixed demo password, so the web login helper can fill it in
    with make_engine(os.environ["SLUICE_DATABASE_URL"]).begin() as c:
        out = demo_mock.seed_mock(c, make_engine(os.environ["SLUICE_DATA_DATABASE_URL"]), password, handlers)
    print("mock data written. Accounts (same password for all):")
    for e in out["users"]:
        print(f"  {e}")
    print(f"password: {password}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
