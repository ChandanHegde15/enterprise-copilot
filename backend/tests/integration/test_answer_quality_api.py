"""Follow-up questions and streamed answers through the API (Module 10, part 2), with PostgreSQL,
Qdrant, the fake embedder and the fake model."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import UNREACHABLE_QDRANT_URL
from tests.fakes import FakeLLM
from tests.integration import test_answers
from tests.integration.test_answers import ON_TOPIC, AppFactory, ask, conv_url, new_conversation
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_search import upload_indexed

pytestmark = pytest.mark.integration
make_api = test_answers.make_api  # the fixture

LEAVE_DOC = (
    b"# Leave\n\n"
    b"Full-time employees receive 28 days of paid annual leave per calendar year, plus public\n"
    b"holidays. Part-time employees receive leave in proportion to their contracted hours.\n\n"
    b"# Hotels\n\n"
    b"The nightly hotel limit is 150 euros in most cities and 220 euros in Paris.\n"
)


def workspace_with(api: TestClient, data: bytes) -> tuple[dict[str, str], str]:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Quality")
    upload_indexed(api, owner, ws, data=data, filename="handbook.md")
    return owner, ws


def read_events(response) -> list[tuple[str, dict]]:  # noqa: ANN001
    events: list[tuple[str, dict]] = []
    for block in response.text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


# ---------------------------------------------------------------------------- follow-ups


def test_follow_up_is_searched_with_the_previous_question(make_api: AppFactory) -> None:
    """Checkpoint: "and for part-timers?" after the leave question gets the part-time rule."""
    api = make_api(llm=None, llm_enabled=False)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)

    first = ask(api, owner, ws, conv, "How many days of paid leave do I get?")["answer"]
    assert "28 days" in first["claims"][0]["text"]
    assert first["search_query"] is None  # a new question is searched as it is

    follow = ask(api, owner, ws, conv, "and for part-timers?")["answer"]
    assert follow["status"] == "fallback"
    assert follow["claims"][0]["text"].startswith("Part-time employees receive leave")
    assert follow["search_query"] == "How many days of paid leave do I get? and for part-timers?"

    # Stored: the conversation shows the same search text.
    stored = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"]
    assert stored[-1]["search_query"] == follow["search_query"]

    # A new question in the same conversation is not combined.
    hotel = ask(api, owner, ws, conv, "What is the nightly hotel limit in Paris?")["answer"]
    assert hotel["search_query"] is None
    assert "220 euros" in hotel["claims"][0]["text"]


def test_model_gets_the_previous_turn_for_a_follow_up(make_api: AppFactory) -> None:
    llm = FakeLLM()
    api = make_api(llm)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)
    ask(api, owner, ws, conv, "How many days of paid leave do I get?")
    assert "Earlier question" not in llm.calls[0][1]["content"]

    ask(api, owner, ws, conv, "and for part-timers?")
    user = llm.calls[1][1]["content"]
    assert "Earlier question: How many days of paid leave do I get?" in user
    assert "Earlier answer: According to the documents" in user
    assert user.endswith("Question: and for part-timers?")


def test_without_a_model_an_uncovered_question_is_declined(make_api: AppFactory) -> None:
    api = make_api(llm=None, llm_enabled=False)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)
    answer = ask(api, owner, ws, conv, "Do we get a bonus for referring an employee?")["answer"]
    assert (answer["status"], answer["citations"]) == ("insufficient_evidence", [])


# ----------------------------------------------------------------------------- streaming


def stream(api: TestClient, headers: dict[str, str], ws: str, conv: str, question: str):  # noqa: ANN201
    return api.post(
        conv_url(ws, f"/{conv}/messages/stream"), json={"question": question}, headers=headers
    )


def test_streamed_answer_sends_stages_claims_then_the_stored_answer(
    make_api: AppFactory,
) -> None:
    llm = FakeLLM()
    api = make_api(llm)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)

    response = stream(api, owner, ws, conv, "How many days of paid leave do I get?")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = read_events(response)
    names = [name for name, _ in events]
    assert names == ["stage", "stage", "claim", "done"]
    assert [data["stage"] for name, data in events if name == "stage"] == ["searching", "writing"]
    assert llm.streamed == 1

    claim = events[2][1]
    done = events[3][1]
    assert claim["text"] == done["answer"]["claims"][0]["text"]
    assert claim["citations"][0]["quote"] == done["answer"]["citations"][0]["quote"]
    assert done["answer"]["status"] == "answered"
    assert done["question"]["content"] == "How many days of paid leave do I get?"

    stored = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()
    assert [m["id"] for m in stored["messages"]] == [done["question"]["id"], done["answer"]["id"]]
    assert stored["title"] == "How many days of paid leave do I get?"


def test_streamed_fallback_has_no_claim_events_but_the_same_answer(make_api: AppFactory) -> None:
    api = make_api(llm=None, llm_enabled=False)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)
    events = read_events(stream(api, owner, ws, conv, "What is the hotel limit in Paris?"))
    assert [name for name, _ in events] == ["stage", "stage", "done"]
    answer = events[-1][1]["answer"]
    assert answer["status"] == "fallback" and "220 euros" in answer["content"]


def test_streaming_checks_access_and_limits_before_the_stream(make_api: AppFactory) -> None:
    api = make_api(FakeLLM(), questions_per_hour=1)
    owner, ws = workspace_with(api, LEAVE_DOC)
    conv = new_conversation(api, owner, ws)

    outsider = login(api, unique_email("outsider"))
    assert stream(api, outsider, ws, conv, ON_TOPIC).status_code == 404

    assert stream(api, owner, ws, conv, ON_TOPIC).status_code == 200
    limited = stream(api, owner, ws, conv, ON_TOPIC)
    assert limited.status_code == 429
    assert limited.headers["content-type"].startswith("application/problem+json")


def test_search_down_sends_an_error_event_and_saves_nothing(make_api: AppFactory) -> None:
    api = make_api(FakeLLM(), qdrant_url=UNREACHABLE_QDRANT_URL)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "No search")
    conv = new_conversation(api, owner, ws)
    events = read_events(stream(api, owner, ws, conv, ON_TOPIC))
    assert events[-1][0] == "error"
    assert events[-1][1]["status"] == 503
    assert api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"] == []
