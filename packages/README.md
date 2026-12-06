# Packages

Shared Python libraries. Apps import these; they do not import apps. Each folder is one installable package named `sluice-<folder>`, imported as `sluice_<folder>`.

| Folder | Python package | What it does |
|---|---|---|
| `core` | `sluice_core` | Errors, sign-in, rate limits, logging |
| `contracts` | `sluice_contracts` | Shared data schemas: errors, events, model outputs, views |
| `database` | `sluice_database` | All database workflows |
| `ai_gateway` | `sluice_ai_gateway` | LLM, embedding and tracing access; the only package that reaches a model |
| `agents` | `sluice_agents` | The planner and its sub-agents |
| `guardrails` | `sluice_guardrails` | Input, scope, plan and output checks |
| `sql_firewall` | `sluice_sql_firewall` | SQL allow-list and read-only query runner |
| `view_builder` | `sluice_view_builder` | Column-level view definitions |
| `risk_scoring` | `sluice_risk_scoring` | Access-request risk report |
| `monitoring` | `sluice_monitoring` | Drift (R1–R10) and collusion (C1–C10) rules |

Boundary rules are checked by `make boundaries` (`tools/architecture-check/check_boundaries.py`).
