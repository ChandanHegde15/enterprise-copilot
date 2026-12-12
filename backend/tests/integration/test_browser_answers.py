"""Answers written by the visitor's own model in their browser (Module 11), through the API.

The browser is simulated: it takes the prompt from ``prepare``, "runs" a model on it (the
same reply functions the fake server model uses) and sends the reply to ``complete``. The
server runs without a model of its own (``LLM_ENABLED=false``), as in production.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models import Message
from tests.fakes import cite_first_passage
from tests.integration import test_answers
from tests.integration.test_answers import (
    OFF_TOPIC,
    ON_TOPIC,
    AppFactory,
    conv_url,
    fabricating_model,
    new_conversation,
    workspace_with_handbook,
)
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url

pytestmark = pytest.mark.integration

make_api = test_answers.make_api  # the fixture


@pytest.fixture
def api(make_api: AppFactory) -> TestClient:
    return make_api(llm=None, llm_enabled=False)


def prepare(
    api: TestClient,
    headers: dict[str, str],
    ws: str,
    conv: str,
    question: str = ON_TOPIC,
    kind: str = "local",
    expect: int = 200,
) -> dict:
    response = api.post(
        conv_url(ws, f"/{conv}/messages/prepare"),
        json={"question": question, "model_kind": kind},
        headers=headers,
    )
    assert response.status_code == expect, response.text
    return response.json()


def complete(
    api: TestClient,
    headers: dict[str, str],
    ws: str,
    conv: str,
    ticket: str,
    reply: str | None,
    *,
    error: str | None = None,
    model: str = "qwen3:4b",
    expect: int = 201,
) -> dict:
    response = api.post(
        conv_url(ws, f"/{conv}/messages/complete"),
        json={"ticket": ticket, "reply": reply, "model": model, "error": error},
        headers=headers,
    )
    assert response.status_code == expect, response.text
    return response.json()


def ws_url(ws: str) -> str:
    return f"/api/v1/workspaces/{ws}"


# --------------------------------------------------------------------------- happy path


async def test_local_model_answer_is_checked_and_stored(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner, ws, document = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)

    prepared = prepare(api, owner, ws, conv)

    # The server built the prompt (the browser only forwards it) and lists its passages.
    assert prepared["answer"] is None
    assert [m["role"] for m in prepared["messages"]] == ["system", "user"]
    assert '<evidence id="E1"' in prepared["messages"][1]["content"]
    assert prepared["evidence"][0]["id"] == "E1"
    assert prepared["evidence"][0]["document_id"] == document["id"]
    assert prepared["expires_in"] == 600

    reply = cite_first_passage(prepared["messages"])
    result = complete(api, owner, ws, conv, prepared["ticket"], reply)

    answer = result["answer"]
    assert result["question"]["content"] == ON_TOPIC
    assert answer["status"] == "answered"
    assert answer["model"] == "browser-local:qwen3:4b"
    assert answer["prompt_version"] == "v2"
    assert answer["citations"][0]["chunk_id"] == prepared["evidence"][0]["chunk_id"]

    # Kept in the conversation history like any other answer, with its audit trail.
    detail = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["title"] == ON_TOPIC
    async with AsyncSession(db_engine) as session:
        stored = await session.get(Message, uuid.UUID(answer["id"]))
        assert stored is not None and stored.audit is not None
        assert stored.audit["generated_in"] == "browser"
        assert stored.audit["model_kind"] == "local"
        assert stored.audit["evidence"][0]["chunk_id"] == prepared["evidence"][0]["chunk_id"]


def test_follow_up_prompt_carries_the_previous_turn(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    first = prepare(api, owner, ws, conv)
    complete(api, owner, ws, conv, first["ticket"], cite_first_passage(first["messages"]))

    second = prepare(api, owner, ws, conv, "and what should I do then?")

    assert "Earlier question: " + ON_TOPIC in second["messages"][1]["content"]


# --------------------------------------------------------- the checker still decides


def test_fabricated_reply_is_caught_by_the_checker(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)

    answer = complete(
        api, owner, ws, conv, prepared["ticket"], fabricating_model(prepared["messages"])
    )["answer"]

    assert answer["status"] == "answered"
    assert "moon" not in answer["content"] and "CEO" not in answer["content"]
    assert [c["number"] for c in answer["citations"]] == [1]


def test_reply_with_only_invented_citations_falls_back_to_quotes(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    invented = json.dumps(
        {"claims": [{"text": "It means aliens.", "citations": [{"id": "E9", "quote": "aliens"}]}]}
    )

    answer = complete(api, owner, ws, conv, prepared["ticket"], invented, model="evil")["answer"]

    assert (answer["status"], answer["fallback_reason"]) == ("fallback", "no_verified_citations")
    assert answer["model"] == "extractive"
    assert "aliens" not in answer["content"]


@pytest.mark.parametrize("error", ["unreachable", "timeout", "http_error", "truncated"])
def test_browser_model_error_gives_the_quoted_fallback(api: TestClient, error: str) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)

    answer = complete(api, owner, ws, conv, prepared["ticket"], None, error=error)["answer"]

    assert (answer["status"], answer["fallback_reason"]) == ("fallback", f"model_{error}")
    assert answer["citations"]


def test_unknown_browser_error_code_is_rejected(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    complete(api, owner, ws, conv, prepared["ticket"], None, error="evidence_changed", expect=422)


def test_weak_evidence_is_answered_at_prepare_without_a_model(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)

    prepared = prepare(api, owner, ws, conv, OFF_TOPIC)

    assert prepared["ticket"] is None and prepared["messages"] == []
    answer = prepared["answer"]["answer"]
    assert (answer["status"], answer["fallback_reason"]) == (
        "insufficient_evidence",
        "weak_evidence",
    )
    detail = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()
    assert len(detail["messages"]) == 2


def test_deleted_passage_means_the_reply_is_not_used(api: TestClient) -> None:
    owner, ws, document = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    assert api.delete(docs_url(ws, f"/{document['id']}"), headers=owner).status_code == 204

    answer = complete(
        api, owner, ws, conv, prepared["ticket"], cite_first_passage(prepared["messages"])
    )["answer"]

    assert answer["status"] != "answered"
    assert answer["citations"] == []


# ---------------------------------------------------------------- tickets are bound


def test_ticket_works_only_once(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    reply = cite_first_passage(prepared["messages"])
    complete(api, owner, ws, conv, prepared["ticket"], reply)

    again = complete(api, owner, ws, conv, prepared["ticket"], reply, expect=409)

    assert again["status"] == 409
    assert len(api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"]) == 2


def test_tampered_or_foreign_ticket_is_refused(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    payload, signature = prepared["ticket"].split(".")
    reply = cite_first_passage(prepared["messages"])

    complete(api, owner, ws, conv, f"{payload}x.{signature}", reply, expect=422)
    complete(api, owner, ws, conv, "not-a-ticket", reply, expect=422)
    # The untouched ticket still works afterwards.
    complete(api, owner, ws, conv, prepared["ticket"], reply)


def test_ticket_from_another_server_process_is_refused(make_api: AppFactory) -> None:
    first = make_api(llm=None, llm_enabled=False, answer_token_secret="a" * 32)
    second = make_api(llm=None, llm_enabled=False, answer_token_secret="b" * 32)
    owner, ws, _ = workspace_with_handbook(first)
    conv = new_conversation(first, owner, ws)
    prepared = prepare(first, owner, ws, conv)
    complete(second, owner, ws, conv, prepared["ticket"], "{}", expect=422)


def test_expired_ticket_is_refused(make_api: AppFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    api = make_api(llm=None, llm_enabled=False, answer_token_ttl_s=30)
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)

    import app.answers.client_model as client_model

    real_time = client_model.time.time
    monkeypatch.setattr(client_model.time, "time", lambda: real_time() + 31)
    complete(api, owner, ws, conv, prepared["ticket"], "{}", expect=422)


def test_ticket_for_another_conversation_or_user_gives_404(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    other_conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    reply = cite_first_passage(prepared["messages"])

    wrong_conv = complete(api, owner, ws, other_conv, prepared["ticket"], reply, expect=404)
    random_conv = complete(api, owner, ws, str(uuid.uuid4()), prepared["ticket"], reply, expect=404)
    assert wrong_conv["detail"] == random_conv["detail"]

    # A member of the same workspace with their own conversation cannot use it either.
    member = add_member(api, owner, ws)
    member_conv = new_conversation(api, member, ws)
    complete(api, member, ws, member_conv, prepared["ticket"], reply, expect=404)

    # Another workspace of the same owner: the ticket is bound to its workspace.
    ws2 = create_workspace(api, owner, "Second")
    conv2 = new_conversation(api, owner, ws2)
    complete(api, owner, ws2, conv2, prepared["ticket"], reply, expect=404)

    complete(api, owner, ws, conv, prepared["ticket"], reply)  # still valid where it belongs


def test_question_limit_is_counted_once_per_answer(make_api: AppFactory) -> None:
    api = make_api(llm=None, llm_enabled=False, questions_per_hour=1)
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    prepared = prepare(api, owner, ws, conv)
    complete(api, owner, ws, conv, prepared["ticket"], cite_first_passage(prepared["messages"]))

    refused = prepare(api, owner, ws, conv, expect=429)

    assert refused["limit"] == "question"


# ------------------------------------------------------------------- the owner's gate


def test_cloud_models_need_the_owners_permission(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    member = add_member(api, owner, ws)
    conv = new_conversation(api, member, ws)

    assert api.get(ws_url(ws), headers=member).json()["allow_cloud_models"] is False
    refused = prepare(api, member, ws, conv, kind="cloud", expect=403)
    assert "owner" in refused["detail"]
    prepare(api, member, ws, conv, kind="local")  # local models are always fine

    # Only the owner can change the setting.
    response = api.patch(ws_url(ws), json={"allow_cloud_models": True}, headers=member)
    assert response.status_code == 403
    response = api.patch(ws_url(ws), json={"allow_cloud_models": True}, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["allow_cloud_models"] is True
    assert response.json()["name"] == "Answers"

    prepared = prepare(api, member, ws, conv, kind="cloud")
    answer = complete(
        api,
        member,
        ws,
        conv,
        prepared["ticket"],
        cite_first_passage(prepared["messages"]),
        model="gpt-4o-mini",
    )["answer"]
    assert answer["model"] == "browser-cloud:gpt-4o-mini"


def test_owner_can_rename_and_bad_updates_are_rejected(api: TestClient) -> None:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Old name")
    renamed = api.patch(ws_url(ws), json={"name": "  New name "}, headers=owner)
    assert renamed.status_code == 200 and renamed.json()["name"] == "New name"
    assert api.patch(ws_url(ws), json={"name": "   "}, headers=owner).status_code == 422
    assert (
        api.patch(ws_url(ws), json={"allow_cloud_models": "maybe"}, headers=owner).status_code
        == 422
    )
    listed = api.get("/api/v1/workspaces", headers=owner).json()
    assert [w["allow_cloud_models"] for w in listed] == [False]
