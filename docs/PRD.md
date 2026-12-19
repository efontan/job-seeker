# Job Seeker — Product Requirements Document

Status: v1 draft, 2026-12-18. This document is the north star for development. Vocabulary follows [GLOSSARY.md](../GLOSSARY.md); architectural decisions live in [docs/adr/](./adr/).

## 1. Problem

Finding good software engineering Jobs open to someone in Argentina means checking many boards by hand every day, mentally filtering out roles that are not really open to Argentina/LATAM, and researching each Company separately to judge whether it is worth applying and what its work-life balance is like. LinkedIn has the coverage but no free API, and its signal-to-noise is poor.

## 2. Goal

A personal, self-hosted system that every day collects new software engineering Jobs from reliable free Sources, keeps only those the owner can actually take, scores them against the owner's Profile, announces the best ones on Telegram, and lets the owner ask an AI Agent about any Job or Company.

### Success criteria

- Every morning, new Eligible Jobs from all enabled Sources are in the dashboard by 09:30 Argentina time with no manual work.
- The same Job seen on several Sources appears once.
- Matched Jobs reach Telegram with enough context (Match Score, rationale, salary, link) to decide in seconds whether to open them.
- The owner can answer "is this Company a good place to work, and how is its work-life balance?" from inside the app in under two minutes.
- LLM spend stays under the configured daily cap.

## 3. User

A single owner: a software engineer based in Argentina, looking for remote roles open to Argentina/LATAM or hybrid roles in Buenos Aires, at US, Canadian or Latin American Companies. There are no other users, roles or tenants.

## 4. Scope

### 4.1 Sources and Collection

- **Aggregators in v1:** Get on Board, Himalayas, Jobicy, Carryer Tech, silver.dev, HN "Who is hiring" (monthly thread), Levels.fyi (via its MCP server), Talentwind (Notion page).
- **Company Boards:** the owner pastes a careers URL (Greenhouse, Lever, Ashby, Workday, Teamtailor). The platform is detected from the URL and the board becomes a Source.
- Sources can be enabled/disabled. Each shows its last run time, Jobs found and errors.
- **Collection Run:** daily at 09:00 Argentina time (configurable), and on demand (dashboard, chat).
  - Each Source is fetched in parallel, using the Source's own filters (engineering category, AR/LATAM location, no AI-training gigs) wherever it supports them.
  - Jobs posted more than 30 days ago are ignored (Jobs without a date are kept).
  - The Engineering Filter (title rule) discards non-engineering Jobs before storage.
  - Jobs are deduplicated by Job Identity (normalized company + title + location). A known Job found on another Source gains a new Listing.
  - A collected Job that no longer appears on any of its Sources becomes a Closed Job; if it reappears, it reopens. Manual Jobs are never closed automatically.
  - A failing Source never stops the rest of the run.
- Several Sources require attribution: every Listing keeps its Source and original URL, and the dashboard links to it.

### 4.2 Manual Jobs

- The owner adds a Job by URL and/or pasted description, from the dashboard or from chat (any Channel).
- If the URL cannot be fetched (e.g. LinkedIn), the pasted text is used.
- Manual Jobs go through the same Job Identity check, Triage and Evaluation as collected Jobs.

### 4.3 Profile

- Built through a chat with the Agent in the dashboard: the owner pastes free text (CV, notes), the Agent asks follow-up questions and proposes a structured Profile.
- The owner can review and hand-edit every field in a form.
- Fields include at least: summary, years of experience, work history, technologies with proficiency, seniority, target roles, preferred and excluded domains, company stage/size preferences, salary expectations, languages, the lowest Work-Life Balance accepted, dealbreakers, and Eligibility criteria (accepted remote regions, hybrid city — default Buenos Aires CABA/AMBA — and accepted Company origins — default US, Canada, LATAM).
- Saving creates a new Profile Version. Existing Evaluations become Outdated Evaluations and are labelled as possibly outdated; nothing is re-evaluated until the owner clicks **Re-evaluate**, which re-evaluates open Jobs that are not Dismissed or Rejected. Skipped Jobs are left out, and the ones posted more than 14 days ago have a button of their own.

### 4.4 Triage and Evaluation

- **Principle:** discard a Job without assessing it only when certain; when in doubt, assess it.
- **Skipped Jobs:** Jobs posted more than 14 days ago, or certain to be below the Minimum Seniority (default Senior), are stored but not assessed. Each says why and can be evaluated anyway. Manual Jobs, and those Saved, Applied, Interviewing or Offer, are never skipped.
- **Daily limit of Evaluations:** default 1000, configurable. The rest wait for the next day, newest first. Manual Jobs and those the owner asks for count but do not wait. Triage has no limit.
- **Triage:** every other new Job is assessed by a System One (decision) model, which returns probabilities for: same profession as the Profile, Eligibility, Company origin in US/Canada/LATAM, and likely match. Jobs below the configured thresholds are stored with their probabilities and hidden; borderline Jobs proceed to Evaluation.
- **Evaluation:** one LLM call per Job that passed Triage, returning structured output:
  - extracted facts: seniority, stack, employment type (employee/contractor), remote policy, allowed countries/regions, timezone requirements, salary range and currency, Company origin, what the description says about work-life balance;
  - an Eligibility verdict (Eligible / Ineligible / Eligible with origin unknown);
  - a Match Score (0–100) and a 2–3 sentence rationale;
  - the Profile Version it was made against.
- If Company origin cannot be determined, the Job is Eligible and flagged "origin unknown".
- Ineligible Jobs are kept, hidden by default, and never notified.
- The Triage model and the Evaluation model are both configurable (OpenRouter model ids).

### 4.5 Company Research

- On demand only: from a Company page, from a multi-selection of Jobs or Companies in the dashboard ("Research companies"), or by asking the Agent.
- Bulk requests deduplicate Companies and skip those researched in the last 90 days unless "force refresh" is ticked. Research runs in the background.
- Uses web search through OpenRouter. Output is a report with cited sources and these sections: Overview, Funding & Valuation, Culture, Employee Sentiment, Work-Life Balance. It ends with a Work-Life Balance rating (High / Moderate / Low / Poor) and a short verdict.
- Research is stored on the Company, shown on its page and on its Jobs, and available to the Agent. It also settles the Company's origin.

### 4.6 Application tracking

- Each Job has an Application Status: Saved, Applied, Interviewing, Offer, Rejected, Dismissed (or none). It is independent of the Job being Closed.
- Status can be changed from the dashboard, the Telegram buttons, or the Agent. The Agent may change many Jobs at once without asking for confirmation.

### 4.7 Agent and Channels

- One Agent, reached through Channels: the dashboard chat and the Telegram "Ask" topic (voice may come later).
- Agent Skills in v1:
  - search Jobs in the database (by filters and by meaning) and answer questions about them;
  - answer questions about Companies and their Company Research;
  - run Company Research (single or bulk);
  - add a Manual Job;
  - change Application Status (single or bulk);
  - trigger a Collection Run;
  - build and update the Profile (dashboard chat only).
- The Agent replies in the language the owner writes in.
- Each Channel keeps its own conversations, stored so they survive restarts.
- The dashboard chat streams the Agent's answer as it is generated.

### 4.8 Telegram

- One bot in a supergroup with Topics:
  - **New Jobs:** only the bot posts here.
  - **Ask:** the owner talks to the Agent.
- The bot only acts on messages from the owner's Telegram user id.
- **Match Notification:** sent once per Job, ever, the first time its Match Score reaches the Notification Threshold (default 70, configurable), whether on first Evaluation or after a re-evaluation. Only when it is unknown whether Telegram got the message is it sent again. Closed Jobs, those that already have an Application Status, and Evaluations made before Telegram was first connected are not announced; Manual Jobs are. Changing the threshold applies to later Evaluations. Contents: title, Company, location/remote policy, salary if known, Match Score, rationale, flags (origin unknown, contractor), link, and buttons **Save** and **Dismiss**, which never change a Job already Applied, Interviewing, Offer or Rejected.
- Operational messages (Collection Run failed, spend cap reached) go to the New Jobs topic. A run where only some Sources failed is not one. The spend cap is told once per day, and again if the cap changes and is reached again.

### 4.9 Dashboard

Mobile-friendly web app, served on the LAN and Tailscale.

- **Jobs:** two tabs. **Jobs** has the Eligible ones, those waiting to be assessed, Manual Jobs, and those Saved, Applied, Interviewing or Offer; **All Jobs** has every Job, with why it was left out. Table with filters (Match Score, Application Status, Source, Eligibility, outdated, Closed, date posted/found, text search); multi-select actions (change status, research companies); detail view with all Listings, Evaluation, Triage probabilities and Company Research.
- **Companies:** knowledge base list and Company page with research report and its Jobs; multi-select research.
- **Profile:** chat, editable form, Profile Version history, Re-evaluate buttons (recent and older Jobs).
- **Sources:** list with health, enable/disable, add Company Board by URL, "Run now", Collection Run history.
- **Stats:** what the app spends and what comes of it, over the last 7, 30 (default) or 90 days or all time, in Argentina time, each main number with its change from the previous period.
  - **Spending:** confirmed cost, and apart from it the most that unconfirmed calls could add; cost per day by operation, against the Spend Cap; calls, tokens and cost by operation and model; average cost per evaluated Job and per Match.
  - **Funnel:** how far the Jobs first seen in the period have got (collected, triaged, evaluated, Match, notified, applied), and why the others stopped (skipped, rejected by Triage, Ineligible, still waiting). A Job counts once however often it is re-evaluated, and as applied once it was ever Applied, Interviewing or Offer. Jobs processed per day, re-evaluations included, is a separate number.
  - **Sources:** Jobs, Matches and applications of each Source, and Jobs found only there. A Job on several Sources counts for each.
  - **Match Score:** what the owner did (saved, applied, dismissed, nothing) with the Jobs in each range of scores, to tell whether the Notification Threshold is right.
  - **Health:** the current state, whatever the period: Jobs waiting and for how long, assessments that keep failing and why, whether the Spend Cap paused the work, Telegram messages not sent yet, and the last Collection Run.
- **Settings** (modal opened from the header): time of the daily Collection Run, Notification Threshold, daily Spend Cap, daily limit of Evaluations, Minimum Seniority, Triage thresholds, model ids.
- **Manual Job** form reachable from the Jobs page.

### 4.10 Cost control

- Every LLM and decision-model call records its tokens, its cost, whether the cost is confirmed, and the Job it was about, if any.
- A configurable daily spend cap pauses Triage, Evaluation and Company Research when reached, resumes the next day, and posts a warning to Telegram. Pending Jobs wait in a queue; nothing is lost.

## 5. Non-functional requirements

- **Hosting:** Docker Compose deployed with Coolify on the owner's home server. Not exposed to the internet; no authentication (ADR 0005).
- **Data:** PostgreSQL with pgvector is the only datastore (embeddings for semantic search live there).
- **Architecture:** Python backend, React frontend. The Agent is a separate component behind a framework-free interface, with PydanticAI inside; Channels are separate components; Agent capabilities are packaged as Agent Skills (ADR 0002). Pipeline steps communicate through domain events behind a replaceable publish/subscribe interface, implemented first with a Postgres outbox (ADR 0004).
- **LLM provider:** OpenRouter only, with a single API key.
- **Resilience:** one failing Source, model call or Telegram outage must not lose Jobs or notifications; consumers resume from where they stopped.
- **Politeness:** respect each Source's stated limits and attribution rules; one scheduled run per day.
- **Simplicity:** avoid over-engineering — one worker process, no broker, no separate vector DB, no auth.
- **Language:** all code, docs and UI in English.
- **Delivery:** code lives in a GitHub repository; all changes go through pull requests to `main`. A GitHub Action runs the test suite on every pull request and every push to `main`, and a failing run blocks the merge.
- **Testing:** tests focus on the important components and edge cases (Job Identity, deduplication, Triage routing, notify-once, spend cap), including integration tests against a real Postgres; no tests for trivial code, and no real model, Telegram or Source calls in tests.

## 6. Out of scope for v1 (phase 2 candidates)

- Daily sweep of the public directory of ~10,000 Greenhouse/Lever/Ashby boards.
- Adzuna, Jooble and other key-based aggregators; We Work Remotely (blocked from the dev network, re-check from the server).
- LinkedIn/Indeed scraping (ToS risk; covered by Manual Jobs).
- Automatic Company Research.
- Voice Channel.
- Applying to Jobs automatically, cover-letter generation.
- Multi-user support, authentication, public exposure.
- Stats by Telegram or through the Agent, exporting them, and checking them against OpenRouter's invoice.

## 7. Risks and open questions

- **Undocumented sources:** Talentwind (Notion internal API) and Workday (internal JSON) can break without notice; Levels.fyi terms for jobs are unverified.
- **Decision-model quality:** System One models are new; Triage thresholds must be calibrated on real Jobs before trusting rejections.
- **Embeddings:** confirm an embedding model is available through OpenRouter; otherwise use a small local CPU model.
- **Model ids:** exact ids for the Evaluation model (DeepSeek Flash) and Triage model (e.g. `liquid/d1.3-ultra`, `typesafe/jev-1.16`) to be checked against OpenRouter's live catalog.
- **Job Identity edge cases:** reworded reposts create new Jobs; location strings vary across Sources and need careful normalization.
