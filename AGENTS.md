# Job Seeker

Personal job aggregator: collects software engineering Jobs, triages and evaluates them with AI against the owner's Profile, and notifies matches on Telegram.

## Before working

- **Vocabulary**: [GLOSSARY.md](GLOSSARY.md) is the canonical domain language; name code, tables and UI after its terms.
- **Scope**: [docs/PRD.md](docs/PRD.md) is the product north star; [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) lists the phases and each phase's key tests.
- **Decisions**: [docs/adr/](docs/adr/) records the hard-to-reverse choices; read the relevant ADR before changing architecture, and add one when making a new such choice.

## Conventions

- Everything in English: code, comments, docs, UI, commit messages. (The owner may chat in Spanish.)
- Work in a git worktree on a branch, and land every change through a pull request to `main`. CI (`.github/workflows/ci.yml`) must be green to merge.
- Database: plain SQL run with SQLAlchemy `text()` through `job_seeker.db`; no ORM models, sessions or query builder ([ADR 0006](docs/adr/0006-plain-sql-instead-of-an-orm.md)). SQL goes in the `queries.py` of its package, never in services or API routes; services own the transactions. Pass values as parameters, never inside the SQL text, and prefer one query over a query per row.
- Discard a Job without assessing it only when certain; when in doubt, assess it ([ADR 0007](docs/adr/0007-discard-without-assessing-only-when-certain.md)).
- Migrations: SQL in `op.execute`. After adding one, run `scripts/dump_schema.sh` in `backend/` to update [schema.sql](backend/schema.sql), and never edit that file by hand.
- Tests cover important components and their edge cases, with integration tests against a real Postgres. Leave trivial code untested. Stub every external call: LLM and decision models through the Agent interface, Telegram, and Sources through recorded fixtures.

## Running locally

- Whole app: `cp .env.example .env && docker compose up --build`, then http://localhost:8347.
- Backend tests need Postgres: `docker compose up -d db`, then `uv run pytest` in `backend/`. The test database `jobseeker_test` is created and migrated automatically; point elsewhere with `TEST_DATABASE_URL`.
- The host has no Node, so run frontend commands in a `node:24-alpine` container with `frontend/` mounted (CI runs `npm ci && npm run build`).

## Cleaning up

Compose names its project after the folder, so each worktree gets its own containers, network and database volume, and deleting the worktree leaves them behind.

- When you finish testing, run `docker compose down` in the worktree. Also stop any server and remove any container or image you started outside Compose.
- Before deleting a worktree, run `docker compose down -v` in it to remove its database too. If the worktree is already gone, use `docker compose -p <worktree-folder> down -v`.
- Use your own worktree's database, not another's. If port 5432 is taken, set `POSTGRES_PORT` in `.env` and point `TEST_DATABASE_URL` at it.
- Never run `down -v` in the main checkout: its volume may hold the owner's real data.

## Gotchas

- Worktrees get a copy of `.env`. Blank `TELEGRAM_BOT_TOKEN` in it unless you are testing Telegram: the worker would post to the owner's real group, and only one worker at a time can listen to a bot's buttons.
- The repository uses SHA-256 git objects. Get a copy with `git clone`, which adopts the remote's format.
