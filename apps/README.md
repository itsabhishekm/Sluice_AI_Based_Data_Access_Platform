# Apps

The three programs you run.

- `api/`: FastAPI service (sign-in, chat, access requests, admin, data reads)
- `worker/`: background jobs (outbox, drift and collusion batches, schedulers). Start with `python -m sluice_worker`
- `web/`: React + TypeScript front end (`npm run dev`)
