"""Cross-workspace isolation over the whole API (R3, never cut).

Area tests (documents, search, answers, sources) each check their own routes. This file goes
through every workspace route the app actually registers, so a new route cannot ship without
an isolation check: ``test_every_workspace_route_is_covered`` fails until it is added below.

User A owns a workspace with a document, a chunk, a GitHub source, a conversation and an
answer. User B (signed in, with a workspace of their own) then tries every route:

1. with A's workspace ID and A's object IDs;
2. with B's *own* workspace ID and A's object IDs.

Every attempt must be a 404 that is word for word the 404 for an ID that does not exist (so
the API is not an oracle for "this ID exists somewhere"), leak none of A's content, and
change nothing of A's.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub, FakeLLM
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email

pytestmark = pytest.mark.integration

SECRET_TEXT = b"# Falcon\n\nProject Falcon launches on 14 May with the codename tangerine-42.\n"
REPO_FILES = {"docs/falcon.md": b"# Repo\n\nThe falcon repository keeps the quokka runbook.\n"}
# Strings of A's that must never appear in a response to B.
A_SECRETS = ("Falcon", "falcon", "tangerine", "quokka", "a-plan.md")

WS = "/api/v1/workspaces/{workspace_id}"

# Every workspace route: (method, path template) → request keyword arguments. Path parameters
# are filled with A's IDs. Bodies are valid, so a 404 can only come from the access check.
ROUTES: dict[tuple[str, str], dict[str, Any]] = {
    ("GET", WS): {},
    ("PATCH", WS): {"json": {"name": "Taken over", "allow_cloud_models": True}},
    ("DELETE", WS): {},
    ("GET", f"{WS}/members"): {},
    ("POST", f"{WS}/members"): {"json": {"email": "__B_EMAIL__"}},
    ("DELETE", f"{WS}/members/{{user_id}}"): {},
    ("PATCH", f"{WS}/members/{{user_id}}"): {"json": {"role": "viewer"}},
    ("POST", f"{WS}/transfer"): {"json": {"user_id": "__A_USER_ID__"}},
    ("GET", f"{WS}/invites"): {},
    ("POST", f"{WS}/invites"): {"json": {}},
    ("DELETE", f"{WS}/invites/{{invite_id}}"): {},
    ("GET", f"{WS}/documents"): {},
    ("POST", f"{WS}/documents"): {"files": {"file": ("probe.md", SECRET_TEXT, "text/markdown")}},
    ("GET", f"{WS}/documents/{{document_id}}"): {},
    ("DELETE", f"{WS}/documents/{{document_id}}"): {},
    ("GET", f"{WS}/documents/{{document_id}}/chunks"): {},
    ("GET", f"{WS}/documents/{{document_id}}/chunks/{{chunk_id}}"): {},
    ("POST", f"{WS}/documents/{{document_id}}/reindex"): {},
    ("POST", f"{WS}/search"): {"json": {"query": "falcon codename"}},
    ("GET", f"{WS}/sources"): {},
    ("POST", f"{WS}/sources"): {
        "json": {"repository": "acme/handbook", "include_globs": ["docs/**/*.md"]}
    },
    ("GET", f"{WS}/sources/{{source_id}}"): {},
    ("PATCH", f"{WS}/sources/{{source_id}}"): {"json": {"ref": "main"}},
    ("POST", f"{WS}/sources/{{source_id}}/sync"): {},
    ("DELETE", f"{WS}/sources/{{source_id}}"): {},
    ("GET", f"{WS}/conversations"): {},
    ("POST", f"{WS}/conversations"): {"json": {}},
    ("GET", f"{WS}/conversations/{{conversation_id}}"): {},
    ("DELETE", f"{WS}/conversations/{{conversation_id}}"): {},
    ("POST", f"{WS}/conversations/{{conversation_id}}/messages"): {
        "json": {"question": "When does Project Falcon launch?"}
    },
    ("POST", f"{WS}/conversations/{{conversation_id}}/messages/stream"): {
        "json": {"question": "When does Project Falcon launch?"}
    },
    ("POST", f"{WS}/conversations/{{conversation_id}}/messages/prepare"): {
        "json": {"question": "When does Project Falcon launch?", "model_kind": "local"}
    },
    # The ticket is checked after the conversation: an outsider never gets that far.
    ("POST", f"{WS}/conversations/{{conversation_id}}/messages/complete"): {
        "json": {"ticket": "x.y", "reply": "{}", "model": "probe", "error": None}
    },
    ("POST", f"{WS}/messages/{{message_id}}/feedback"): {"json": {"rating": -1}},
}


@pytest.fixture
def api(migrated_database: str, qdrant_url: str, tmp_path: Path) -> Iterator[TestClient]:
    github = FakeGitHub()
    github.commit(REPO_FILES)
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        min_evidence_score=0.2,
    )
    app = create_app(settings, embedder=FakeEmbedder(), llm=FakeLLM(), github=github)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def _workspace_routes(api: TestClient) -> set[tuple[str, str]]:
    """Every (method, path) under a workspace, from the app's own OpenAPI schema."""
    schema = api.app.openapi()  # type: ignore[attr-defined]
    return {
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        if "{workspace_id}" in path
        for method in operations
    }


def test_every_workspace_route_is_covered(api: TestClient) -> None:
    """A new workspace route must be added to ROUTES (and so get the isolation check)."""
    assert _workspace_routes(api) == set(ROUTES)


def _a_state(api: TestClient) -> dict[str, Any]:
    """A user A with one of everything, and a snapshot of what A can see."""
    a = login(api, unique_email("a"))
    ws = create_workspace(api, a, "A's private workspace")
    doc = api.post(
        f"/api/v1/workspaces/{ws}/documents",
        files={"file": ("a-plan.md", SECRET_TEXT, "text/markdown")},
        headers=a,
    )
    assert doc.status_code == 201, doc.text
    doc_id = doc.json()["id"]
    chunk_id = api.get(f"/api/v1/workspaces/{ws}/documents/{doc_id}/chunks", headers=a).json()[0][
        "id"
    ]
    source = api.post(
        f"/api/v1/workspaces/{ws}/sources",
        json=ROUTES[("POST", f"{WS}/sources")]["json"],
        headers=a,
    )
    assert source.status_code == 201, source.text
    conv = api.post(f"/api/v1/workspaces/{ws}/conversations", json={}, headers=a).json()["id"]
    asked = api.post(
        f"/api/v1/workspaces/{ws}/conversations/{conv}/messages",
        json={"question": "When does Project Falcon launch?"},
        headers=a,
    )
    assert asked.status_code == 201, asked.text
    invite = api.post(f"/api/v1/workspaces/{ws}/invites", json={}, headers=a)
    assert invite.status_code == 201, invite.text
    return {
        "headers": a,
        "ids": {
            "workspace_id": ws,
            "document_id": doc_id,
            "chunk_id": chunk_id,
            "source_id": source.json()["id"],
            "conversation_id": conv,
            "message_id": asked.json()["answer"]["id"],
            "user_id": api.get("/api/v1/auth/me", headers=a).json()["id"],
            "invite_id": invite.json()["id"],
        },
    }


def _snapshot(api: TestClient, headers: dict[str, str], ids: dict[str, str]) -> dict[str, Any]:
    base = f"/api/v1/workspaces/{ids['workspace_id']}"

    def get(path: str) -> Any:
        response = api.get(base + path, headers=headers)
        assert response.status_code == 200, (path, response.text)
        return response.json()

    return {
        "workspace": get(""),
        "members": get("/members"),
        "invites": get("/invites"),
        "documents": get("/documents"),
        "sources": get("/sources"),
        "conversation": get(f"/conversations/{ids['conversation_id']}"),
    }


def _call(
    api: TestClient,
    headers: dict[str, str],
    route: tuple[str, str],
    ids: dict[str, str],
    b_email: str,
) -> Any:
    method, template = route
    kwargs = dict(ROUTES[route])
    if kwargs.get("json", {}).get("email") == "__B_EMAIL__":
        kwargs["json"] = {"email": b_email}
    if kwargs.get("json", {}).get("user_id") == "__A_USER_ID__":
        kwargs["json"] = {"user_id": ids["user_id"]}
    return api.request(method, template.format(**ids), headers=headers, **kwargs)


def _assert_same_404(response: Any, reference: Any, label: object) -> None:
    assert response.status_code == 404, (label, response.status_code, response.text)
    assert reference.status_code == 404, (label, "reference", reference.text)
    body, expected = response.json(), reference.json()
    for key in ("type", "title", "status", "detail"):
        assert body.get(key) == expected.get(key), (label, key, body, expected)
    for secret in A_SECRETS:
        assert secret not in response.text, (label, secret)


def test_outsider_cannot_reach_anything_of_another_workspace(api: TestClient) -> None:
    a = _a_state(api)
    a_ids = a["ids"]
    before = _snapshot(api, a["headers"], a_ids)

    b_email = unique_email("b")
    b = login(api, b_email)
    b_ws = create_workspace(api, b, "B's workspace")
    random_ids = {name: str(uuid.uuid4()) for name in a_ids}

    for route in ROUTES:
        # 1. A's workspace and A's objects, compared with a workspace that does not exist.
        attempt = _call(api, b, route, a_ids, b_email)
        reference = _call(api, b, route, random_ids, b_email)
        _assert_same_404(attempt, reference, ("A's workspace", route))

        # 2. B's own workspace with A's objects, compared with objects that do not exist.
        if route[1].count("{") > 1:
            attempt = _call(api, b, route, {**a_ids, "workspace_id": b_ws}, b_email)
            reference = _call(api, b, route, {**random_ids, "workspace_id": b_ws}, b_email)
            _assert_same_404(attempt, reference, ("B's workspace", route))

    # B never became a member, and A's data is exactly as it was.
    assert _snapshot(api, a["headers"], a_ids) == before
    assert [w["id"] for w in api.get("/api/v1/workspaces", headers=b).json()] == [b_ws]
    # B's own workspace gained nothing of A's either.
    for path in ("/documents", "/sources", "/conversations"):
        assert api.get(f"/api/v1/workspaces/{b_ws}{path}", headers=b).json() == []


def test_signed_out_requests_get_401_on_every_workspace_route(api: TestClient) -> None:
    a_ids = _a_state(api)["ids"]
    for route in ROUTES:
        response = _call(api, {}, route, a_ids, "nobody@example.com")
        assert response.status_code == 401, (route, response.status_code)
        for secret in A_SECRETS:
            assert secret not in response.text, (route, secret)
