# System One Triage before LLM Evaluation

Every new Job first goes through Triage by a System One (decision) model served by OpenRouter, which returns probabilities for engineering role, Eligibility, Company origin and likely match. Only Jobs that pass get the full LLM Evaluation (extracted facts, Match Score, rationale). Both models are configurable. Decision models cost a small fraction of a generative call but give no reasoning, so Triage-rejected Jobs have probabilities but no rationale, and borderline probabilities are sent on to Evaluation rather than rejected.
