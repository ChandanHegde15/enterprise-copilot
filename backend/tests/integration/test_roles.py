"""Roles inside a workspace: owner, admin, member, viewer; handing a workspace over; job titles.

The server decides every permission: these tests call each route as each role.
PostgreSQL + Qdrant with the fake embedder and an in-memory fake GitHub repository.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import upload
from tests.integration.test_sources import COMMIT_1_FILES, add_source, sources_url

pytestmark = pytest.mark.integration

PAGE = b"# Leave\n\nEveryone gets 25 days of paid leave a year.\n"


@pytest.fixture
def api(migrated_database: str, qdrant_url: str, tmp_path: Path) -> Iterator[TestClient]:
    github = FakeGitHub()
    github.commit(COMMIT_1_FILES)
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        sync_cooldown_minutes=0,
    )
    app = create_app(settings, embedder=FakeEmbedder(), github=github)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def ws_url(ws: str, suffix: str = "") -> str:
    return f"/api/v1/workspaces/{ws}{suffix}"


def user_id(api: TestClient, headers: dict[str, str]) -> str:
    return api.get("/api/v1/auth/me", headers=headers).json()["id"]


def join_as(api: TestClient, owner: dict[str, str], ws: str, role: str) -> dict[str, str]:
    email = unique_email(role)
    headers = login(api, email)
    response = api.post(ws_url(ws, "/members"), json={"email": email, "role": role}, headers=owner)
    assert response.status_code == 201, response.text
    assert response.json()["role"] == role
    return headers


def my_role(api: TestClient, headers: dict[str, str], ws: str) -> str:
    return api.get(ws_url(ws), headers=headers).json()["role"]


def set_role(api: TestClient, headers: dict[str, str], ws: str, target: str, role: str):
    return api.patch(ws_url(ws, f"/members/{target}"), json={"role": role}, headers=headers)


def team(api: TestClient) -> tuple[str, dict[str, dict[str, str]]]:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Roles")
    people = {"owner": owner}
    for role in ("admin", "member", "viewer"):
        people[role] = join_as(api, owner, ws, role)
    return ws, people


# --------------------------------------------------------------------------- viewers


def test_a_viewer_reads_and_asks_but_cannot_change_content(api: TestClient) -> None:
    ws, people = team(api)
    viewer, owner = people["viewer"], people["owner"]
    document = upload(api, owner, ws, "leave.md", PAGE).json()
    source = add_source(api, owner, ws)

    # Reading and asking work.
    assert api.get(ws_url(ws, "/documents"), headers=viewer).status_code == 200
    passages = api.get(ws_url(ws, f"/documents/{document['id']}/chunks"), headers=viewer)
    assert passages.status_code == 200
    search = api.post(ws_url(ws, "/search"), json={"query": "paid leave"}, headers=viewer)
    assert search.status_code == 200
    conversation = api.post(ws_url(ws, "/conversations"), json={}, headers=viewer)
    assert conversation.status_code == 201
    asked = api.post(
        ws_url(ws, f"/conversations/{conversation.json()['id']}/messages"),
        json={"question": "How many days of paid leave?"},
        headers=viewer,
    )
    assert asked.status_code == 201, asked.text
    assert api.get(ws_url(ws, "/members"), headers=viewer).status_code == 200

    # Changing content does not.
    refused = [
        upload(api, viewer, ws, "mine.md", b"# Mine\n\nA viewer's page.\n"),
        api.post(ws_url(ws, f"/documents/{document['id']}/reindex"), headers=viewer),
        api.delete(ws_url(ws, f"/documents/{document['id']}"), headers=viewer),
        api.post(sources_url(ws), json={"repository": "acme/other"}, headers=viewer),
        api.post(sources_url(ws, f"/{source['id']}/sync"), headers=viewer),
        api.patch(sources_url(ws, f"/{source['id']}"), json={"auto_sync": True}, headers=viewer),
        api.delete(sources_url(ws, f"/{source['id']}"), headers=viewer),
        api.post(ws_url(ws, "/members"), json={"email": unique_email("x")}, headers=viewer),
        api.post(ws_url(ws, "/invites"), json={}, headers=viewer),
        api.get(ws_url(ws, "/invites"), headers=viewer),
        api.patch(ws_url(ws), json={"name": "Mine"}, headers=viewer),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused), [r.text for r in refused]
    names = [d["filename"] for d in api.get(ws_url(ws, "/documents"), headers=owner).json()]
    assert "mine.md" not in names and "leave.md" in names


def test_a_viewer_link_lets_people_join_as_viewers(api: TestClient) -> None:
    ws, people = team(api)
    created = api.post(ws_url(ws, "/invites"), json={"role": "viewer"}, headers=people["admin"])
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "viewer"
    newcomer = login(api, unique_email("new"))
    preview = api.post("/api/v1/invites/preview", json={"token": created.json()["token"]})
    assert preview.status_code == 401  # signed out
    preview = api.post(
        "/api/v1/invites/preview", json={"token": created.json()["token"]}, headers=newcomer
    )
    assert preview.json()["role"] == "viewer"
    joined = api.post(
        "/api/v1/invites/accept", json={"token": created.json()["token"]}, headers=newcomer
    )
    assert joined.json()["joined"] is True
    assert my_role(api, newcomer, ws) == "viewer"
    assert upload(api, newcomer, ws, "x.md", PAGE).status_code == 403
    # Links never make admins.
    admin_link = api.post(ws_url(ws, "/invites"), json={"role": "admin"}, headers=people["owner"])
    assert admin_link.status_code == 422


# ---------------------------------------------------------------------------- admins


def test_an_admin_manages_people_links_and_content_but_not_the_workspace(api: TestClient) -> None:
    ws, people = team(api)
    owner, admin = people["owner"], people["admin"]
    member_id, viewer_id = user_id(api, people["member"]), user_id(api, people["viewer"])

    # People: add members and viewers, switch between them, remove them.
    newcomer = join_as(api, admin, ws, "member")
    assert set_role(api, admin, ws, member_id, "viewer").json()["role"] == "viewer"
    assert set_role(api, admin, ws, member_id, "member").json()["role"] == "member"
    assert api.delete(ws_url(ws, f"/members/{viewer_id}"), headers=admin).status_code == 204
    assert api.get(ws_url(ws), headers=people["viewer"]).status_code == 404

    # Only the owner makes or changes admins.
    other_admin = join_as(api, owner, ws, "admin")
    other_admin_id = user_id(api, other_admin)
    email = unique_email("x")
    login(api, email)
    as_admin = api.post(
        ws_url(ws, "/members"), json={"email": email, "role": "admin"}, headers=admin
    )
    assert as_admin.status_code == 403
    assert set_role(api, admin, ws, member_id, "admin").status_code == 403
    assert set_role(api, admin, ws, other_admin_id, "member").status_code == 403
    assert api.delete(ws_url(ws, f"/members/{other_admin_id}"), headers=admin).status_code == 403
    assert set_role(api, owner, ws, other_admin_id, "member").json()["role"] == "member"

    # Content: an admin can delete what others added.
    document = upload(api, people["member"], ws, "leave.md", PAGE).json()
    assert api.delete(ws_url(ws, f"/documents/{document['id']}"), headers=admin).status_code == 204
    source = add_source(api, newcomer, ws)
    patched = api.patch(
        sources_url(ws, f"/{source['id']}"), json={"auto_sync": True}, headers=admin
    )
    assert patched.status_code == 200

    # Links and details, but not the owner's decisions.
    assert api.post(ws_url(ws, "/invites"), json={}, headers=admin).status_code == 201
    assert api.get(ws_url(ws, "/invites"), headers=admin).status_code == 200
    renamed = api.patch(ws_url(ws), json={"name": "Renamed", "organization": "Acme"}, headers=admin)
    assert renamed.status_code == 200 and renamed.json()["name"] == "Renamed"
    cloud = api.patch(ws_url(ws), json={"allow_cloud_models": True}, headers=admin)
    assert cloud.status_code == 403
    owner_id = user_id(api, owner)
    assert api.delete(ws_url(ws, f"/members/{owner_id}"), headers=admin).status_code == 409
    assert set_role(api, admin, ws, owner_id, "member").status_code == 409
    transfer = api.post(ws_url(ws, "/transfer"), json={"user_id": member_id}, headers=admin)
    assert transfer.status_code == 403
    assert api.delete(ws_url(ws), headers=admin).status_code == 403
    assert my_role(api, owner, ws) == "owner"


def test_members_cannot_manage_people_and_nobody_changes_their_own_role(api: TestClient) -> None:
    ws, people = team(api)
    member, admin = people["member"], people["admin"]
    viewer_id = user_id(api, people["viewer"])
    assert set_role(api, member, ws, viewer_id, "member").status_code == 403
    assert api.delete(ws_url(ws, f"/members/{viewer_id}"), headers=member).status_code == 403
    assert api.post(ws_url(ws, "/invites"), json={}, headers=member).status_code == 403
    # A member may still upload, and manage what they added.
    document = upload(api, member, ws, "leave.md", PAGE).json()
    assert api.delete(ws_url(ws, f"/documents/{document['id']}"), headers=member).status_code == 204

    assert set_role(api, admin, ws, user_id(api, admin), "member").status_code == 409
    owner_id = user_id(api, people["owner"])
    assert set_role(api, people["owner"], ws, owner_id, "admin").status_code == 409
    # "owner" is not a role you can give; ownership moves only by a transfer.
    assert set_role(api, people["owner"], ws, viewer_id, "owner").status_code == 422
    email = unique_email("x")
    login(api, email)
    as_owner = api.post(
        ws_url(ws, "/members"), json={"email": email, "role": "owner"}, headers=people["owner"]
    )
    assert as_owner.status_code == 422
    missing = set_role(api, people["owner"], ws, "00000000-0000-0000-0000-000000000000", "member")
    assert missing.status_code == 404
    # Anyone but the owner may leave, admins and viewers included.
    assert (
        api.delete(ws_url(ws, f"/members/{viewer_id}"), headers=people["viewer"]).status_code == 204
    )


# --------------------------------------------------------------------------- handing over


def test_the_owner_hands_the_workspace_over_and_stays_as_an_admin(api: TestClient) -> None:
    ws, people = team(api)
    owner, member = people["owner"], people["member"]
    member_id, owner_id = user_id(api, member), user_id(api, owner)

    outsider = login(api, unique_email("out"))
    to_outsider = api.post(
        ws_url(ws, "/transfer"), json={"user_id": user_id(api, outsider)}, headers=owner
    )
    assert to_outsider.status_code == 404
    assert (
        api.post(ws_url(ws, "/transfer"), json={"user_id": owner_id}, headers=owner).status_code
        == 409
    )

    response = api.post(ws_url(ws, "/transfer"), json={"user_id": member_id}, headers=owner)
    assert response.status_code == 200, response.text
    roles = {m["user_id"]: m["role"] for m in response.json()}
    assert roles[member_id] == "owner" and roles[owner_id] == "admin"
    assert list(roles.values()).count("owner") == 1
    assert my_role(api, member, ws) == "owner" and my_role(api, owner, ws) == "admin"

    # The previous owner can now leave; only the new owner can delete the workspace.
    assert api.delete(ws_url(ws), headers=owner).status_code == 403
    assert api.delete(ws_url(ws, f"/members/{owner_id}"), headers=owner).status_code == 204
    assert api.delete(ws_url(ws), headers=member).status_code == 204


# ------------------------------------------------------------------------------ job titles


def test_a_job_title_is_shown_to_members_and_grants_nothing(api: TestClient) -> None:
    ws, people = team(api)
    viewer = people["viewer"]
    me = api.patch("/api/v1/auth/me", json={"job_title": " Team captain "}, headers=viewer)
    assert me.status_code == 200 and me.json()["job_title"] == "Team captain"
    members = api.get(ws_url(ws, "/members"), headers=people["owner"]).json()
    shown = next(m for m in members if m["user_id"] == me.json()["id"])
    assert shown["job_title"] == "Team captain" and shown["role"] == "viewer"
    assert upload(api, viewer, ws, "x.md", PAGE).status_code == 403
    too_long = api.patch("/api/v1/auth/me", json={"job_title": "x" * 81}, headers=viewer)
    assert too_long.status_code == 422
    cleared = api.patch("/api/v1/auth/me", json={"job_title": ""}, headers=viewer)
    assert cleared.json()["job_title"] is None
