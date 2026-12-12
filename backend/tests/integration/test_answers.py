"""Grounded answers through the API (PostgreSQL + Qdrant, fake embedder and fake model):
cited answers, insufficient evidence, the extractive fallback, the audit trail, feedback,
and isolation between users and workspaces."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.answers.llm import LLMProvider
from app.main import create_app
from app.models import Chunk, Citation, Conversation, Feedback, Message, MessageRole
from tests.conftest import UNREACHABLE_QDRANT_URL, make_settings
from tests.fakes import FakeEmbedder, FakeLLM, evidence_in
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url
from tests.integration.test_search import HANDBOOK, SECRET, upload_indexed

pytestmark = pytest.mark.integration

# The fake embedder is a bag of words: questions sharing words with a passage score ~0.3+,
# unrelated ones close to 0.
MIN_SCORE = 0.2
ON_TOPIC = "What does error code E4021 mean?"
OFF_TOPIC = "Which football club won the league in 1998?"

AppFactory = Callable[..., TestClient]


@pytest.fixture
def make_api(migrated_database: str, qdrant_url: str, tmp_path: Path) -> Iterator[AppFactory]:
    clients: list[TestClient] = []

    def factory(llm: LLMProvider | None = None, **overrides: object) -> TestClient:
        values: dict[str, object] = {
            "database_url": migrated_database,
            "qdrant_url": qdrant_url,
            "storage_dir": str(tmp_path / "uploads"),
            "min_evidence_score": MIN_SCORE,
        }
        values.update(overrides)
        app = create_app(make_settings(**values), embedder=FakeEmbedder(), llm=llm)
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM()


@pytest.fixture
def api(make_api: AppFactory, llm: FakeLLM) -> TestClient:
    return make_api(llm)


def conv_url(workspace_id: str, suffix: str = "") -> str:
    return f"/api/v1/workspaces/{workspace_id}/conversations{suffix}"


def feedback_url(workspace_id: str, message_id: str) -> str:
    return f"/api/v1/workspaces/{workspace_id}/messages/{message_id}/feedback"


def new_conversation(api: TestClient, headers: dict[str, str], ws: str, **body: object) -> str:
    response = api.post(conv_url(ws), json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def ask(api: TestClient, headers: dict[str, str], ws: str, conv: str, question: str) -> dict:
    response = api.post(
        conv_url(ws, f"/{conv}/messages"), json={"question": question}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def workspace_with_handbook(api: TestClient) -> tuple[dict[str, str], str, dict]:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Answers")
    document = upload_indexed(api, owner, ws, data=HANDBOOK)
    return owner, ws, document


def chunk_ids_of(api: TestClient, headers: dict[str, str], ws: str, document_id: str) -> set:
    chunks = api.get(docs_url(ws, f"/{document_id}/chunks"), headers=headers).json()
    return {c["id"] for c in chunks}


# ---------------------------------------------------------- checkpoint 1: cited answer


def test_question_returns_a_cited_answer(api: TestClient, llm: FakeLLM) -> None:
    owner, ws, document = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)

    result = ask(api, owner, ws, conv, ON_TOPIC)

    question, answer = result["question"], result["answer"]
    assert (question["role"], question["content"], question["status"]) == (
        "user",
        ON_TOPIC,
        None,
    )
    assert answer["role"] == "assistant"
    assert answer["status"] == "answered"
    assert answer["content"].endswith("[1]")
    assert "E4021" in answer["content"]
    assert answer["claims"] == [{"text": answer["content"][:-4], "sources": [1]}]
    [citation] = answer["citations"]
    assert citation["number"] == 1
    assert citation["document_id"] == document["id"]
    assert citation["filename"] == "handbook.pdf"
    assert citation["page"] == 2
    assert citation["chunk_id"] in chunk_ids_of(api, owner, ws, document["id"])
    assert "E4021" in citation["quote"]
    assert answer["model"] == "fake-model"
    assert answer["prompt_version"] == "v2"
    assert answer["search_mode"] == "hybrid"
    assert answer["fallback_reason"] is None
    assert answer["latency_ms"] >= 0
    # The model saw the right passage first.
    assert "E4021" in evidence_in(llm.calls[0])["E1"]


async def test_answer_is_stored_with_its_audit_trail(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    """Requirement R8: model, prompt version, sources and latency are stored."""
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    answer_id = ask(api, owner, ws, conv, ON_TOPIC)["answer"]["id"]

    async with AsyncSession(db_engine) as session:
        message = await session.get(Message, uuid.UUID(answer_id))
        assert message is not None
        assert (message.model, message.prompt_version, message.search_mode) == (
            "fake-model",
            "v2",
            "hybrid",
        )
        assert message.latency_ms is not None
        audit = message.audit or {}
        assert audit["evidence_score"] >= MIN_SCORE
        assert audit["evidence"] and {"chunk_id", "score"} <= set(audit["evidence"][0])
        assert {"retrieval_ms", "generation_ms", "model_ms"} <= set(audit)
        citations = (
            await session.scalars(select(Citation).where(Citation.message_id == message.id))
        ).all()
        assert [c.number for c in citations] == [1]
        assert citations[0].workspace_id == message.workspace_id


def test_conversation_history_is_kept_in_order(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    ask(api, owner, ws, conv, ON_TOPIC)
    ask(api, owner, ws, conv, "How many days of paid leave do employees get?")

    detail = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()
    assert detail["title"] == ON_TOPIC  # the first question names the conversation
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"] * 2
    assert detail["messages"][2]["content"].startswith("How many days")
    assert detail["messages"][1]["citations"][0]["page"] == 2
    assert detail["messages"][3]["citations"][0]["page"] == 3

    listing = api.get(conv_url(ws), headers=owner).json()
    assert [c["id"] for c in listing] == [conv]


def test_explicit_title_is_kept_and_long_questions_are_shortened(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    titled = new_conversation(api, owner, ws, title="  Backups  ")
    ask(api, owner, ws, titled, ON_TOPIC)
    assert api.get(conv_url(ws, f"/{titled}"), headers=owner).json()["title"] == "Backups"

    untitled = new_conversation(api, owner, ws)
    ask(api, owner, ws, untitled, "error code E4021 " * 20)
    title = api.get(conv_url(ws, f"/{untitled}"), headers=owner).json()["title"]
    assert len(title) <= 80 and title.endswith("…")


def test_most_recent_conversation_is_listed_first(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    first = new_conversation(api, owner, ws, title="first")
    second = new_conversation(api, owner, ws, title="second")
    ask(api, owner, ws, first, ON_TOPIC)
    assert [c["id"] for c in api.get(conv_url(ws), headers=owner).json()] == [first, second]


# --------------------------------------------- checkpoint 2: fabricated citation removed


def fabricating_model(messages: list[dict[str, str]]) -> str:
    """Cites a passage it was never given, misquotes a real one, and gets one right."""
    real = evidence_in(messages)["E1"].split(".")[0]
    return json.dumps(
        {
            "claims": [
                {
                    "text": "Backups also go to the moon.",
                    "citations": [{"id": "E42", "quote": "backups are stored on the moon"}],
                },
                {
                    "text": "The CEO approved this.",
                    "citations": [{"id": "E1", "quote": "approved by the chief executive officer"}],
                },
                {"text": f"{real}.", "citations": [{"id": "E1", "quote": real}]},
            ]
        }
    )


def test_fabricated_citations_never_reach_the_user(make_api: AppFactory) -> None:
    api = make_api(FakeLLM(fabricating_model))
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)

    answer = ask(api, owner, ws, conv, ON_TOPIC)["answer"]

    assert answer["status"] == "answered"
    assert "moon" not in answer["content"] and "CEO" not in answer["content"]
    assert [c["text"] for c in answer["claims"]] == [
        "Error code E4021 means the backup disk is full."
    ]
    assert [c["number"] for c in answer["citations"]] == [1]


async def test_rejected_citations_are_audited(make_api: AppFactory, db_engine: AsyncEngine) -> None:
    api = make_api(FakeLLM(fabricating_model))
    owner, ws, _ = workspace_with_handbook(api)
    answer_id = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]["id"]
    async with AsyncSession(db_engine) as session:
        message = await session.get(Message, uuid.UUID(answer_id))
        assert message is not None and message.audit is not None
        assert message.audit["rejected_citations"] == [
            {"evidence_id": "E42", "reason": "unknown_evidence"},
            {"evidence_id": "E1", "reason": "quote_not_found"},
        ]
        assert message.audit["removed_claims"] == 2


# ---------------------------------------------- checkpoint 3: "insufficient evidence"


def test_off_topic_question_gets_insufficient_evidence(api: TestClient, llm: FakeLLM) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)

    answer = ask(api, owner, ws, conv, OFF_TOPIC)["answer"]

    assert answer["status"] == "insufficient_evidence"
    assert answer["content"].startswith("I couldn't find enough evidence")
    assert (answer["citations"], answer["claims"]) == ([], [])
    assert answer["fallback_reason"] == "weak_evidence"
    assert llm.calls == []  # the model is not asked to guess


def test_empty_workspace_gets_insufficient_evidence(api: TestClient, llm: FakeLLM) -> None:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Empty")
    answer = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]
    assert answer["status"] == "insufficient_evidence"
    assert llm.calls == []


def test_model_declining_gives_insufficient_evidence(make_api: AppFactory) -> None:
    api = make_api(FakeLLM('{"insufficient_evidence": true, "claims": []}'))
    owner, ws, _ = workspace_with_handbook(api)
    answer = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]
    assert (answer["status"], answer["fallback_reason"]) == (
        "insufficient_evidence",
        "model_declined",
    )


# ------------------------------------------------ checkpoint 4: model offline → fallback


def test_model_offline_falls_back_to_extractive(make_api: AppFactory) -> None:
    """The real HTTP client pointed at a port where nothing listens."""
    api = make_api(llm=None)  # settings use the unreachable LLM URL from make_settings
    owner, ws, document = workspace_with_handbook(api)

    answer = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]

    assert answer["status"] == "fallback"
    assert answer["fallback_reason"] == "model_unreachable"
    assert answer["model"] == "extractive"
    assert answer["prompt_version"] is None
    assert answer["content"].startswith("Error code E4021 means the backup disk is full. [1]")
    assert answer["citations"][0]["page"] == 2
    chunks = chunk_ids_of(api, owner, ws, document["id"])
    assert all(c["chunk_id"] in chunks for c in answer["citations"])


def test_model_turned_off_uses_the_extractive_answer(make_api: AppFactory) -> None:
    api = make_api(llm=FakeLLM(), llm_enabled=False)
    owner, ws, _ = workspace_with_handbook(api)
    answer = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]
    assert (answer["status"], answer["fallback_reason"]) == ("fallback", "llm_disabled")


def test_garbled_model_reply_falls_back(make_api: AppFactory) -> None:
    api = make_api(FakeLLM("Sure! The answer is that the disk is full."))
    owner, ws, _ = workspace_with_handbook(api)
    answer = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]
    assert (answer["status"], answer["fallback_reason"]) == ("fallback", "model_invalid_json")
    assert answer["citations"]


def test_search_down_gives_503_and_saves_nothing(make_api: AppFactory) -> None:
    api = make_api(FakeLLM(), qdrant_url=UNREACHABLE_QDRANT_URL)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "No search")
    conv = new_conversation(api, owner, ws)
    response = api.post(
        conv_url(ws, f"/{conv}/messages"), json={"question": ON_TOPIC}, headers=owner
    )
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    assert api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"] == []


@pytest.mark.parametrize("question", ["", "   ", "x" * 2001])
def test_invalid_questions_are_rejected(api: TestClient, question: str) -> None:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Validation")
    conv = new_conversation(api, owner, ws)
    response = api.post(
        conv_url(ws, f"/{conv}/messages"), json={"question": question}, headers=owner
    )
    assert response.status_code == 422


# ----------------------------------------------------------------------------- feedback


async def test_feedback_is_one_changeable_vote(api: TestClient, db_engine: AsyncEngine) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    answer_id = ask(api, owner, ws, conv, ON_TOPIC)["answer"]["id"]

    up = api.post(feedback_url(ws, answer_id), json={"rating": 1}, headers=owner)
    assert up.status_code == 200, up.text
    assert up.json() == {"message_id": answer_id, "rating": 1, "comment": None}
    down = api.post(
        feedback_url(ws, answer_id), json={"rating": -1, "comment": " wrong page "}, headers=owner
    )
    assert down.json()["comment"] == "wrong page"

    messages = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"]
    assert [m["feedback"] for m in messages] == [None, -1]
    async with AsyncSession(db_engine) as session:
        rows = (
            await session.scalars(
                select(Feedback).where(Feedback.message_id == uuid.UUID(answer_id))
            )
        ).all()
        assert [(r.rating, r.comment) for r in rows] == [(-1, "wrong page")]


@pytest.mark.parametrize(
    "body", [{"rating": 0}, {"rating": 2}, {}, {"rating": 1, "comment": "x" * 1001}]
)
def test_invalid_feedback_is_rejected(api: TestClient, body: dict) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    answer_id = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["answer"]["id"]
    assert api.post(feedback_url(ws, answer_id), json=body, headers=owner).status_code == 422


def test_feedback_only_on_answers(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    question_id = ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)["question"]["id"]
    response = api.post(feedback_url(ws, question_id), json={"rating": 1}, headers=owner)
    assert response.status_code == 422


# ------------------------------------------------------------------- deletion behaviour


async def test_deleting_a_conversation_removes_its_messages(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    answer_id = ask(api, owner, ws, conv, ON_TOPIC)["answer"]["id"]
    api.post(feedback_url(ws, answer_id), json={"rating": 1}, headers=owner)

    assert api.delete(conv_url(ws, f"/{conv}"), headers=owner).status_code == 204
    assert api.get(conv_url(ws, f"/{conv}"), headers=owner).status_code == 404
    async with AsyncSession(db_engine) as session:
        conv_id = uuid.UUID(conv)
        for model, column in (
            (Message, Message.conversation_id),
            (Citation, Citation.message_id),
            (Feedback, Feedback.message_id),
        ):
            value = conv_id if model is Message else uuid.UUID(answer_id)
            assert (
                await session.scalar(select(func.count()).select_from(model).where(column == value))
                == 0
            )


def test_citations_survive_document_deletion_as_a_snapshot(api: TestClient) -> None:
    owner, ws, document = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    ask(api, owner, ws, conv, ON_TOPIC)
    assert api.delete(docs_url(ws, f"/{document['id']}"), headers=owner).status_code == 204

    citation = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"][1]["citations"][
        0
    ]
    assert (citation["chunk_id"], citation["document_id"]) == (None, None)
    assert (citation["filename"], citation["page"]) == ("handbook.pdf", 2)
    assert "E4021" in citation["quote"]


# ------------------------------------------------------------------------- leak tests


def test_outsider_gets_404_on_everything(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    answer_id = ask(api, owner, ws, conv, ON_TOPIC)["answer"]["id"]

    outsider = login(api, unique_email("outsider"))
    own_ws = create_workspace(api, outsider, "Outsider")
    attempts = [
        api.get(conv_url(ws), headers=outsider),
        api.post(conv_url(ws), json={}, headers=outsider),
        api.get(conv_url(ws, f"/{conv}"), headers=outsider),
        api.post(conv_url(ws, f"/{conv}/messages"), json={"question": ON_TOPIC}, headers=outsider),
        api.delete(conv_url(ws, f"/{conv}"), headers=outsider),
        api.post(feedback_url(ws, answer_id), json={"rating": -1}, headers=outsider),
        # A's IDs through the outsider's own workspace.
        api.get(conv_url(own_ws, f"/{conv}"), headers=outsider),
        api.post(
            conv_url(own_ws, f"/{conv}/messages"), json={"question": ON_TOPIC}, headers=outsider
        ),
        api.delete(conv_url(own_ws, f"/{conv}"), headers=outsider),
        api.post(feedback_url(own_ws, answer_id), json={"rating": -1}, headers=outsider),
    ]
    assert [r.status_code for r in attempts] == [404] * len(attempts)
    assert api.get(conv_url(own_ws), headers=outsider).json() == []
    # Nothing changed for the owner.
    detail = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()
    assert len(detail["messages"]) == 2 and detail["messages"][1]["feedback"] is None


def test_conversations_are_private_to_their_author(api: TestClient) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    answer_id = ask(api, owner, ws, conv, ON_TOPIC)["answer"]["id"]
    member = add_member(api, owner, ws)

    assert api.get(conv_url(ws), headers=member).json() == []
    assert api.get(conv_url(ws, f"/{conv}"), headers=member).status_code == 404
    assert (
        api.post(
            conv_url(ws, f"/{conv}/messages"), json={"question": ON_TOPIC}, headers=member
        ).status_code
        == 404
    )
    assert api.delete(conv_url(ws, f"/{conv}"), headers=member).status_code == 404
    assert (
        api.post(feedback_url(ws, answer_id), json={"rating": 1}, headers=member).status_code == 404
    )
    # The member can still ask questions of the same documents in a conversation of their own.
    mine = new_conversation(api, member, ws)
    assert ask(api, member, ws, mine, ON_TOPIC)["answer"]["status"] == "answered"


def test_answers_only_use_the_askers_workspace(api: TestClient, llm: FakeLLM) -> None:
    """The same handbook in A and B, a secret only in A: B's answers never see A's passages."""
    owner_a, ws_a, _ = workspace_with_handbook(api)
    secret = upload_indexed(api, owner_a, ws_a, filename="secret.md", data=SECRET)
    secret_chunks = chunk_ids_of(api, owner_a, ws_a, secret["id"])
    a_chunks = secret_chunks | {
        c
        for d in api.get(docs_url(ws_a), headers=owner_a).json()
        for c in chunk_ids_of(api, owner_a, ws_a, d["id"])
    }
    owner_b, ws_b, handbook_b = workspace_with_handbook(api)
    b_chunks = chunk_ids_of(api, owner_b, ws_b, handbook_b["id"])
    conv_b = new_conversation(api, owner_b, ws_b)

    for question in ("What is the vault password for project falcon?", ON_TOPIC):
        llm.calls.clear()
        answer = ask(api, owner_b, ws_b, conv_b, question)["answer"]
        assert "tangerine" not in answer["content"]
        assert {c["chunk_id"] for c in answer["citations"]} <= b_chunks
        assert not {c["chunk_id"] for c in answer["citations"]} & a_chunks
        for call in llm.calls:
            assert "tangerine" not in json.dumps(call)

    # A asking the same question does find its own secret.
    conv_a = new_conversation(api, owner_a, ws_a)
    answer_a = ask(api, owner_a, ws_a, conv_a, "What is the vault password for project falcon?")
    assert answer_a["answer"]["citations"][0]["chunk_id"] in secret_chunks


async def test_database_keeps_messages_in_their_conversations_workspace(
    api: TestClient, db_session: AsyncSession
) -> None:
    owner, ws_a, _ = workspace_with_handbook(api)
    ws_b = create_workspace(api, owner, "Other")
    conv = new_conversation(api, owner, ws_a)
    db_session.add(
        Message(
            workspace_id=uuid.UUID(ws_b),  # does not match the conversation's workspace
            conversation_id=uuid.UUID(conv),
            role=MessageRole.USER,
            content="sneaky",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_database_requires_a_status_on_answers(
    api: TestClient, db_session: AsyncSession
) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    conv = new_conversation(api, owner, ws)
    conversation = await db_session.get(Conversation, uuid.UUID(conv))
    assert conversation is not None
    db_session.add(
        Message(
            workspace_id=conversation.workspace_id,
            conversation_id=conversation.id,
            role=MessageRole.ASSISTANT,  # an answer must have a status
            content="no status",
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_citation_chunks_exist_in_the_same_workspace(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner, ws, _ = workspace_with_handbook(api)
    ask(api, owner, ws, new_conversation(api, owner, ws), ON_TOPIC)
    async with AsyncSession(db_engine) as session:
        mismatched = await session.scalar(
            select(func.count())
            .select_from(Citation)
            .join(Chunk, Chunk.id == Citation.chunk_id)
            .where(Chunk.workspace_id != Citation.workspace_id)
        )
        assert mismatched == 0
