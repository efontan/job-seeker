# Job Seeker

A personal, single-user system that collects software engineering job offers from many places, evaluates them and their companies against the owner's profile, and surfaces the promising ones.

## Language

### Jobs and where they come from

**Job**:
A single open position at a Company, unique by its Job Identity. The same Job seen on several Sources is still one Job.
_Avoid_: Offer, posting, opening, vacancy

**Job Identity**:
The normalized combination of company name, job title and location that decides whether two sightings are the same Job.
_Avoid_: Job hash, dedup key

**Listing**:
One sighting of a Job on a specific Source, with that Source's URL. A Job has one or more Listings.
_Avoid_: Posting, link

**Source**:
A place Jobs are collected from: a job board, an aggregator, or a single company's careers page. The Listings of Jobs added by hand belong to a Source of their own, "Added by hand", which is never collected from.
_Avoid_: Provider, feed, site

**Aggregator**:
A Source that lists Jobs from many Companies (e.g. Get on Board, Himalayas).
_Avoid_: Job board, feed

**Company Board**:
A Source that is one Company's or recruiter's own careers page on a hiring platform (Greenhouse, Lever, Ashby, Workday, Teamtailor). Added by the owner by pasting its URL.
_Avoid_: ATS, careers site, custom source

**Company**:
An employer that publishes Jobs.
_Avoid_: Employer, organization

**Collection Run**:
One pass that fetches every Source, keeps only engineering Jobs not already known, and hands them to Evaluation. Runs daily at 09:00 Argentina time or when triggered by hand.
_Avoid_: Scrape, crawl, sync

**Engineering Filter**:
The basic title-based rule that keeps software engineering Jobs and discards everything else before storage.
_Avoid_: Pre-filter, relevance filter

**Manual Job**:
A Job the owner adds by hand (URL and/or pasted description), typically seen on LinkedIn or X. Goes through the same Evaluation as collected Jobs.
_Avoid_: Custom job, imported job

**Closed Job**:
A collected Job that no longer appears on any of its Sources. Manual Jobs are never closed automatically.
_Avoid_: Expired, removed, inactive

**Application Status**:
The owner's own progress with a Job: Saved, Applied, Interviewing, Offer, Rejected or Dismissed. Independent of whether the Job is Closed.
_Avoid_: Stage, state, pipeline status

### Assessment

**Profile**:
The owner's structured description of themselves as a candidate: experience, technologies, the kind of position sought, and other preferences. Built from free text through a conversation with the agent.
_Avoid_: CV, resume, user

**Skipped Job**:
An open Job that is stored but not assessed, because it was posted more than 14 days ago or is certain to be below the Minimum Seniority. The owner can have it evaluated anyway.
_Avoid_: Filtered, discarded, ignored

**Minimum Seniority**:
The lowest level, set by the owner, that a Job may ask for to be assessed without being asked: Junior, Semi Senior, Senior or Lead (which includes Staff, Principal, Expert, Manager and Director).

**Triage**:
A fast, cheap first assessment of every new Job that is not skipped, which gives probabilities for: same profession as the Profile, Eligibility, Company origin, and likely match. Only Jobs that pass Triage get an Evaluation.
_Avoid_: Pre-screen, classification

**Evaluation**:
The full assessment of a Job that passed Triage, measured against the Profile. It produces extracted job facts, an Eligibility verdict and a Match Score with a short rationale.
_Avoid_: Analysis, scoring, review

**Eligibility**:
Whether the owner can actually take a Job: the employer is a US, Canadian or Latin American Company, and the Job is remote and open to Argentina or LATAM, or hybrid in Buenos Aires (CABA/AMBA). These criteria are part of the Profile. Ineligible Jobs are kept but hidden and never notified.
_Avoid_: Location fit, target market

**Match Score**:
A 0–100 number saying how well a Job fits the Profile.
_Avoid_: Fit, relevance, rating

**Profile Version**:
A saved snapshot of the Profile. Every Evaluation records the Profile Version it was made against.

**Outdated Evaluation**:
An Evaluation made against an older Profile Version than the current one. It is kept and shown as possibly outdated until the owner asks for re-evaluation.
_Avoid_: Stale score

### Spending

**Model Call**:
One call to an LLM or decision model, recorded with its cost. Until the cost is known it counts as the most it could be.
_Avoid_: Request, completion

**Spend Cap**:
The most the owner lets Model Calls cost in one day (Argentina time). At the cap, model work pauses until the next day or until the owner raises it.
_Avoid_: Budget, quota, limit

### Talking to the agent

**Agent**:
The single AI assistant behind Evaluation, Company Research, Profile building and question answering. Reached only through Channels.
_Avoid_: Bot, assistant, LLM

**Skill**:
One self-contained capability of the Agent, such as searching Jobs, running Company Research, adding a Manual Job, changing Application Status, starting a Collection Run, or building the Profile.
_Avoid_: Tool, feature, command

**Channel**:
A way for the owner to talk to the Agent: the dashboard chat, the Telegram group, and possibly voice in the future. Each Channel keeps its own Conversations.
_Avoid_: Interface, frontend, integration

**Conversation**:
What the owner and the Agent said to each other in one Channel since the owner last started anew. The Agent remembers its latest part. The chat next to the Profile form has Conversations of its own.
_Avoid_: Thread, session, history

### Notification

**Match Notification**:
The single Telegram message announcing a Job, sent the first time its Match Score reaches the Notification Threshold. A Job is not notified twice, except when it is unknown whether Telegram got the message: then it is sent again. Jobs that already have an Application Status are not notified.
_Avoid_: Alert, post

**Notification Threshold**:
The minimum Match Score (default 70, set by the owner) for a Job to get a Match Notification.

**Company Research**:
An on-demand, web-sourced assessment of a Company: culture, funding and valuation history, employee sentiment, and what work-life balance it offers. Only produced when the owner asks for it. Ends in a Work-Life Balance rating and a short verdict.
_Avoid_: Company analysis, company evaluation, company report

**Work-Life Balance**:
How well working at a Company leaves room for the rest of life: High, Moderate, Low or Poor.
_Avoid_: Burnout score, workload
