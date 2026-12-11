"""Seed the demo workspace "Demo: Brightwave handbook" (a fictional company).

Uploads two Markdown files from ``backend/demo/``, a generated PDF (IT security policy, with
bookmarks) and a generated Word file (onboarding checklist, with a table), waits until they are
indexed, and prints questions to try. Safe to run again: existing documents are skipped.
``--github`` also adds the httpx documentation (the evaluation's repository and commit).

Locally (API on :8000, dev login):

    .venv/Scripts/python -m scripts.seed_demo --dev-login demo@example.com

Against the public site, with the ``ec_session`` cookie of a signed-in account (never commit
or share it):

    SEED_SESSION=<cookie> .venv/Scripts/python -m scripts.seed_demo https://<app>.vercel.app
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

WORKSPACE = "Demo: Brightwave handbook"
SESSION_COOKIE = "ec_session"
DEMO_DIR = Path(__file__).resolve().parents[1] / "demo"
GITHUB_SOURCE = {
    "repository": "encode/httpx",
    "ref": "e347fb5e93b91f7cf63a575f595f33db8d90fe20",
    "include_globs": ["docs/**/*.md"],
}

SECURITY_PAGES = [
    [
        "Brightwave Analytics IT security policy (fictional company, demo document).",
        "Passwords and sign-in.",
        "Passwords must be at least 14 characters long and are never reused across services.",
        "Multi-factor authentication is mandatory for email, the HR portal and all cloud consoles.",
        "Use the company password manager; sharing passwords by chat or email is forbidden.",
        "Accounts are locked for 30 minutes after 8 failed sign-in attempts.",
    ],
    [
        "Reporting security incidents.",
        "Report a lost or stolen laptop to the IT service desk within one hour, day or night.",
        "Suspicious emails are forwarded to phishing@brightwave.example and then deleted.",
        "Error code SEC-401 means your account was locked after too many failed sign-ins.",
        "Error code SEC-502 means your device is missing a security update; restart to install it.",
        "The IT service desk is reachable on extension 4040 from 07:00 to 20:00.",
    ],
    [
        "Data classification.",
        "Public data may be shared with anyone. Internal data stays within Brightwave.",
        "Confidential data, such as salaries and customer contracts, is shared only with named",
        "colleagues and is never stored on USB drives.",
        "Customer data must stay in the EU region of our cloud provider.",
        "Data is deleted 30 days after a customer contract ends, unless the law requires longer.",
    ],
]
SECURITY_OUTLINE = [("Passwords and sign-in", 0), ("Reporting incidents", 1), ("Data", 2)]

ONBOARDING_BLOCKS: list[tuple[str, object]] = [
    ("title", "Onboarding checklist"),
    ("p", "Brightwave Analytics is a fictional company used to demonstrate Enterprise Copilot."),
    ("h1", "Before the first day"),
    ("p", "The People team sends the contract and the equipment form two weeks before day one."),
    ("h1", "First week"),
    (
        "p",
        "Every new employee is paired with an onboarding buddy from another team for the "
        "first three months. The buddy meets you on your first morning.",
    ),
    (
        "table",
        [
            ["Week", "Task", "Owner"],
            ["Week 1", "Collect your laptop and set up multi-factor authentication", "IT"],
            ["Week 1", "Complete the security awareness course", "New employee"],
            ["Week 2", "Meet the leadership team at the monthly all-hands", "Manager"],
            ["Week 4", "First check-in with your manager about goals", "Manager"],
        ],
    ),
    ("h1", "Probation"),
    ("p", "The probation period is six months, with a review meeting after three months."),
]

QUESTIONS = [
    "How many days of paid leave do I get, and can I carry unused days over?",
    "How long can I work remotely from another country?",
    "What is the hotel limit in Paris?",
    "What does error code SEC-401 mean?",
    "Who is my onboarding buddy and for how long?",
    "Do we get a bonus for referring a new employee?  (not covered: expect 'not enough evidence')",
]


def demo_files() -> list[tuple[str, bytes, str]]:
    """(filename, bytes, content type) of every demo document."""
    from tests.office_factory import make_docx  # the generators the tests use
    from tests.pdf_factory import make_pdf

    return [
        (
            "employee-handbook.md",
            (DEMO_DIR / "employee-handbook.md").read_bytes(),
            "text/markdown",
        ),
        (
            "travel-and-expenses.md",
            (DEMO_DIR / "travel-and-expenses.md").read_bytes(),
            "text/markdown",
        ),
        ("it-security-policy.pdf", make_pdf(SECURITY_PAGES, SECURITY_OUTLINE), "application/pdf"),
        (
            "onboarding-checklist.docx",
            make_docx(ONBOARDING_BLOCKS),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ]


class SeedError(Exception):
    pass


def seed(
    client: httpx.Client,
    headers: dict[str, str],
    *,
    github: bool = False,
    index_timeout_s: float = 300,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
) -> str:
    """Create or complete the demo workspace; return its ID."""

    def call(method: str, path: str, **kwargs: object) -> httpx.Response:
        return client.request(method, f"/api/v1{path}", headers=headers, **kwargs)  # type: ignore[arg-type]

    def ok(response: httpx.Response, what: str, *statuses: int) -> dict | list:
        if response.status_code not in (statuses or (200,)):
            raise SeedError(f"{what}: HTTP {response.status_code} {response.text[:300]}")
        return response.json() if response.content else {}

    workspaces = ok(call("GET", "/workspaces"), "list workspaces")
    ws = next((w["id"] for w in workspaces if w["name"] == WORKSPACE), None)  # type: ignore[union-attr]
    if ws is None:
        ws = ok(call("POST", "/workspaces", json={"name": WORKSPACE}), "workspace", 201)["id"]  # type: ignore[call-overload]
        log(f"created workspace {WORKSPACE!r}")
    else:
        log(f"workspace {WORKSPACE!r} exists")

    existing = {d["filename"] for d in ok(call("GET", f"/workspaces/{ws}/documents"), "documents")}  # type: ignore[union-attr]
    for filename, data, content_type in demo_files():
        if filename in existing:
            log(f"  skip   {filename} (already there)")
            continue
        response = call(
            "POST", f"/workspaces/{ws}/documents", files={"file": (filename, data, content_type)}
        )
        if response.status_code == 409:  # same content under another name
            log(f"  skip   {filename} (duplicate content)")
            continue
        ok(response, f"upload {filename}", 201)
        log(f"  upload {filename} ({len(data):,} bytes)")

    if github:
        sources = ok(call("GET", f"/workspaces/{ws}/sources"), "sources")
        if not any(s["repository"] == GITHUB_SOURCE["repository"] for s in sources):  # type: ignore[union-attr]
            ok(call("POST", f"/workspaces/{ws}/sources", json=GITHUB_SOURCE), "source", 201)
            log(f"  added GitHub source {GITHUB_SOURCE['repository']}")

    deadline = time.monotonic() + index_timeout_s
    while True:
        documents = ok(call("GET", f"/workspaces/{ws}/documents"), "documents")
        waiting = [d for d in documents if d["status"] not in ("indexed", "failed")]  # type: ignore[union-attr]
        if not waiting:
            break
        if time.monotonic() > deadline:
            raise SeedError(f"{len(waiting)} document(s) still not indexed")
        sleep(2)
    failed = [d["filename"] for d in documents if d["status"] == "failed"]  # type: ignore[union-attr]
    if failed:
        raise SeedError(f"indexing failed for {', '.join(failed)}")
    log(f"{len(documents)} documents indexed")
    return ws


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8000")
    parser.add_argument("--dev-login", metavar="EMAIL", help="sign in with the dev login (local)")
    parser.add_argument("--github", action="store_true", help="also add the httpx docs")
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")

    with httpx.Client(base_url=base, timeout=60, follow_redirects=False) as client:
        headers = {"Origin": base}
        if args.dev_login:
            response = client.post(
                "/api/v1/auth/dev-login", json={"email": args.dev_login, "name": "Demo"}
            )
            if response.status_code != 200:
                parser.error(f"dev login failed (HTTP {response.status_code}); local API only")
            headers["Cookie"] = f"{SESSION_COOKIE}={response.cookies[SESSION_COOKIE]}"
        elif session := os.environ.get("SEED_SESSION"):
            headers["Cookie"] = f"{SESSION_COOKIE}={session}"
        else:
            parser.error("use --dev-login EMAIL (local) or set SEED_SESSION")
        try:
            seed(client, headers, github=args.github)
        except (SeedError, httpx.HTTPError) as exc:
            print(f"FAILED: {exc}")
            return 1
    print("\nTry these questions:")
    for question in QUESTIONS:
        print(f"  - {question}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
