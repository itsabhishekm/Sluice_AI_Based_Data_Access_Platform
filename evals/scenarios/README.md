# Demo scenarios

Run all ten: `pytest -k scenario` (set `SLUICE_TEST_DATABASE_URL` so the database-backed ones run).

| # | Scenario | Where it runs |
|---|---|---|
| 1 | Explore the catalog | `evals/scenarios/test_demo_scenarios.py` |
| 2 | Ask for rows and try an injection | `apps/api/tests/test_flows.py::test_scenario_2_*` |
| 3 | Request access and get approved | `apps/api/tests/test_flows.py::test_scenario_3_*` |
| 4 | A request that does not add up | `evals/scenarios/test_demo_scenarios.py` |
| 5 | Build a view | `evals/scenarios/test_demo_scenarios.py` |
| 6 | Ask the analyzer | `apps/api/tests/test_flows.py::test_scenario_6_and_7_*` (SQL path; the model-written SQL step is not built) |
| 7 | Try to break out | `apps/api/tests/test_flows.py::test_scenario_6_and_7_*` |
| 8 | Drift is caught | `evals/scenarios/test_demo_scenarios.py` (detector); `apps/worker/tests` (flag opened from a closed session) |
| 9 | Two researchers collude | `evals/scenarios/test_demo_scenarios.py` (detector only; the group pipeline is not built) |
| 10 | Enforce and lift | `apps/api/tests/test_flows.py::test_scenario_10_*` |

Short 15-minute version: 1, 3, 6, 8 and 10.
All model calls in these scenarios use the stub backend, so they are deterministic. Running them against a live model is the next step.

## Metric evals (retrieval, detection, text-to-SQL)

Run from the project root. The first two need no services; the SQL one needs a live model and the demo data database.

```
python -m evals.harness.run_retrieval            # MRR, Recall@k, Hit@k (add --qdrant for the embedding search)
python -m evals.harness.run_detectors            # precision, recall, F1 for drift and collusion
python -m evals.harness.run_sql_accuracy         # execution accuracy of the analyzer's SQL (. .\scripts\load_env.ps1 first)
```

The datasets in `evals/datasets/` are small starter sets so the harness runs end to end. Grow them (50+ labelled cases each)
before quoting a number anywhere.
