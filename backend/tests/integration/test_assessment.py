import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from job_seeker.agent import AgentError, AgentNotConfigured
from job_seeker.assessment.models import Evaluation, JobContent, JobFacts, TriageProbabilities
from job_seeker.assessment.queries import queue_outdated, request_evaluation, retry_now
from job_seeker.assessment.service import AssessmentService
from job_seeker.db import Database, execute, fetch_all, fetch_one
from job_seeker.events import JobCollected, OutboxConsumer, OutboxPublisher
from job_seeker.profile import Profile, save_profile
from job_seeker.spending import SpendCapReached, Spending

pytestmark = pytest.mark.integration

PASS = TriageProbabilities(profession=0.99, eligibility=0.9, company_origin=0.8, match=0.7)
BORDERLINE = PASS.model_copy(update={"eligibility": 0.4})
REJECT = PASS.model_copy(update={"eligibility": 0.05})


def evaluation(**changes: Any) -> Evaluation:
    values = {
        "facts": JobFacts(seniority="senior", stack=["Python"], company_origin="Canada"),
        "location_eligible": True,
        "company_origin_accepted": True,
        "match_score": 82,
        "rationale": "Strong Python match.",
    }
    return Evaluation.model_validate({**values, **changes})


@dataclass
class StubAgent:
    """Answers by Job title; an exception as the answer is raised."""

    triages: dict[str, Any] = field(default_factory=dict)
    evaluations: dict[str, Any] = field(default_factory=dict)
    calls: list[tuple[str, str]] = field(default_factory=list)

    async def triage(self, job: JobContent, profile: Profile) -> tuple[TriageProbabilities, str]:
        return self._answer("triage", self.triages, job, PASS), "test/triage"

    async def evaluate(self, job: JobContent, profile: Profile) -> tuple[Evaluation, str]:
        return self._answer("evaluate", self.evaluations, job, evaluation()), "test/evaluation"

    def _answer(self, step: str, answers: dict[str, Any], job: JobContent, default: Any) -> Any:
        self.calls.append((step, job.title))
        answer = answers.get(job.title, default)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Pipeline:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.agent = StubAgent()
        self.now = datetime.now(UTC)
        self.service = AssessmentService(
            db,
            self.agent,
            OutboxPublisher(),
            OutboxConsumer(db, "triage", JobCollected),
            UTC,
            lambda: self.now,
        )

    async def collect(self, title: str, **columns: Any) -> int:
        async with self.db.begin() as conn:
            job = await fetch_one(
                conn,
                """
                WITH company AS (
                    INSERT INTO companies (name, normalized_name) VALUES ('Acme', 'acme')
                    ON CONFLICT (normalized_name) DO UPDATE SET name = 'Acme' RETURNING id
                )
                INSERT INTO jobs (identity_hash, company_id, title, location, description,
                                  first_seen_at, last_seen_at, posted_at, closed_at,
                                  application_status, is_manual)
                SELECT :title, id, :title, 'Remote (LATAM)', '<p>Python</p>', now(), now(),
                       :posted_at, :closed_at, :application_status, :is_manual
                FROM company RETURNING id
                """,
                {
                    "title": title,
                    "posted_at": None,
                    "closed_at": None,
                    "application_status": None,
                    "is_manual": False,
                    **columns,
                },
            )
            await OutboxPublisher().publish(conn, JobCollected(job["id"]))
        return job["id"]

    async def save_profile(self, **fields: Any) -> int:
        async with self.db.begin() as conn:
            return (await save_profile(conn, Profile(**fields)))["id"]

    async def rows(self, sql: str) -> list[dict[str, Any]]:
        async with self.db.begin() as conn:
            return await fetch_all(conn, sql)

    async def evaluated(self) -> list[int]:
        rows = await self.rows("SELECT job_id FROM evaluations ORDER BY job_id")
        return [row["job_id"] for row in rows]

    async def reevaluate(self, *, older: bool = False) -> int:
        async with self.db.begin() as conn:
            return await queue_outdated(conn, self.now, older=older)

    async def request(self, job_id: int) -> bool:
        async with self.db.begin() as conn:
            return await request_evaluation(conn, job_id)

    async def list_on_sources(self, job_id: int, *levels: str | None) -> None:
        """Give the Job a Listing with each of these certain levels."""
        async with self.db.begin() as conn:
            for n, level in enumerate(levels):
                await execute(
                    conn,
                    """
                    WITH source AS (
                        INSERT INTO sources (kind, name) VALUES (:kind, :kind)
                        ON CONFLICT (name) DO UPDATE SET kind = :kind RETURNING id
                    )
                    INSERT INTO listings (job_id, source_id, external_id, url, raw, seniority,
                                          first_seen_at, last_seen_at)
                    SELECT :job_id, id, CAST(:job_id AS text), 'https://x.test', '{}',
                           CAST(:level AS seniority), now(), now() FROM source
                    """,
                    {"kind": f"source {n}", "job_id": job_id, "level": level},
                )

    def titles(self, step: str = "evaluate") -> list[str]:
        return [title for called, title in self.agent.calls if called == step]

    async def execute(self, sql: str) -> None:
        async with self.db.begin() as conn:
            await execute(conn, sql)


@pytest.fixture
async def pipeline(db) -> Pipeline:
    pipeline = Pipeline(db)
    await pipeline.save_profile(target_roles=["Backend"])
    return pipeline


async def test_triage_rejects_or_hands_jobs_to_evaluation(pipeline) -> None:
    passed = await pipeline.collect("Passes")
    borderline = await pipeline.collect("Borderline")
    await pipeline.collect("Rejected")
    pipeline.agent.triages = {"Borderline": BORDERLINE, "Rejected": REJECT}

    await pipeline.service.run_pending()

    outcomes = await pipeline.rows("SELECT outcome FROM triage_outcomes ORDER BY job_id")
    assert [row["outcome"] for row in outcomes] == ["passed", "borderline", "rejected"]
    assert await pipeline.evaluated() == [passed, borderline]
    assert await pipeline.rows("SELECT * FROM pending_assessments") == []
    # Nothing new: nothing is spent again.
    calls = len(pipeline.agent.calls)
    await pipeline.service.run_pending()
    assert len(pipeline.agent.calls) == calls


async def test_evaluation_stores_structured_output_and_emits_job_evaluated(pipeline) -> None:
    job_id = await pipeline.collect("Backend Engineer")
    await pipeline.service.run_pending()

    [row] = await pipeline.rows("SELECT * FROM evaluations")
    [version] = await pipeline.rows("SELECT id FROM profile_versions")
    assert (row["eligible"], row["origin_unknown"], row["match_score"]) == (True, False, 82)
    assert row["facts"]["stack"] == ["Python"]
    assert row["rationale"] == "Strong Python match."
    assert row["profile_version_id"] == version["id"]
    assert row["model"] == "test/evaluation"
    events = await pipeline.rows("SELECT payload FROM events WHERE type = 'JobEvaluated'")
    assert [event["payload"] for event in events] == [{"job_id": job_id}]


@pytest.mark.parametrize(
    ("location_eligible", "origin", "accepted", "eligible", "unknown"),
    [
        (True, "Canada", True, True, False),
        (True, None, None, True, True),  # unknown origin: Eligible, with a flag
        (True, None, False, True, True),  # a verdict on an unknown origin is a guess
        (True, "Germany", False, False, False),
        (False, None, None, False, True),
    ],
)
def test_eligibility(location_eligible, origin, accepted, eligible, unknown) -> None:
    result = evaluation(
        facts={"company_origin": origin},
        location_eligible=location_eligible,
        company_origin_accepted=accepted,
    )
    assert (result.eligible, result.origin_unknown) == (eligible, unknown)


async def test_without_a_profile_jobs_wait(db) -> None:
    pipeline = Pipeline(db)
    job_id = await pipeline.collect("Backend Engineer")
    await pipeline.service.run_pending()
    assert pipeline.agent.calls == []

    await pipeline.save_profile(target_roles=["Backend"])
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == [job_id]


@pytest.mark.parametrize(
    "pause",
    [
        SpendCapReached(Spending(1, 1, datetime.now(UTC)), 1),
        AgentNotConfigured("no key"),
    ],
)
async def test_jobs_wait_while_model_work_is_paused(pipeline, pause) -> None:
    ids = [await pipeline.collect(f"Job {n}") for n in range(10)]
    pipeline.agent.evaluations = {f"Job {n}": pause for n in range(10)}
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == []
    # It stops at the first refusals instead of trying every Job.
    assert sum(step == "evaluate" for step, _ in pipeline.agent.calls) < 10

    pipeline.agent.evaluations = {}
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == ids


async def test_a_failing_job_is_retried_later_without_holding_up_the_rest(pipeline) -> None:
    failing = await pipeline.collect("Failing")
    ids = [await pipeline.collect(f"Job {n}") for n in range(6)]
    pipeline.agent.evaluations = {"Failing": AgentError("The model failed")}
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == ids
    [pending] = await pipeline.rows("SELECT * FROM pending_assessments")
    assert (pending["job_id"], pending["error"]) == (failing, "The model failed")

    pipeline.agent.evaluations = {}
    await pipeline.service.run_pending()
    assert failing not in await pipeline.evaluated()  # too soon
    pipeline.now += timedelta(minutes=2)
    await pipeline.service.run_pending()
    assert failing in await pipeline.evaluated()


async def test_closed_and_dismissed_jobs_are_not_assessed(pipeline) -> None:
    await pipeline.collect("Closed", closed_at=datetime.now(UTC))
    await pipeline.collect("Dismissed", application_status="dismissed")
    await pipeline.service.run_pending()
    assert pipeline.agent.calls == []


async def test_re_evaluate_covers_what_an_older_profile_decided(pipeline) -> None:
    evaluated = await pipeline.collect("Evaluated")
    rejected = await pipeline.collect("Rejected by Triage")
    await pipeline.collect("Turned down")
    pipeline.agent.triages = {"Rejected by Triage": REJECT}
    await pipeline.service.run_pending()
    await pipeline.execute(
        "UPDATE jobs SET application_status='rejected' WHERE title='Turned down'"
    )
    assert await pipeline.reevaluate() == 0  # nothing is outdated

    version = await pipeline.save_profile(target_roles=["Platform"])
    pipeline.agent.calls.clear()
    pipeline.agent.triages = {}
    await pipeline.service.run_pending()
    assert pipeline.agent.calls == []  # only the owner asks for it

    assert await pipeline.reevaluate() == 2
    await pipeline.service.run_pending()
    assert sorted(pipeline.agent.calls) == [
        ("evaluate", "Evaluated"),
        ("evaluate", "Rejected by Triage"),
        ("triage", "Rejected by Triage"),
    ]
    rows = await pipeline.rows("SELECT job_id, profile_version_id FROM evaluations")
    current = {row["job_id"] for row in rows if row["profile_version_id"] == version}
    assert current == {evaluated, rejected}


async def test_assessments_replaced_by_later_ones_are_kept_as_history(pipeline) -> None:
    await pipeline.collect("Evaluated")
    await pipeline.collect("Rejected by Triage")
    pipeline.agent.triages = {"Rejected by Triage": REJECT}
    await pipeline.service.run_pending()
    await pipeline.save_profile(target_roles=["Platform"])
    pipeline.agent.triages = {}
    pipeline.agent.evaluations = {"Evaluated": evaluation(match_score=40)}
    await pipeline.reevaluate()
    await pipeline.service.run_pending()

    history = "SELECT h.* FROM {} h JOIN jobs j ON j.id = h.job_id WHERE title = '{}' ORDER BY h.id"
    evaluations = await pipeline.rows(history.format("evaluation_history", "Evaluated"))
    assert [row["match_score"] for row in evaluations] == [82, 40]
    assert evaluations[0]["profile_version_id"] < evaluations[1]["profile_version_id"]
    triages = await pipeline.rows(history.format("triage_history", "Rejected by Triage"))
    assert [row["eligibility"] for row in triages] == pytest.approx([0.05, 0.9])
    [latest] = await pipeline.rows(
        "SELECT e.* FROM evaluations e JOIN jobs j ON j.id = e.job_id WHERE title = 'Evaluated'"
    )
    assert latest["created_at"] == evaluations[1]["created_at"]


async def test_a_re_evaluation_asked_for_meanwhile_is_not_lost(pipeline) -> None:
    job_id = await pipeline.collect("Backend Engineer")
    await pipeline.service.run_pending()
    await pipeline.save_profile(target_roles=["Platform"])
    await pipeline.reevaluate()
    evaluate = pipeline.agent.evaluate

    async def evaluate_while_the_owner_edits(job, profile):
        pipeline.agent.evaluate = evaluate
        latest = await pipeline.save_profile(target_roles=["Data"])
        await pipeline.reevaluate()
        seen.append(latest)
        return await evaluate(job, profile)

    seen: list[int] = []
    pipeline.agent.evaluate = evaluate_while_the_owner_edits
    await pipeline.service.run_pending()

    [row] = await pipeline.rows("SELECT job_id, profile_version_id FROM evaluations")
    assert row == {"job_id": job_id, "profile_version_id": seen[0]}


async def test_lower_thresholds_send_rejected_jobs_to_evaluation(pipeline) -> None:
    job_id = await pipeline.collect("Rejected")
    pipeline.agent.triages = {"Rejected": REJECT}
    await pipeline.service.run_pending()
    await pipeline.execute("UPDATE settings SET triage_min_eligibility = 0.01")
    await pipeline.service.run_pending()

    assert await pipeline.evaluated() == [job_id]
    assert pipeline.agent.calls == [("triage", "Rejected"), ("evaluate", "Rejected")]


async def test_a_consumer_never_skips_an_event_committed_late(pipeline) -> None:
    """Two producers at once: the one that published first must not commit last."""
    first = await pipeline.collect("First")
    await pipeline.service.run_pending()
    async with pipeline.db.begin() as slow:
        await OutboxPublisher().publish(slow, JobCollected(first))
        other = asyncio.create_task(pipeline.collect("Second"))
        await asyncio.sleep(0.2)
        assert not other.done()
    await other
    types = await pipeline.rows("SELECT id FROM events WHERE type = 'JobCollected' ORDER BY id")
    assert len(types) == 3
    await pipeline.service.run_pending()
    assert await other in await pipeline.evaluated()


async def test_a_job_added_during_a_long_queue_does_not_wait_for_it(pipeline) -> None:
    for n in range(40):
        await pipeline.collect(f"Job {n}")
    triage = pipeline.agent.triage

    async def triage_while_the_owner_adds_a_job(job, profile):
        pipeline.agent.triage = triage
        job_id = await pipeline.collect("Manual")
        await pipeline.execute(f"UPDATE jobs SET is_manual = true WHERE id = {job_id}")
        return await triage(job, profile)

    pipeline.agent.triage = triage_while_the_owner_adds_a_job
    await pipeline.service.run_pending()
    titles = [title for step, title in pipeline.agent.calls if step == "evaluate"]
    assert titles.index("Manual") < 20


async def test_retry_now_ends_every_wait(pipeline) -> None:
    job_id = await pipeline.collect("Failing")
    pipeline.agent.triages = {"Failing": AgentError("No such model")}
    await pipeline.service.run_pending()
    pipeline.agent.triages = {}
    async with pipeline.db.begin() as conn:
        await retry_now(conn)
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == [job_id]


OLD = timedelta(days=15)


async def test_old_jobs_are_not_assessed_on_their_own(pipeline) -> None:
    await pipeline.collect("Old", posted_at=pipeline.now - OLD)
    await pipeline.collect("Recent", posted_at=pipeline.now - timedelta(days=13))
    await pipeline.collect("Undated")  # counts from when it was found
    await pipeline.collect("Old, by hand", posted_at=pipeline.now - OLD, is_manual=True)
    await pipeline.collect("Old, saved", posted_at=pipeline.now - OLD, application_status="saved")
    await pipeline.service.run_pending()
    assert sorted(pipeline.titles()) == ["Old, by hand", "Old, saved", "Recent", "Undated"]
    assert "Old" not in pipeline.titles("triage")


async def test_only_jobs_certainly_below_the_minimum_seniority_are_skipped(pipeline) -> None:
    for title, levels in {
        "Semi senior": ["semi_senior"],
        "Senior": ["senior"],
        "Unknown": [None],
        "One Source is not certain": ["junior", None],
        "One Source says more": ["junior", "lead"],
        "No Listings": [],
    }.items():
        await pipeline.list_on_sources(await pipeline.collect(title), *levels)
    await pipeline.service.run_pending()
    skipped = ["Semi senior"]
    assert sorted(pipeline.titles()) == [
        "No Listings",
        "One Source is not certain",
        "One Source says more",
        "Senior",
        "Unknown",
    ]

    # A lower minimum lets them in by themselves.
    pipeline.agent.calls.clear()
    await pipeline.execute("UPDATE settings SET min_seniority = 'semi_senior'")
    await pipeline.service.run_pending()
    assert pipeline.titles() == skipped


async def test_the_daily_limit_holds_evaluations_until_the_next_day(pipeline, monkeypatch) -> None:
    monkeypatch.setattr("job_seeker.assessment.service.CONCURRENT_JOBS", 1)  # a fixed order
    await pipeline.execute("UPDATE settings SET daily_evaluation_limit = 3")
    evaluate = pipeline.agent.evaluate

    async def recorded(job, profile):
        async with pipeline.db.begin() as conn:
            await execute(
                conn,
                "INSERT INTO model_calls (operation, model, cost_usd, created_at)"
                " VALUES ('evaluate', 'm', 0, :now)",
                {"now": pipeline.now},
            )
        return await evaluate(job, profile)

    pipeline.agent.evaluate = recorded
    pipeline.now = pipeline.now.replace(hour=12)
    for n in range(8):
        await pipeline.collect(f"Job {n}")
    await pipeline.service.run_pending()
    assert len(pipeline.titles("triage")) == 8  # Triage has no limit
    assert pipeline.titles() == ["Job 7", "Job 6", "Job 5"]  # the newest first

    # What the owner asks for does not wait, but counts.
    await pipeline.collect("By hand", is_manual=True)
    await pipeline.service.run_pending()
    assert pipeline.titles()[3:] == ["By hand"]

    pipeline.now += timedelta(days=1)
    await pipeline.service.run_pending()
    assert pipeline.titles()[4:] == ["Job 4", "Job 3", "Job 2"]


async def test_a_requested_evaluation_ignores_filters_limit_and_triage(pipeline) -> None:
    await pipeline.execute("UPDATE settings SET daily_evaluation_limit = 0")
    pipeline.agent.triages = {"Rejected": REJECT}
    rejected = await pipeline.collect("Rejected")
    junior = await pipeline.collect("Junior", posted_at=pipeline.now - OLD)
    await pipeline.list_on_sources(junior, "junior")
    dismissed = await pipeline.collect("Dismissed", application_status="dismissed")
    await pipeline.service.run_pending()
    assert pipeline.titles() == []

    assert await pipeline.request(rejected)
    assert await pipeline.request(junior)
    assert not await pipeline.request(dismissed)
    await pipeline.service.run_pending()
    assert await pipeline.evaluated() == [rejected, junior]
    assert pipeline.titles("triage") == ["Rejected"]


async def test_older_jobs_are_re_evaluated_apart_and_last(pipeline, monkeypatch) -> None:
    monkeypatch.setattr("job_seeker.assessment.service.CONCURRENT_JOBS", 1)  # a fixed order
    for title, columns in {
        "Recent": {},
        "Applied": {"application_status": "applied"},
        "Older": {},
        "Older junior": {},
    }.items():
        await pipeline.collect(title, **columns)
    await pipeline.collect("Never assessed", posted_at=pipeline.now - OLD)
    await pipeline.service.run_pending()
    await pipeline.execute(
        "UPDATE jobs SET posted_at = now() - interval '20 days' WHERE title <> 'Recent'"
    )
    [junior] = await pipeline.rows("SELECT id FROM jobs WHERE title = 'Older junior'")
    await pipeline.list_on_sources(junior["id"], "junior")
    await pipeline.save_profile(target_roles=["Platform"])
    pipeline.agent.calls.clear()

    assert await pipeline.reevaluate(older=True) == 1
    assert await pipeline.reevaluate() == 2
    await pipeline.service.run_pending()
    assert pipeline.titles() == ["Applied", "Recent", "Older"]


async def test_a_slow_evaluation_holds_up_nothing_else(pipeline) -> None:
    await pipeline.collect("Slow")
    for n in range(25):
        await pipeline.collect(f"Job {n}")
    evaluate = pipeline.agent.evaluate
    others_done = asyncio.Event()

    async def evaluate_slowly(job, profile):
        if job.title == "Slow":
            await asyncio.wait_for(others_done.wait(), 5)
        answer = await evaluate(job, profile)
        if len(pipeline.titles()) == 25:
            others_done.set()
        return answer

    pipeline.agent.evaluate = evaluate_slowly
    # First in the queue, so the rest has to overtake it.
    await pipeline.execute("UPDATE jobs SET is_manual = true WHERE title = 'Slow'")
    await pipeline.service.run_pending()
    assert len(await pipeline.evaluated()) == 26
    assert pipeline.titles()[-1] == "Slow"


async def test_the_daily_limit_is_exact_with_jobs_at_the_same_time(pipeline) -> None:
    await pipeline.execute("UPDATE settings SET daily_evaluation_limit = 13")
    evaluate = pipeline.agent.evaluate

    async def recorded_late(job, profile):
        await asyncio.sleep(0.01)
        async with pipeline.db.begin() as conn:
            await execute(
                conn,
                "INSERT INTO model_calls (operation, model, cost_usd, created_at)"
                " VALUES ('evaluate', 'm', 0, :now)",
                {"now": pipeline.now},
            )
        return await evaluate(job, profile)

    pipeline.agent.evaluate = recorded_late
    for n in range(30):
        await pipeline.collect(f"Job {n}")
    await pipeline.service.run_pending()
    assert len(pipeline.titles()) == 13


async def test_when_every_job_fails_the_rest_is_left_for_later(pipeline) -> None:
    for n in range(40):
        await pipeline.collect(f"Job {n}")
    pipeline.agent.triages = {f"Job {n}": AgentError("The model is down") for n in range(40)}
    await pipeline.service.run_pending()
    assert len(pipeline.agent.calls) < 40
