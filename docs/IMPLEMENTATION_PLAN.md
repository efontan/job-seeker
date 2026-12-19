# Job Seeker — implementation plan (phased, one or more sessions per phase)

Each phase ends with the app running locally with `docker compose up`, testable end to end, and a commit. Coolify deployment happens only in the final phase. Terms per GLOSSARY.md, scope per docs/PRD.md.

Ways of working (every phase):
- All work goes through a branch + PR to `main`; no direct pushes. CI must pass to merge.
- Tests cover the important components and their edge cases only: no tests for trivial code, getters or framework glue.
- No real LLM, decision-model, Telegram or Source calls in tests: models are stubbed behind the Agent interface, Sources replay recorded fixtures.
- Each phase lists its key tests; at least one integration test per phase runs against a real Postgres.

## Phase 0 — Foundations
- Monorepo: `backend/` (Python, uv, FastAPI, SQLAlchemy with plain SQL, Alembic, pytest, ruff), `frontend/` (React, Vite, TanStack Query), `compose.yaml` (pgvector/pgvector Postgres, api, worker).
- Settings via env vars and a local `.env` (git-ignored) with a committed `.env.example`.
- GitHub: connect the repo (your URL, or I create it with `gh` on your account), push `main`.
- GitHub Action `ci.yml`: on every pull_request and every push to `main`, runs ruff + pytest (with a pgvector Postgres service container) and the frontend typecheck/build.
- Branch protection / ruleset on `main`: require a PR and a passing `ci` check to merge (needs a public repo or GitHub Pro for private repos).
- `AGENTS.md` with the conventions above (English only, PR flow, testing policy).
- Key tests: one integration test (API boots, migrations apply, health endpoint reads the database).
- Done when: `docker compose up` locally serves a health page and an empty React app, and a first PR merges only after CI passes.

## Phase 1 — Collection core (3 Aggregators)
- Tables: Company, Source, Job, Listing, CollectionRun. Job Identity normalization + hash, with tests.
- Source adapter interface; adapters for Get on Board, Himalayas, Jobicy using their own filters.
- Engineering Filter, 30-day cutoff, Closed Job detection, per-Source error isolation.
- Event publish/subscribe interface + Postgres outbox implementation (JobCollected, JobClosed, CollectionRunFinished).
- Scheduler in the worker (09:00 ART) + manual trigger endpoint.
- Key tests: Job Identity normalization edge cases (case, whitespace, punctuation, location variants); each adapter parses its recorded fixture; integration test: a Collection Run with fake Sources against Postgres deduplicates across Sources into Listings, closes vanished Jobs, reopens reappearing ones, survives a failing Source.
- Done when: the app runs locally with `docker compose up` and a manual or scheduled run fills Postgres with deduplicated Jobs that can be checked locally.

## Phase 2 — Dashboard v1 (read and track)
- Jobs table with filters + detail view with Listings; Application Status changes (single + bulk).
- Sources page (health, enable/disable, Run now, run history); Settings modal (time of the daily Collection Run; later phases add theirs).
- Key tests: integration test of the Jobs API filters and bulk Application Status change.
- Done when: the owner browses and tracks Jobs locally, in both desktop and mobile layouts.

## Phase 3 — Agent component, Profile, cost control
- Agent package: framework-free interface, PydanticAI + OpenRouter inside, model ids configurable.
- Cost ledger per call + daily spend cap with pause/resume.
- Profile + Profile Versions: editable form first (chat comes in Phase 6), which the Agent can fill from pasted text.
- Key tests: spend cap pauses at the limit and resumes the next day; saving the Profile creates a version.
- Done when: a Profile is saved and an Agent call is logged with its cost.

## Phase 4 — Triage and Evaluation
- System One Triage consumer on JobCollected; thresholds in Settings; borderline -> Evaluation.
- LLM Evaluation with structured output (facts, Eligibility, Match Score, rationale); emits JobEvaluated.
- Outdated Evaluation label on Profile save; Re-evaluate button.
- Manual Job form (URL fetch + pasted text fallback) through the same pipeline.
- Key tests: saving the Profile marks Evaluations outdated; Triage routing (reject / borderline / pass) with stubbed probabilities; Evaluation stores structured output and emits JobEvaluated; origin unknown -> Eligible + flag; a Manual Job matching an existing Job Identity becomes a Listing.
- Done when: new Jobs show Eligibility and Match Score; calibrate thresholds on a real day's Jobs.

## Phase 5 — Telegram notifications
- Notifier consumer on JobEvaluated: Match Notification once per Job, threshold configurable.
- Save/Dismiss buttons update Application Status; operational alerts (run failed, cap reached).
- Key tests: a Job is notified once (including after re-evaluation crosses the threshold), and again only if Telegram may not have got it; the Notifier resumes from its position after a Telegram outage without losing events.
- Done when: matched Jobs from the 09:00 run land in the New Jobs topic.

## Phase 6 — Agent Skills and Channels
- Skills as Agent Skills folders: search Jobs (filters + pgvector embeddings), answer about Companies, add Manual Job, change status, trigger Collection Run, build Profile.
- Dashboard chat Channel over WebSocket with streaming; Profile chat page. Check the Host and Origin of WebSocket connections too: `BrowserProtection` only covers HTTP.
- Telegram Ask Channel (owner id only); conversations stored per Channel.
- Key tests: Skills with a stubbed model (bulk status change, manual Job add); Telegram ignores non-owner messages; WebSocket chat streams a reply end to end.
- Done when: the same questions work from the dashboard and from Telegram.

## Phase 7 — Company Research
- Research Skill with OpenRouter web search; sections, citations, Work-Life Balance, verdict.
- Companies page; bulk "Research companies" from Jobs/Companies (dedupe, skip < 90 days, force refresh).
- Key tests: bulk research deduplicates Companies, skips those researched < 90 days, and force refresh overrides it.
- Done when: researching a Company from a Job takes one click and shows on its Jobs.

## Phase 8 — Remaining Sources
- Carryer Tech, silver.dev, HN Who is hiring (LLM parsing of free text), Levels.fyi MCP, Talentwind.
- Company Boards by URL: Greenhouse, Lever, Ashby, Workday, Teamtailor detection + adapters.
- Key tests: each new adapter parses its recorded fixture; Company Board URL detection for each platform, including unsupported URLs.
- Done when: all PRD v1 Sources run daily and report health.

## Phase 9 — Stats
- Stats page as described in the PRD: Spending, Funnel, Sources, Match Score and Health, read from Postgres.
- The history it needs is already being recorded: `triage_history`, `evaluation_history`, `application_status_changes`, and the Job, token details and confirmed cost of each Model Call. Application Status changes from before that have no date.
- Key tests: re-evaluating a Job does not count it twice in the funnel; a Job Applied and then Rejected still counts as applied; a Job on two Sources counts for both; days start at midnight in Argentina; unconfirmed costs stay apart from confirmed ones.
- Done when: the owner can tell what the app costs, which Sources are worth keeping and whether the thresholds are right.

## Phase 10 — Hardening and deployment
- Backups of Postgres, structured logs, Source health alerts, retries/backoff.
- Deploy to the home server with Coolify: Compose app, secrets, persistent volumes, bind to LAN + Tailscale only, `ALLOWED_HOSTS` with its names.
- README for operating it.
- Done when: the 09:00 run happens on the home server and the dashboard is reachable from phone over LAN and Tailscale.
