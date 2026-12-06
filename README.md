# Sluice

**An AI-based data access platform for biosecurity research.**

INFO 698 Capstone, University of Arizona · Abhishek Mohandas · Advisor: Dr. Dalal Alharthi · Instructor: Dr. Nitika Sharma

---

## What Sluice does

A governed, AI-assisted data access platform for biosecurity research that enforces tier-based, least-privilege access and audits every data use, keeping sensitive data secure, compliant and accountable, without building and maintaining dedicated data management teams.

Sluice serves three kinds of users:

- **Visitors** (no sign-in) explore what data exists through the catalog and a chat assistant that only sees metadata.
- **Researchers** request access, build views over the tables and columns they were granted, receive an API key for each view, and ask a data assistant about their own views.
- **Administrators** review access requests with a risk report, review drift and collusion flags, and approve enforcement actions.

## Our solution

A tier-based access to sensitive biosecurity data through API-mediated delivery, eliminating the need to expose underlying data.

- **Access:** Enforces tier-based, table- and field-level permissions through dynamically provisioned API endpoints.
- **Behavioral Monitoring:** Identifies anomalous activity, access drift, and potential collusion through continuous monitoring.
- **AI-Powered Assistance:** Provides a clearance-aware chatbot for natural-language data discovery within authorized access boundaries.
- **Security:** Implements three-layer guardrails for PII redaction, prompt-injection defense, scope enforcement, deterministic execution policies and output validation.

## Architecture

The guiding rule is **models propose, deterministic code decides**. A language model may suggest a plan, a SQL query or a view, but only fixed rules (grants, column tiers, the SQL firewall, row limits) decide what runs.

How a request flows:

1. **Client:** the React web app sends the request with the user's sign-in token (visitor, researcher or admin).
2. **Control plane:** the API checks the token and rate limits, runs the input guardrails (a blocked message returns HTTP 451), and the agent gateway allows only the actions that role and request state permit.
3. **AI agent layer:** the planner routes the request to a sub-agent (query, view, map builder, judge, explainer, admin). Every model call goes through the LiteLLM gateway, which picks the model and falls back to a second one if the first fails.
4. **Checks before data:** a judge model reviews the plan, then the SQL firewall parses the SQL and allows only read-only queries over granted columns, with a row limit.
5. **Governed data plane:** PostgreSQL holds the control plane (users, grants, views, API keys, audit log) and, in a separate database, the research data. Qdrant holds catalog and profile embeddings, and Redis holds caches and rate-limit counters. Researchers' applications read data only through their view's API key.
6. **Governance and monitoring:** the worker processes queued events and scheduled jobs, runs the drift rules (R1–R10) and collusion rules (C1–C10), and raises flags and risk reports for admin review.

**Models (primary, then fallback), set in `infra/litellm/llm_gateway.yaml`:**

| Route | Used for | Primary | Fallback |
|---|---|---|---|
| planner, sql, necessity | Planning, text to SQL, view proposals, necessity checks | gpt-6.1-sol | gpt-6.1-terra |
| answer, explainer, copilot | Answers and plain-language explanations | gpt-6.1-terra | gpt-6-luna |
| map_builder, profiler | Researcher knowledge maps and profiles | gpt-6.1-terra | gpt-5.4-mini |
| guardrail, intent | Judge checks and intent extraction | gpt-6-luna | gpt-4o-mini |
| embedding | Catalog and profile vectors | text-embedding-3-small | none |

**Tech stack:** Python 3.12+, FastAPI, SQLAlchemy, Alembic, PostgreSQL 16, Qdrant, Redis, LiteLLM, Langfuse (optional tracing), React with TypeScript and Vite, Docker Compose, pytest, Vitest and Ruff.

## Prerequisites

- **Python 3.12 or newer**
- **Node.js 20 or newer** (with npm)
- **Docker Desktop**, running
- **Git**
- An **OpenAI API key**, used by the LiteLLM gateway

The commands below are for **Windows PowerShell**, run from the project root. Where a `make` shortcut exists (macOS, Linux or Git Bash), it is shown as a comment.

## Step-by-step setup

### 1. Get the code

```powershell
 git clone https://github.com/itsabhishekm/Sluice_AI_Based_Data_Access_Platform.git"
```

### 2. Create a virtual environment and install the packages

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt        # make install
```

`requirements-dev.txt` installs the runtime packages, the test tools and the platform's own packages (the ten shared packages plus the API and worker) in editable mode, so the code you change is the code that runs. On a server, use `requirements.txt` instead.

### 3. Create your `.env` file

```powershell
Copy-Item .env.example .env
```

Open `.env` and fill in at least:

| Setting | What to put |
|---|---|
| `OPENAI_API_KEY` | Your OpenAI key (only LiteLLM reads it) |
| `LITELLM_MASTER_KEY` and `SLUICE_LLM_GATEWAY_KEY` | The same random string in both |
| `SLUICE_AUTH_SECRET` | 32 or more random bytes, for example the output of `openssl rand -hex 32` |
| `SLUICE_IDENTITY_HASH_KEY` and `SLUICE_TERM_HASH_KEY` | 32 or more random bytes each (needed for collusion monitoring) |
| `SLUICE_ENV` | `demo` on a demo or development machine (required by the demo data script) |
| `LANGFUSE_*` | Optional, for tracing |

The database, Redis, Qdrant and gateway URLs already match the local Docker setup.

### 4. Load the settings into the window

```powershell
. .\scripts\load_env.ps1
```

Run this in **every new PowerShell window** you open for Sluice.

### 5. Start the services

```powershell
docker compose -f infra/docker-compose.yml up -d     # make up
```

This starts PostgreSQL, Redis, Qdrant and the LiteLLM gateway. The first time only, create the research data database:

```powershell
docker exec deploy-postgres-1 psql -U sluice -c "CREATE DATABASE sluice_data;"
```

### 6. Create the database schema

```powershell
cd database\migrations
alembic -c alembic.ini upgrade head                  # make migrate
cd ..\..
```

Run this again whenever you pull changes that add a migration.

### 7. Load the demo data and the catalog search index

```powershell
python scripts\demo_mock.py --yes
python scripts\index_catalog.py
```

`demo_mock.py` erases and reseeds the platform with mock biosecurity data and demo accounts, and prints the accounts. It refuses to run unless `SLUICE_ENV` is `demo`, `dev` or `test`. `index_catalog.py` loads the visitor-visible catalog into Qdrant.

### 8. Start the API, the worker and the web app

Open three PowerShell windows, run `.\.venv\Scripts\Activate.ps1` and `. .\scripts\load_env.ps1` in each, then:

```powershell
# Window 1: API on http://localhost:8000
uvicorn sluice_api.server:app --reload --app-dir apps/api

# Window 2: background worker (events, scheduled jobs, drift and collusion)
python -m sluice_worker

# Window 3: web app on http://localhost:5173
cd apps\web
npm install          # first time only
npm run dev
```

### 9. Sign in

Open **http://localhost:5173**.

- **Visitor:** no sign-in needed.
- **Admin:** `priya.raman@sluice.example`
- **Researcher:** `elena.marquez@lakeshore-university.example`

All demo accounts share the password `demo-password-123`, unless you set `DEMO_PASSWORD` in `.env`. The full list of accounts is printed by step 7.

### 10. Run the tests (optional)

The database tests **erase** the database they point at, so give them their own databases:

```powershell
docker exec deploy-postgres-1 psql -U sluice -c "CREATE DATABASE sluice_test;"
docker exec deploy-postgres-1 psql -U sluice -c "CREATE DATABASE sluice_test_data;"
$env:SLUICE_TEST_DATABASE_URL = "postgresql+psycopg://sluice:sluice@localhost:5432/sluice_test"
$env:SLUICE_TEST_DATA_DB = "sluice_test_data"

pytest -q                                             # backend tests        (make test)
ruff check .                                          # lint                 (make lint)
python tools\architecture-check\check_boundaries.py   # package boundaries   (make boundaries)
cd apps\web; npm test; cd ..\..                       # frontend tests
```

Logs are written to `logs/api.log` and `logs/worker.log` (with JSON copies in `.jsonl`).

## Folder structure

```
Biosecurity Code - Final/
├── apps/                      Runnable applications
│   ├── api/                   FastAPI service: routes, sign-in, wiring (sluice_api)
│   ├── worker/                Background worker: outbox events and scheduled jobs (sluice_worker)
│   └── web/                   React + TypeScript web app (Vite)
├── packages/                  Shared Python packages, one job each
│   ├── core/                  Errors, logging, sign-in tokens, settings (sluice_core)
│   ├── contracts/             Pydantic models shared by every part (sluice_contracts)
│   ├── database/              Control-plane database access: access, views, keys, monitor, outbox, demo data (sluice_database)
│   ├── ai_gateway/            LLM gateway client, model fallbacks, agent catalog, embeddings, tracing (sluice_ai_gateway)
│   ├── agents/                Planner, query analyzer, view agent, admin and visitor assistants, explainers (sluice_agents)
│   ├── guardrails/            Input, scope, plan and output checks (sluice_guardrails)
│   ├── sql_firewall/          Parses SQL and allows only read-only queries over granted columns (sluice_sql_firewall)
│   ├── view_builder/          Validates view definitions and builds their SQL (sluice_view_builder)
│   ├── risk_scoring/          Risk index and report for access requests (sluice_risk_scoring)
│   └── monitoring/            Drift (R1–R10) and collusion (C1–C10) rules (sluice_monitoring)
├── database/
│   ├── migrations/            Alembic migrations: versions/ and the SQL files in ddl/
│   └── tests/                 Migration and database permission tests
├── infra/
│   ├── docker-compose.yml     PostgreSQL, Redis, Qdrant and LiteLLM
│   └── litellm/               Model routes (llm_gateway.yaml) and agent permissions (agent_catalog.yaml)
├── scripts/                   Demo data, catalog indexing, loading .env in PowerShell
├── tools/architecture-check/  Checks that packages only import what they are allowed to
├── evals/                     Evaluation datasets, scenarios and the SQL accuracy harness
├── docs/                      Project documents
│   └── deliverables/          Proposal, final report and iShowcase poster
├── logs/                      Log files written at run time
├── requirements.txt           Runtime packages
├── requirements-dev.txt       Runtime packages plus test and lint tools
├── pyproject.toml             Shared tool settings (pytest, Ruff)
└── Makefile                   Shortcuts: install, up, migrate, test, lint, boundaries, demo
```

## Documentation

For more detailed information, please see the project documents in [`docs/deliverables/`](docs/deliverables/):

- [Project proposal](docs/deliverables/Sluice_AI_Based_Data_Access_Platform_TCP_for_Biosecurity_Research_Project_Proposal.pdf): the problem, objectives and plan
- [Final report](<docs/deliverables/Sluice An AI-Based Data Access Platform for Biosecurity Research report.docx>): problem, related work, design, implementation, evaluation and results
- [iShowcase poster](docs/deliverables/Sluice_iShowcase_Poster.pptx)

## Project background

Sluice brings together two capstone research directions. The first, *"Can We Trust Our New AI Collaborators? Verifying the Integrity of Agentic Intelligence,"* asks whether the outputs and actions of AI agents can be verified before they are relied upon. The second, *"Can AI Know When a Researcher Crosses the Line? Agentic AI for Secure Access to Sensitive Biological Research,"* asks how AI can help govern access to sensitive biological data and recognize when a researcher's activity moves beyond its approved purpose.

The project began under the first direction and, in consultation with the advisor, was broadened to integrate the second, as the two address complementary sides of the same problem: AI agents can only be trusted with sensitive data if their work is verified, and access to that data can only be governed at scale with agents that are trustworthy. Sluice therefore combines both. Its judge models, guardrails and deterministic enforcement keep agent decisions verifiable, while its tiered access controls and drift and collusion monitoring govern how researchers use sensitive biological data.

## Acknowledgements

Built for INFO 698 (Capstone) at the University of Arizona, under the guidance of Dr. Dalal Alharthi.
