# Tools

- `architecture-check/`: `check_boundaries.py` enforces the architecture rules (only `packages/ai_gateway` may import model libraries; only `packages/database` and `packages/sql_firewall` may import database drivers; no package imports `evals`). Run with `make boundaries`.
