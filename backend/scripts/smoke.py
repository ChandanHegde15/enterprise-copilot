"""Production smoke test: upload → indexed → ask → every citation's quote is in its passage.

Run from ``backend/`` against the public URL (the frontend domain; ``/api`` is forwarded):

    SMOKE_SESSION=<ec_session cookie of a signed-in account> \\
    SMOKE_SESSION_2=<ec_session cookie of a second account> \\
    .venv/Scripts/python -m scripts.smoke https://<app>.vercel.app

Copy a cookie from the browser after signing in (DevTools → Application → Cookies →
``ec_session``). Never commit or share it. ``--expect fallback`` checks the answer when the
model is stopped. The script reuses the account's "Smoke test" workspace (creating it the first
time: an account may own only a few workspaces) and deletes the document and the conversation
it made.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx

from app.answers.citations import quote_in_passage

SESSION_COOKIE = "ec_session"
FACT_LINES = [
    "Office handbook: the Zephyr cafeteria.",
    "The Zephyr cafeteria opens at 7:30 every weekday morning.",
    "On Fridays the cafeteria serves free oolong tea to every visitor.",
    "Lunch is served from noon until 14:00 in the main hall.",
]
QUESTION = "When does the Zephyr cafeteria open on weekdays?"


class SmokeFailure(Exception):
    pass


@dataclass
class Report:
    steps: list[str] = field(default_factory=list)

    def ok(self, message: str) -> None:
        self.steps.append(message)
        print(f"  ok  {message}")  # noqa: T201


def smoke_pdf() -> bytes:
    from tests.pdf_factory import make_pdf  # the same generator the tests use

    return make_pdf([FACT_LINES])


def run(
    client: httpx.Client,
    *,
    origin: str,
    session: str,
    second_session: str | None = None,
    expect: str = "answered",
    production: bool = True,
    fact: str | None = "7:30",
    index_timeout_s: float = 180,
    sleep: Callable[[float], None] = time.sleep,
) -> Report:
    """All the checks, on ``client`` (its base URL is the site). Raises ``SmokeFailure``."""
    report = Report()
    me = {"Cookie": f"{SESSION_COOKIE}={session}", "Origin": origin}

    def call(method: str, path: str, headers: dict[str, str] = me, **kwargs) -> httpx.Response:
        return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)

    def expect_status(response: httpx.Response, status: int, what: str) -> dict:
        if response.status_code != status:
            raise SmokeFailure(f"{what}: HTTP {response.status_code} {response.text[:300]}")
        return response.json() if response.content else {}

    user = expect_status(call("GET", "/auth/me"), 200, "session")
    report.ok(f"signed in as {user['email']}")
    if production:
        if call("POST", "/auth/dev-login", json={"email": "x@example.com"}).status_code != 404:
            raise SmokeFailure("dev login must answer 404 in production")
        report.ok("dev login is off (404)")

    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    owned = expect_status(call("GET", "/workspaces"), 200, "list workspaces")
    ws = next(
        (w["id"] for w in owned if w["role"] == "owner" and w["name"].startswith("Smoke test")),
        None,
    )
    if ws is None:
        ws = expect_status(
            call("POST", "/workspaces", json={"name": "Smoke test"}), 201, "workspace"
        )["id"]
        report.ok(f"workspace created ({ws})")
    else:
        report.ok(f"workspace reused ({ws})")

    pdf = smoke_pdf()
    uploaded = call(
        "POST",
        f"/workspaces/{ws}/documents",
        files={"file": (f"smoke-{stamp.replace(':', '')}.pdf", pdf, "application/pdf")},
    )
    if uploaded.status_code == 409:  # left over by an earlier run that stopped half-way
        doc_id = uploaded.json()["document_id"]
        doc = expect_status(call("GET", f"/workspaces/{ws}/documents/{doc_id}"), 200, "document")
    else:
        doc = expect_status(uploaded, 201, "upload")
    report.ok(f"uploaded a {len(pdf)}-byte PDF")
    deadline = time.monotonic() + index_timeout_s
    while doc["status"] == "ready":
        if time.monotonic() > deadline:
            raise SmokeFailure(f"document still not indexed after {index_timeout_s:.0f} s")
        sleep(2)
        doc = expect_status(call("GET", f"/workspaces/{ws}/documents/{doc['id']}"), 200, "poll")
    if doc["status"] != "indexed":
        raise SmokeFailure(f"indexing ended with status {doc['status']}: {doc.get('error')}")
    report.ok("document indexed")

    conversation = expect_status(
        call("POST", f"/workspaces/{ws}/conversations", json={}), 201, "conversation"
    )
    started = time.monotonic()
    answer = expect_status(
        call(
            "POST",
            f"/workspaces/{ws}/conversations/{conversation['id']}/messages",
            json={"question": QUESTION},
            timeout=90,
        ),
        201,
        "ask",
    )["answer"]
    elapsed = time.monotonic() - started
    if expect != "any" and answer["status"] != expect:
        raise SmokeFailure(
            f"answer status {answer['status']} (expected {expect}); "
            f"reason: {answer.get('fallback_reason')}"
        )
    if not answer["citations"]:
        raise SmokeFailure("the answer has no citations")
    report.ok(f"answer status {answer['status']} in {elapsed:.1f} s")

    for citation in answer["citations"]:
        passage = expect_status(
            call(
                "GET",
                f"/workspaces/{ws}/documents/{citation['document_id']}"
                f"/chunks/{citation['chunk_id']}?context=0",
            ),
            200,
            "passage",
        )
        if not quote_in_passage(citation["quote"], passage["chunk"]["text"]):
            raise SmokeFailure(f"citation [{citation['number']}] quote is not in its passage")
    report.ok(f"{len(answer['citations'])} citation(s) found in their passages")
    if fact is not None:
        if fact not in answer["content"] + " ".join(c["quote"] for c in answer["citations"]):
            raise SmokeFailure(f"neither the answer nor its quotes mention {fact}")
        report.ok(f"the answer contains the fact ({fact})")

    if second_session:
        other = {"Cookie": f"{SESSION_COOKIE}={second_session}", "Origin": origin}
        for path in (
            f"/workspaces/{ws}",
            f"/workspaces/{ws}/documents",
            f"/workspaces/{ws}/documents/{doc['id']}/chunks",
        ):
            status = call("GET", path, headers=other).status_code
            if status != 404:
                raise SmokeFailure(f"second account got HTTP {status} on {path} (expected 404)")
        report.ok("a second account gets 404 on this workspace")

    expect_status(
        call("DELETE", f"/workspaces/{ws}/conversations/{conversation['id']}"), 204, "cleanup"
    )
    expect_status(call("DELETE", f"/workspaces/{ws}/documents/{doc['id']}"), 204, "cleanup")
    report.ok("cleaned up the document and the conversation")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Production smoke test")
    parser.add_argument("base_url", help="the public site, e.g. https://<app>.vercel.app")
    parser.add_argument("--expect", choices=["answered", "fallback", "any"], default="answered")
    args = parser.parse_args(argv)
    session = os.environ.get("SMOKE_SESSION")
    if not session:
        parser.error("set SMOKE_SESSION to the ec_session cookie of a signed-in account")
    base = args.base_url.rstrip("/")
    print(f"Smoke test against {base}")  # noqa: T201
    with httpx.Client(base_url=base, timeout=30, follow_redirects=False) as client:
        try:
            run(
                client,
                origin=base,
                session=session,
                second_session=os.environ.get("SMOKE_SESSION_2"),
                expect=args.expect,
            )
        except (SmokeFailure, httpx.HTTPError) as exc:
            print(f"FAILED: {exc}")  # noqa: T201
            return 1
    print("PASSED")  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
