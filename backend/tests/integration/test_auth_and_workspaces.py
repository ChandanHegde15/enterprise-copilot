"""Login, sessions, workspaces and cross-workspace isolation against a real PostgreSQL."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.google import GoogleIdentity, GoogleOAuth, LoginState
from app.auth.sessions import hash_token
from app.main import create_app
from app.models import AuthSession, User
from tests.conftest import make_settings

pytestmark = pytest.mark.integration

SESSION_COOKIE = "ec_session"


class FakeGoogle(GoogleOAuth):
    """Google stand-in: accepts code "good-code" and returns a fixed identity."""

    def __init__(self, identity: GoogleIdentity) -> None:
        super().__init__(make_settings(google_client_id="cid", google_client_secret="secret"))
        self.identity = identity
        self.seen_verifier: str | None = None

    async def exchange_code(self, code: str, login: LoginState) -> GoogleIdentity:
        self.seen_verifier = login.code_verifier
        if code != "good-code":
            raise AssertionError("unexpected code")
        return self.identity


@pytest.fixture
def api(migrated_database: str) -> Iterator[TestClient]:
    app = create_app(make_settings(database_url=migrated_database))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def unique_email(label: str) -> str:
    return f"{label}-{uuid.uuid4().hex[:10]}@example.com"


def login(api: TestClient, email: str | None = None, name: str = "Test") -> dict[str, str]:
    """Dev-login as a user; return headers that act as that user's browser cookie."""
    response = api.post("/api/v1/auth/dev-login", json={"email": email or unique_email("u")})
    assert response.status_code == 200, response.text
    token = response.cookies[SESSION_COOKIE]
    api.cookies.clear()  # each user's identity travels only in its own headers
    return {"Cookie": f"{SESSION_COOKIE}={token}"}


def create_workspace(api: TestClient, headers: dict[str, str], name: str = "Team A") -> str:
    response = api.post("/api/v1/workspaces", json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


# ------------------------------------------------------------------------------ sessions


def test_dev_login_then_me_returns_the_user(api: TestClient) -> None:
    email = unique_email("Alice").upper()
    response = api.post("/api/v1/auth/dev-login", json={"email": email, "name": "Alice"})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie

    me = api.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == email.lower()
    assert me.json()["name"] == "Alice"


async def test_only_the_token_hash_is_stored(api: TestClient, db_engine: AsyncEngine) -> None:
    email = unique_email("hash")
    response = api.post("/api/v1/auth/dev-login", json={"email": email})
    token = response.cookies[SESSION_COOKIE]
    async with db_engine.connect() as conn:
        stored = (
            await conn.execute(select(AuthSession.token_hash).join(User).where(User.email == email))
        ).scalar_one()
    assert stored == hash_token(token)
    assert token not in stored


def test_logout_ends_the_session(api: TestClient) -> None:
    headers = login(api)
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 200
    response = api.post("/api/v1/auth/logout", headers=headers)
    assert response.status_code == 204
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401


async def test_expired_session_is_refused(api: TestClient, db_engine: AsyncEngine) -> None:
    email = unique_email("expired")
    headers = login(api, email)
    async with db_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE auth_sessions SET expires_at = now() - interval '1 minute' "
                "WHERE user_id = (SELECT id FROM users WHERE email = :email)"
            ),
            {"email": email},
        )
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_forged_session_token_is_refused(api: TestClient) -> None:
    response = api.get("/api/v1/auth/me", headers={"Cookie": f"{SESSION_COOKIE}=forged"})
    assert response.status_code == 401


def test_cross_site_post_is_refused(api: TestClient) -> None:
    headers = login(api)
    evil = api.post(
        "/api/v1/workspaces",
        json={"name": "x"},
        headers={**headers, "Origin": "https://evil.example.com"},
    )
    assert evil.status_code == 403
    allowed = api.post(
        "/api/v1/workspaces",
        json={"name": "x"},
        headers={**headers, "Origin": "http://localhost:3000"},
    )
    assert allowed.status_code == 201


# -------------------------------------------------------------------------- Google flow


def _start_google_login(api: TestClient, fake: FakeGoogle) -> LoginState:
    api.app.state.google_oauth = fake  # type: ignore[attr-defined]
    response = api.get("/api/v1/auth/google/login", follow_redirects=False)
    assert response.status_code == 302
    login_state = LoginState.from_cookie(api.cookies.get("ec_oauth"))
    assert login_state is not None
    assert parse_qs(urlsplit(response.headers["location"]).query)["state"] == [login_state.state]
    return login_state


def test_google_login_creates_user_and_session(api: TestClient) -> None:
    email = unique_email("google")
    fake = FakeGoogle(
        GoogleIdentity(sub=f"g-{uuid.uuid4().hex}", email=email, name="G", picture=None)
    )
    login_state = _start_google_login(api, fake)

    response = api.get(
        f"/api/v1/auth/google/callback?code=good-code&state={login_state.state}",
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"] == "/api/v1/auth/me"
    assert fake.seen_verifier == login_state.code_verifier
    assert SESSION_COOKIE in response.cookies

    me = api.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == email

    # Logging in again finds the same user (by Google account ID), not a duplicate.
    login_state = _start_google_login(api, fake)
    api.get(f"/api/v1/auth/google/callback?code=good-code&state={login_state.state}")
    assert api.get("/api/v1/auth/me").json()["id"] == me.json()["id"]


def test_google_callback_with_wrong_state_is_refused(api: TestClient) -> None:
    fake = FakeGoogle(GoogleIdentity(sub="g-x", email=unique_email("x"), name=None, picture=None))
    _start_google_login(api, fake)
    response = api.get(
        "/api/v1/auth/google/callback?code=good-code&state=attacker-state",
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert fake.seen_verifier is None  # the code was never exchanged
    assert SESSION_COOKIE not in response.cookies


def test_google_login_links_a_dev_user_with_the_same_email(api: TestClient) -> None:
    email = unique_email("linked")
    dev_id = api.post("/api/v1/auth/dev-login", json={"email": email}).json()["id"]
    api.cookies.clear()
    fake = FakeGoogle(
        GoogleIdentity(sub=f"g-{uuid.uuid4().hex}", email=email, name="L", picture=None)
    )
    login_state = _start_google_login(api, fake)
    api.get(f"/api/v1/auth/google/callback?code=good-code&state={login_state.state}")
    assert api.get("/api/v1/auth/me").json()["id"] == dev_id


# ---------------------------------------------------------------------------- workspaces


def test_create_list_and_get_workspace(api: TestClient) -> None:
    owner = login(api)
    created = api.post("/api/v1/workspaces", json={"name": "  Platform team "}, headers=owner)
    assert created.status_code == 201
    workspace = created.json()
    assert workspace["name"] == "Platform team"
    assert workspace["role"] == "owner"

    listed = api.get("/api/v1/workspaces", headers=owner).json()
    assert [w["id"] for w in listed] == [workspace["id"]]
    fetched = api.get(f"/api/v1/workspaces/{workspace['id']}", headers=owner)
    assert fetched.json() == workspace


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_invalid_workspace_name_is_rejected(api: TestClient, name: str) -> None:
    response = api.post("/api/v1/workspaces", json={"name": name}, headers=login(api))
    assert response.status_code == 422


def test_owner_adds_a_member(api: TestClient) -> None:
    owner = login(api)
    member_email = unique_email("member")
    member = login(api, member_email)
    ws = create_workspace(api, owner)

    added = api.post(
        f"/api/v1/workspaces/{ws}/members", json={"email": member_email.upper()}, headers=owner
    )
    assert added.status_code == 201
    assert added.json()["email"] == member_email
    assert added.json()["role"] == "member"

    members = api.get(f"/api/v1/workspaces/{ws}/members", headers=owner).json()
    assert sorted(m["role"] for m in members) == ["member", "owner"]

    # The new member now sees the workspace, with the member role.
    seen = api.get("/api/v1/workspaces", headers=member).json()
    assert [(w["id"], w["role"]) for w in seen] == [(ws, "member")]
    assert api.get(f"/api/v1/workspaces/{ws}/members", headers=member).status_code == 200


def test_member_cannot_add_members(api: TestClient) -> None:
    owner, member_email, other_email = login(api), unique_email("m"), unique_email("o")
    member = login(api, member_email)
    login(api, other_email)
    ws = create_workspace(api, owner)
    api.post(f"/api/v1/workspaces/{ws}/members", json={"email": member_email}, headers=owner)

    response = api.post(
        f"/api/v1/workspaces/{ws}/members", json={"email": other_email}, headers=member
    )
    assert response.status_code == 403


def test_adding_twice_or_unknown_email(api: TestClient) -> None:
    owner, member_email = login(api), unique_email("m")
    login(api, member_email)
    ws = create_workspace(api, owner)
    url = f"/api/v1/workspaces/{ws}/members"
    assert api.post(url, json={"email": member_email}, headers=owner).status_code == 201
    assert api.post(url, json={"email": member_email}, headers=owner).status_code == 409
    unknown = api.post(url, json={"email": unique_email("nobody")}, headers=owner)
    assert unknown.status_code == 404
    assert api.post(url, json={"email": "not-an-email"}, headers=owner).status_code == 422


# ----------------------------------------------------------------- leak tests (R3, never cut)


def test_leak_other_users_workspace_is_404(api: TestClient) -> None:
    user_a, user_b = login(api), login(api)
    ws_a = create_workspace(api, user_a, "A's secrets")
    victim_email = unique_email("victim")
    login(api, victim_email)

    not_found = api.get(f"/api/v1/workspaces/{uuid.uuid4()}", headers=user_b)
    assert not_found.status_code == 404

    for method, path, body in [
        ("GET", f"/api/v1/workspaces/{ws_a}", None),
        ("GET", f"/api/v1/workspaces/{ws_a}/members", None),
        ("POST", f"/api/v1/workspaces/{ws_a}/members", {"email": victim_email}),
    ]:
        response = api.request(method, path, json=body, headers=user_b)
        assert response.status_code == 404, (method, path)
        # Identical to a workspace that does not exist: nothing reveals that it is real.
        assert response.json()["detail"] == not_found.json()["detail"]
        assert "A's secrets" not in response.text

    assert api.get("/api/v1/workspaces", headers=user_b).json() == []
    members = api.get(f"/api/v1/workspaces/{ws_a}/members", headers=user_a).json()
    assert len(members) == 1  # B's attempt added nobody


def test_leak_user_b_cannot_add_themselves_to_a_workspace(api: TestClient) -> None:
    user_a = login(api)
    b_email = unique_email("b")
    user_b = login(api, b_email)
    ws_a = create_workspace(api, user_a)
    response = api.post(
        f"/api/v1/workspaces/{ws_a}/members", json={"email": b_email}, headers=user_b
    )
    assert response.status_code == 404
    assert api.get(f"/api/v1/workspaces/{ws_a}", headers=user_b).status_code == 404


async def test_deleted_workspace_is_hidden_even_from_its_owner(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    async with db_engine.begin() as conn:
        await conn.execute(
            text("UPDATE workspaces SET deleted_at = now() WHERE id = :id"), {"id": ws}
        )
    assert api.get(f"/api/v1/workspaces/{ws}", headers=owner).status_code == 404
    assert api.get("/api/v1/workspaces", headers=owner).json() == []


# ------------------------------------------------------------------------------ profiles


def test_profile_name_and_organization_are_separate_from_workspaces(api: TestClient) -> None:
    user = login(api)
    response = api.patch(
        "/api/v1/auth/me",
        json={"name": "  Asha Rao ", "organization": "Acme Corp"},
        headers=user,
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Asha Rao"
    assert response.json()["organization"] == "Acme Corp"

    # A workspace has its own name; it belongs to the creator's organization by default.
    ws = api.post("/api/v1/workspaces", json={"name": "HR policies"}, headers=user).json()
    assert (ws["name"], ws["organization"]) == ("HR policies", "Acme Corp")
    other = api.post(
        "/api/v1/workspaces",
        json={"name": "Client handbook", "organization": "Globex"},
        headers=user,
    ).json()
    assert other["organization"] == "Globex"

    # The owner can change the workspace's organization; "" clears it.
    patched = api.patch(f"/api/v1/workspaces/{ws['id']}", json={"organization": ""}, headers=user)
    assert patched.json()["organization"] is None
    assert patched.json()["name"] == "HR policies"
    members = api.get(f"/api/v1/workspaces/{ws['id']}/members", headers=user).json()
    assert members[0]["name"] == "Asha Rao" and members[0]["organization"] == "Acme Corp"

    # Clearing the profile's organization with an empty string.
    cleared = api.patch("/api/v1/auth/me", json={"organization": ""}, headers=user).json()
    assert cleared["organization"] is None and cleared["name"] == "Asha Rao"


def test_profile_limits_and_login_required(api: TestClient) -> None:
    user = login(api)
    assert (
        api.patch("/api/v1/auth/me", json={"organization": "x" * 121}, headers=user).status_code
        == 422
    )
    assert api.patch("/api/v1/auth/me", json={"name": "A"}).status_code == 401


def test_a_member_cannot_change_the_workspace_organization(api: TestClient) -> None:
    owner = login(api)
    b_email = unique_email("b")
    member = login(api, b_email)
    ws = create_workspace(api, owner)
    api.post(f"/api/v1/workspaces/{ws}/members", json={"email": b_email}, headers=owner)
    response = api.patch(f"/api/v1/workspaces/{ws}", json={"organization": "Mine"}, headers=member)
    assert response.status_code == 403


def test_google_login_keeps_a_name_the_person_set(api: TestClient) -> None:
    fake = FakeGoogle(
        GoogleIdentity(
            sub=f"g-{uuid.uuid4().hex}", email=unique_email("g"), name="Google Name", picture=None
        )
    )
    state = _start_google_login(api, fake)
    api.get(f"/api/v1/auth/google/callback?code=good-code&state={state.state}")
    assert api.get("/api/v1/auth/me").json()["name"] == "Google Name"
    api.patch("/api/v1/auth/me", json={"name": "Chosen Name"})
    state = _start_google_login(api, fake)
    api.get(f"/api/v1/auth/google/callback?code=good-code&state={state.state}")
    assert api.get("/api/v1/auth/me").json()["name"] == "Chosen Name"
