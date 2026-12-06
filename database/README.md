# Database

- `migrations/`: the SQL DDL files (`migrations/ddl/`) and the Alembic migrations that run them (`migrations/versions/`). `make migrate` applies them.
- `tests/`: migration and database-role tests. They need `SLUICE_TEST_DATABASE_URL` and wipe that database.
