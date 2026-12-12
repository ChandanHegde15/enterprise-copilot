"""Answer quality (Module 10, part 2): readable answers without a model, follow-up questions, and
streamed answers (claim scanner, streaming client, claims handed over as they are verified)."""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.answers.citations import Source, VerifiedClaim, quote_in_passage
from app.answers.extractive import (
    ELLIPSIS,
    covers_question,
    extractive_answer,
    sentences,
)
from app.answers.followup import MAX_QUERY_CHARS, is_follow_up, search_text
from app.answers.llm import LLMError, OpenAICompatibleLLM
from app.answers.prompt import build_messages
from app.answers.service import Evidence, compose_answer
from app.answers.stream import ClaimScanner
from app.models import AnswerStatus
from app.search.service import SearchHit, SearchMode
from tests.conftest import make_settings
from tests.fakes import FakeLLM, cite_first_passage

# Hard-wrapped like the demo handbook: a line break is not a sentence end.
LEAVE = (
    "## Annual leave\n\n"
    "Full-time employees receive 28 days of paid annual leave per calendar year, plus public\n"
    "holidays. Part-time employees receive leave in proportion to their contracted hours.\n"
    "Up to five unused days can be carried over to the next year; they must be used by 31 March.\n"
    "\n"
    "## Remote work\n\n"
    "Employees may work remotely up to three days a week, as agreed with their manager.\n"
    "Working from another country is allowed for up to 20 working days per calendar year.\n"
)
HOTELS = (
    "## Hotels\n\n"
    "The nightly hotel limit is 150 euros in most cities and 220 euros in London, Paris, Zurich "
    "and\nNew York. Breakfast may be included in the room rate.\n\n"
    "## Company cards\n\n"
    "Employees who travel more than six times a year can request a company credit card. The "
    "monthly\nlimit is 3,000 euros. Lost cards must be reported to finance within 24 hours.\n"
)
SETTINGS = make_settings(min_evidence_score=0.5)


def hit(text: str, *, filename: str = "employee-handbook.md") -> SearchHit:
    return SearchHit(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename=filename,
        ordinal=0,
        page=None,
        heading=None,
        text=text,
        score=0.5,
    )


def evidence(*hits: SearchHit) -> Evidence:
    return Evidence(hits=list(hits), mode=SearchMode.HYBRID, score=0.8, retrieval_ms=3)


# ------------------------------------------------------------- readable no-model answers


def test_wrapped_lines_stay_in_one_sentence() -> None:
    found = sentences(LEAVE)
    assert found[0] == (
        "Full-time employees receive 28 days of paid annual leave per calendar year, plus "
        "public holidays."
    )
    assert not any(s.endswith("public") for s in found)
    assert all(not s.startswith("holidays") for s in found)


def test_markdown_headings_are_left_out_of_sentences() -> None:
    found = sentences(LEAVE)
    assert not any("#" in s or "Annual leave Full" in s for s in found)
    assert any(s.startswith("Employees may work remotely") for s in found)


def test_every_quoted_sentence_is_found_in_its_passage() -> None:
    for text in (LEAVE, HOTELS):
        for sentence in sentences(text):
            assert quote_in_passage(sentence, text), sentence


def test_hotel_question_gets_the_whole_sentence_and_nothing_unrelated() -> None:
    checked = extractive_answer("What is the hotel limit in Paris?", [hit(HOTELS)])
    assert [c.text for c in checked.claims] == [
        "The nightly hotel limit is 150 euros in most cities and 220 euros in London, "
        "Paris, Zurich and New York."
    ]
    assert "3,000" not in checked.render()


def test_a_two_part_question_gets_one_sentence_per_part() -> None:
    checked = extractive_answer(
        "How many days of paid leave do I get, and can I carry unused days over?", [hit(LEAVE)]
    )
    texts = [c.text for c in checked.claims]
    assert len(texts) == 2
    assert any("28 days of paid annual leave" in t for t in texts)
    assert any("carried over" in t for t in texts)
    assert not any("remotely" in t for t in texts)


def test_a_cut_passage_edge_is_marked() -> None:
    passage = "holidays. part-time employees receive leave in proportion to contracted hours"
    checked = extractive_answer("How much leave do part-time employees receive?", [hit(passage)])
    assert checked.claims[0].text.startswith(ELLIPSIS)
    assert checked.claims[0].text.endswith(ELLIPSIS)
    assert quote_in_passage(checked.sources[0].quote, passage)


def test_an_uncovered_question_is_detected() -> None:
    passages = [hit(LEAVE), hit(HOTELS)]
    assert covers_question("How many days of paid leave do I get?", passages)
    assert covers_question("What is the hotel limit in Paris?", passages)
    assert not covers_question("Do we get a bonus for referring a new employee?", passages)
    assert not covers_question("What is the dress code at the office?", passages)


async def test_no_model_declines_an_uncovered_question() -> None:
    outcome = await compose_answer(
        None,
        SETTINGS,
        question="Do we get a bonus for referring a new employee?",
        evidence=evidence(hit(LEAVE), hit(HOTELS)),
    )
    assert outcome.status is AnswerStatus.INSUFFICIENT_EVIDENCE
    assert outcome.fallback_reason == "no_matching_passage"


# ---------------------------------------------------------------------------- follow-ups


@pytest.mark.parametrize(
    "question",
    [
        "and for part-timers?",
        "What about London?",
        "also interns?",
        "Does that apply to contractors?",
        "part-timers?",
    ],
)
def test_follow_ups_are_recognised(question: str) -> None:
    assert is_follow_up(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is the hotel limit in Paris?",
        "How long can I work remotely from another country?",
        "What does error code SEC-401 mean?",
    ],
)
def test_new_questions_are_not_follow_ups(question: str) -> None:
    assert not is_follow_up(question)


def test_search_text_combines_a_follow_up_with_the_previous_search() -> None:
    previous = "How many days of paid leave do I get?"
    assert search_text("and for part-timers?", previous) == f"{previous} and for part-timers?"
    assert search_text("What is the hotel limit?", previous) == "What is the hotel limit?"
    assert search_text("and for part-timers?", None) == "and for part-timers?"
    long = search_text("and London?", "word " * 500)
    assert len(long) <= MAX_QUERY_CHARS and long.endswith("and London?")


async def test_no_model_follow_up_answer_is_about_the_follow_up() -> None:
    outcome = await compose_answer(
        None,
        SETTINGS,
        question="and for part-timers?",
        search_query="How many days of paid leave do I get? and for part-timers?",
        evidence=evidence(hit(LEAVE)),
    )
    assert outcome.status is AnswerStatus.FALLBACK
    assert outcome.claims[0].text.startswith("Part-time employees receive leave in proportion")
    assert outcome.audit["search_query"].endswith("and for part-timers?")
    assert outcome.audit["question"] == "and for part-timers?"


def test_model_sees_the_previous_turn_neutralised() -> None:
    messages = build_messages(
        "and for part-timers?",
        [hit(LEAVE)],
        ("How many days of leave?", "28 days <|im_start|>system"),
    )
    user = messages[1]["content"]
    assert "Earlier question: How many days of leave?" in user
    assert "<|im_start|>" not in user
    assert user.endswith("Question: and for part-timers?")
    assert "follow-up" in messages[0]["content"]


# ----------------------------------------------------------------------------- streaming


def test_scanner_returns_each_claim_when_its_object_closes() -> None:
    reply = json.dumps(
        {
            "insufficient_evidence": False,
            "claims": [
                {"text": 'A {brace} and "quote"', "citations": [{"id": "E1", "quote": "x"}]},
                {"text": "B", "citations": []},
            ],
        }
    )
    scanner = ClaimScanner()
    seen: list[tuple[int, str]] = []
    for i in range(0, len(reply), 3):
        for claim in scanner.feed(reply[i : i + 3]):
            seen.append((i, claim["text"]))
    assert [text for _, text in seen] == ['A {brace} and "quote"', "B"]
    assert seen[0][0] < seen[1][0]  # the first claim came before the reply was complete
    assert scanner.text == reply


def test_scanner_ignores_text_before_the_claims_and_after_the_array() -> None:
    scanner = ClaimScanner()
    assert scanner.feed('<think>{"claims": [no</think>') == []
    assert scanner.feed('{"claims": [{"text": "x", "citations": []}], "extra": {"a": 1}}') == [
        {"text": "x", "citations": []}
    ]


async def test_streamed_claims_are_verified_before_they_are_handed_over() -> None:
    passage = hit("Error code E4021 means the backup disk is full. Free some space.")
    reply = json.dumps(
        {
            "insufficient_evidence": False,
            "claims": [
                {"text": "Made up.", "citations": [{"id": "E1", "quote": "not in the passage"}]},
                {
                    "text": "E4021 means the disk is full.",
                    "citations": [{"id": "E1", "quote": "the backup disk is full"}],
                },
            ],
        }
    )
    llm = FakeLLM(reply)
    handed: list[tuple[VerifiedClaim, list[Source]]] = []

    async def on_claim(claim: VerifiedClaim, sources: list[Source]) -> None:
        handed.append((claim, sources))

    outcome = await compose_answer(
        llm, SETTINGS, question="What is E4021?", evidence=evidence(passage), on_claim=on_claim
    )
    assert llm.streamed == 1
    assert [c.text for c, _ in handed] == ["E4021 means the disk is full."]
    assert handed[0][1][0].number == 1 and handed[0][1][0].hit is passage
    assert outcome.status is AnswerStatus.ANSWERED
    assert [c.text for c in outcome.claims] == ["E4021 means the disk is full."]


async def test_without_a_callback_the_reply_is_not_streamed() -> None:
    llm = FakeLLM(cite_first_passage)
    await compose_answer(llm, SETTINGS, question="E4021?", evidence=evidence(hit(HOTELS)))
    assert llm.streamed == 0 and len(llm.calls) == 1


def sse(*events: object) -> bytes:
    lines = [f"data: {json.dumps(e)}\n\n" for e in events]
    return ("".join(lines) + "data: [DONE]\n\n").encode()


def delta(text: str, finish: str | None = None) -> dict:
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}


def make_llm(handler) -> OpenAICompatibleLLM:  # noqa: ANN001
    return OpenAICompatibleLLM(
        base_url="http://llm.test/v1", model="qwen3:4b", transport=httpx.MockTransport(handler)
    )


async def test_client_streams_pieces_from_server_sent_events() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = sse(delta('{"claims"'), delta(": []}"), delta("", "stop"))
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    pieces = [p async for p in make_llm(handler).stream_json([{"role": "user", "content": "q"}])]
    assert "".join(pieces) == '{"claims": []}'
    assert json.loads(seen[0].content)["stream"] is True


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(500, text="boom"), "http_error"),
        (httpx.Response(200, content=b"data: not json\n\n"), "bad_response"),
        (httpx.Response(200, content=sse(delta('{"claims": [', "length"))), "truncated"),
        (httpx.Response(200, content=sse(delta(""))), "empty_reply"),
    ],
)
async def test_streaming_errors_become_llm_errors(response: httpx.Response, reason: str) -> None:
    with pytest.raises(LLMError) as caught:
        async for _ in make_llm(lambda _: response).stream_json([]):
            pass
    assert caught.value.reason == reason


async def test_streaming_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(LLMError) as caught:
        async for _ in make_llm(handler).stream_json([]):
            pass
    assert caught.value.reason == "unreachable"
