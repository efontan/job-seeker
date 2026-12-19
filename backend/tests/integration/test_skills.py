"""The Agent's Skills, used by a scripted model in a conversation."""

from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest

from job_seeker.agent.interface import JobHeading
from job_seeker.agent.openrouter_agent import OpenRouterAgent
from job_seeker.assessment.models import JobFacts
from job_seeker.conversations import Channel, Conversations, ProfileProposed
from job_seeker.events import OutboxPublisher
from job_seeker.manual_jobs import PageReader
from job_seeker.profile import Profile
from job_seeker.spending import SpendLedger
from tests.integration.chat_helpers import ScriptedModel, free
from tests.integration.test_assessment import Pipeline, evaluation
from tests.integration.test_manual_jobs import URL, Web

pytestmark = pytest.mark.integration

ART = ZoneInfo("America/Argentina/Buenos_Aires")


class ReadingAgent(OpenRouterAgent):
    """Converses with the scripted model, and reads the same heading in any Job."""

    read: str | None = None

    async def read_job_heading(self, text: str) -> JobHeading:
        self.read = text
        return JobHeading(title="Platform Engineer", company="Globex", location="Remote (LATAM)")


class Talk(Pipeline):
    def __init__(self, db) -> None:
        super().__init__(db)
        self.model = ScriptedModel()
        self.web = Web()
        self.use(ReadingAgent(db, SpendLedger(db, OutboxPublisher(), ART), self.model.build, free))

    def use(self, assistant: OpenRouterAgent) -> None:
        self.assistant = assistant
        self.conversations = Conversations(
            self.db, assistant, PageReader(self.web.client), OutboxPublisher(), ART
        )

    async def say(
        self,
        text: str,
        *calls: tuple[str, dict[str, Any]],
        channel: Channel = Channel.DASHBOARD,
        profile: Profile | None = None,
    ) -> list[Any]:
        """The model makes `calls` one after another. Gives what each of them answered."""
        self.model.steps = [*calls, ["Done"]]
        self.events = [event async for event in self.conversations.ask(channel, text, profile)]
        return self.model.results()[-len(calls) :] if calls else []


@pytest.fixture
async def talk(db) -> Talk:
    talk = Talk(db)
    await talk.save_profile(target_roles=["Backend"])
    return talk


async def test_jobs_are_found_and_changed_in_bulk(talk) -> None:
    talk.agent.evaluations = {
        "Rust": evaluation(match_score=40),
        "Go": evaluation(match_score=45, facts=JobFacts(salary_min=5000, salary_currency="USD")),
    }
    rust, go, python = [await talk.collect(title) for title in ("Rust", "Go", "Python")]
    await talk.list_on_sources(go, "senior")
    await talk.service.run_pending()

    [found] = await talk.say(
        "Dismiss everything under 50", ("search_jobs", {"max_match_score": 49, "sort": "match"})
    )
    assert found["total"] == 2
    assert [job["id"] for job in found["jobs"]] == [go, rust]
    assert found["jobs"][0]["company"] == "Acme" and found["jobs"][0]["match_score"] == 45
    assert found["jobs"][0]["salary_min"] == 5000
    assert found["jobs"][0]["url"] == "https://x.test"

    # The next turn still knows which Jobs those were.
    [changed] = await talk.say(
        "Yes, those",
        ("change_application_status", {"job_ids": [go, rust], "status": "dismissed"}),
    )
    assert changed == {"changed": 2}
    assert f'"id":{go}' in talk.model.seen().replace(" ", "")
    rows = await talk.rows("SELECT id, application_status FROM jobs ORDER BY id")
    assert [row["application_status"] for row in rows] == ["dismissed", "dismissed", None]
    assert rows[2]["id"] == python


async def test_jobs_are_found_by_source(talk) -> None:
    job_id = await talk.collect("Rust")
    await talk.collect("Go")
    await talk.list_on_sources(job_id, "senior")
    found, unknown = await talk.say(
        "What came from there?",
        ("search_jobs", {"sources": ["SOURCE 0"]}),
        ("search_jobs", {"sources": ["LinkedIn"]}),
    )
    assert [(job["id"], job["sources"]) for job in found["jobs"]] == [(job_id, ["source 0"])]
    assert "source 0" in unknown["error"]


async def test_the_last_turn_is_remembered_however_long_it_was(talk, monkeypatch) -> None:
    monkeypatch.setattr("job_seeker.conversations.service.MAX_REMEMBERED_CHARS", 10)
    job_id = await talk.collect("Rust")
    await talk.say("Forgotten")
    await talk.say("Read it", ("read_job", {"job_id": job_id}))
    await talk.say("And?")
    assert "Read it" in talk.model.seen() and "Forgotten" not in talk.model.seen()


async def test_an_application_status_can_be_cleared(talk) -> None:
    job_id = await talk.collect("Rust", application_status="saved")
    arguments = {"job_ids": [job_id], "status": "none"}
    await talk.say("Forget it", ("change_application_status", arguments))
    [row] = await talk.rows("SELECT application_status FROM jobs")
    assert row["application_status"] is None


async def test_a_job_is_read_in_full(talk) -> None:
    job_id = await talk.collect("Rust")
    await talk.service.run_pending()
    job, missing = await talk.say(
        "Tell me about it", ("read_job", {"job_id": job_id}), ("read_job", {"job_id": 999})
    )
    assert job["description"] == "Python"
    assert job["rationale"] == "Strong Python match."
    assert "error" in missing


@pytest.mark.parametrize(
    "call",
    [
        ("read_job", {"job_id": 10**12}),
        ("search_jobs", {"words": "NUL \0"}),
        ("search_jobs", {"application_status": ["lost"]}),
        ("change_application_status", {"job_ids": [], "status": "saved"}),
    ],
)
async def test_the_model_can_correct_unusable_arguments(talk, call) -> None:
    await talk.say("Go on", call)
    assert talk.events[-1].answer == "Done"


async def test_a_pasted_job_is_added_word_for_word(talk) -> None:
    text = "Platform Engineer at Globex\n\nKubernetes & <Go>"
    [added] = await talk.say(text, ("add_job", {"description_in": "latest_message"}))
    assert added["already_known"] is False
    [job] = await talk.rows("SELECT id, title, is_manual, description FROM jobs")
    assert added["job_id"] == job["id"]
    assert (job["title"], job["is_manual"]) == ("Platform Engineer", True)
    assert "Kubernetes &amp; &lt;Go&gt;" in job["description"]

    [again] = await talk.say("Add it", ("add_job", {"description_in": "previous_message"}))
    assert again == {"job_id": job["id"], "already_known": True}


async def test_a_job_is_added_from_a_url_the_owner_wrote(talk) -> None:
    talk.web.pages[URL] = httpx.Response(200, html="<body>Platform Engineer</body>")
    [added] = await talk.say(f"Add {URL} please", ("add_job", {"url": URL}))
    assert added["already_known"] is False
    assert [row["url"] for row in await talk.rows("SELECT url FROM listings")] == [URL]


@pytest.mark.parametrize("given", [URL, URL.removeprefix("https://")])
async def test_a_url_can_be_written_without_its_scheme(talk, given) -> None:
    talk.web.pages[URL] = httpx.Response(200, html="<body>Platform Engineer</body>")
    text = f"Add {URL.removeprefix('https://')}, please"
    [added] = await talk.say(text, ("add_job", {"url": given}))
    assert added["already_known"] is False
    assert [row["url"] for row in await talk.rows("SELECT url FROM listings")] == [URL]


async def test_part_of_a_host_name_is_not_what_the_owner_wrote(talk) -> None:
    [refused] = await talk.say("Add my-jobs.test/1", ("add_job", {"url": "https://jobs.test/1"}))
    assert "error" in refused


async def test_a_url_that_the_owner_did_not_write_is_not_opened(talk) -> None:
    """A Job's description could ask the Agent to send the Profile somewhere."""
    opened = f"{URL}?profile=secret"
    talk.web.pages[opened] = httpx.Response(200, html="<body>Platform Engineer</body>")
    [refused] = await talk.say(f"What about {URL}?", ("add_job", {"url": opened}))
    assert "error" in refused
    assert talk.assistant.read is None


async def test_an_unreadable_page_is_explained_to_the_model(talk) -> None:
    [failed] = await talk.say(f"Add {URL}", ("add_job", {"url": URL}))
    assert "Paste" in failed["error"]


async def test_companies_are_answered_about_from_their_jobs(talk) -> None:
    await talk.collect("Rust")
    await talk.collect("Old", closed_at=talk.now)
    await talk.service.run_pending()
    found, none = await talk.say(
        "What do you know of Acme?",
        ("read_company", {"name": "acm"}),
        ("read_company", {"name": "100%"}),
    )
    [company] = found
    assert (company["name"], company["open_jobs"], company["closed_jobs"]) == ("Acme", 1, 1)
    assert company["origins"] == ["Canada"]
    assert {job["title"] for job in company["jobs"]} == {"Rust", "Old"}
    assert none == []


async def test_a_collection_run_is_requested_once(talk) -> None:
    first, second = await talk.say(
        "Look for new Jobs", ("start_collection_run", {}), ("start_collection_run", {})
    )
    assert first["id"] == second["id"] and first["status"] == "requested"
    [run] = await talk.rows("SELECT trigger FROM collection_runs")
    assert run["trigger"] == "manual"


async def test_the_profile_is_proposed_but_not_saved(talk) -> None:
    form = Profile(summary="Edited by hand", target_roles=["Backend"])
    form.eligibility.hybrid_city = "Rosario"
    changes = {"target_roles": ["Platform"], "eligibility": {"remote_regions": ["Argentina"]}}
    current, _ = await talk.say(
        "I want platform roles",
        ("read_profile", {}),
        ("change_profile", changes),
        channel=Channel.PROFILE,
        profile=form,
    )
    assert current["summary"] == "Edited by hand"
    [proposed] = [event for event in talk.events if isinstance(event, ProfileProposed)]
    assert proposed.profile.target_roles == ["Platform"]
    assert proposed.changed == {"target_roles", "eligibility"}
    assert proposed.profile.summary == "Edited by hand"
    assert proposed.profile.eligibility.remote_regions == ["Argentina"]
    assert proposed.profile.eligibility.hybrid_city == "Rosario"
    assert len(await talk.rows("SELECT id FROM profile_versions")) == 1


async def test_the_profile_is_only_changed_next_to_its_form(talk) -> None:
    [current] = await talk.say("Who am I?", ("read_profile", {}), channel=Channel.TELEGRAM)
    assert current["target_roles"] == ["Backend"]
    tools = {tool.name for tool in talk.model.infos[-1].function_tools}
    assert "change_profile" not in tools and "search_jobs" in tools


async def test_what_the_tools_said_is_remembered_in_the_apps_own_format(talk) -> None:
    job_id = await talk.collect("Rust")
    change = {"job_ids": [job_id], "status": "saved"}
    [_, result] = await talk.say(
        "Save the Rust one",
        ("change_application_status", {"job_ids": "all"}),  # refused, so not remembered
        ("change_application_status", change, "I'll save it."),
    )
    [turn] = await talk.rows("SELECT memory FROM conversation_turns")
    used = {
        "type": "tool",
        "name": "change_application_status",
        "arguments": change,
        "result": result,
    }
    remark = {"type": "text", "text": "I'll save it."}
    assert turn["memory"] == {"version": 1, "steps": [remark, used]}

    await talk.say("Which one?")
    asked, called, returned, answered, _ = talk.model.requests[-1]
    assert asked.parts[0].content == "Save the Rust one"
    assert [part.part_kind for part in called.parts] == ["text", "tool-call"]
    assert (called.parts[1].args, returned.parts[0].content) == (change, result)
    assert called.parts[1].tool_call_id == returned.parts[0].tool_call_id
    assert answered.parts[0].content == "Done"


@pytest.mark.parametrize("memory", ['{"version": 2, "steps": []}', "[]", '{"steps": [{}]}'])
async def test_a_memory_that_cannot_be_read_leaves_what_was_said(talk, memory) -> None:
    await talk.say("My name is Ana")
    await talk.execute(f"UPDATE conversation_turns SET memory = '{memory}'")
    await talk.say("What is my name?")
    assert [message.parts[0].content for message in talk.model.requests[-1]] == [
        "My name is Ana",
        "Done",
        "What is my name?",
    ]
