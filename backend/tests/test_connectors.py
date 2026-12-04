"""GitHub connector helpers and the REST client (no network: httpx.MockTransport)."""

from __future__ import annotations

import json

import httpx
import pytest

from app.connectors.github import (
    GitHubAPI,
    GitHubError,
    git_blob_sha,
    glob_regex,
    matches_any,
    media_type_for,
    parse_repository,
    validate_glob,
    validate_ref,
)
from app.connectors.sync import display_name
from tests.conftest import make_settings

COMMIT = "a" * 40
TREE = "b" * 40

# ------------------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("encode/httpx", ("encode", "httpx")),
        ("Encode/HTTPX", ("encode", "httpx")),
        ("https://github.com/encode/httpx", ("encode", "httpx")),
        ("https://github.com/encode/httpx.git", ("encode", "httpx")),
        ("https://github.com/encode/httpx/", ("encode", "httpx")),
        (" my-org/repo.name_2 ", ("my-org", "repo.name_2")),
    ],
)
def test_parse_repository(text: str, expected: tuple[str, str]) -> None:
    assert parse_repository(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "httpx",
        "a/b/c",
        "https://gitlab.com/a/b",
        "https://evil.example/github.com/a/b",
        "-bad/repo",
        "owner/..",
        "owner/re po",
        "",
    ],
)
def test_parse_repository_rejects(text: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        parse_repository(text)


@pytest.mark.parametrize("ref", ["main", "release/1.x", "v0.28.1", "a" * 40])
def test_valid_refs(ref: str) -> None:
    assert validate_ref(ref) == ref


@pytest.mark.parametrize("ref", ["", "a..b", "/main", "main/", "-x", "has space", "a?b"])
def test_invalid_refs(ref: str) -> None:
    with pytest.raises(ValueError, match="ref"):
        validate_ref(ref)


@pytest.mark.parametrize(
    ("glob", "path", "matched"),
    [
        ("**/*.md", "README.md", True),
        ("**/*.md", "docs/a/b/c.md", True),
        ("docs/**/*.md", "docs/index.md", True),
        ("docs/**/*.md", "docs/advanced/timeouts.md", True),
        ("docs/**/*.md", "README.md", False),
        ("docs/**/*.md", "other/docs/x.md", False),
        ("docs/*.md", "docs/advanced/x.md", False),
        ("*.md", "docs/x.md", False),
        ("src/**", "src/a/b.py", True),
        ("file?.txt", "file1.txt", True),
        ("file?.txt", "file10.txt", False),
        ("a.b/*.md", "axb/c.md", False),  # dots are literal
    ],
)
def test_glob_matching(glob: str, path: str, matched: bool) -> None:
    assert bool(glob_regex(glob).fullmatch(path)) is matched
    assert matches_any(path, [glob_regex("nothing"), glob_regex(glob)]) is matched


def test_validate_glob() -> None:
    assert validate_glob(" /docs/**/*.md ") == "docs/**/*.md"
    for bad in ["", "../secrets/*", "docs/../../x", "x" * 201]:
        with pytest.raises(ValueError, match="glob"):
            validate_glob(bad)


def test_media_types() -> None:
    assert media_type_for("docs/Guide.MD") == "text/markdown"
    assert media_type_for("src/app.py") == "text/plain"
    assert media_type_for("notes.txt") == "text/plain"
    assert media_type_for("logo.png") is None
    assert media_type_for("Makefile") is None


def test_git_blob_sha_matches_git() -> None:
    # Values from `git hash-object`.
    assert git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_display_name_keeps_the_end_of_long_paths() -> None:
    assert display_name("docs/a.md") == "docs/a.md"
    long = "d/" * 200 + "file.md"
    shown = display_name(long)
    assert len(shown) == 255
    assert shown.endswith("file.md")


# ---------------------------------------------------------------------------- REST client


def _api(handler, **settings: object) -> GitHubAPI:  # noqa: ANN001
    return GitHubAPI(make_settings(**settings), transport=httpx.MockTransport(handler))


def _json(data: object, status: int = 200, **headers: str) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(data), headers=headers)


async def test_snapshot_lists_files_with_blob_shas() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/repos/encode/httpx/commits/main":
            return _json({"sha": COMMIT, "commit": {"tree": {"sha": TREE}}})
        if request.url.path == f"/repos/encode/httpx/git/trees/{TREE}":
            assert request.url.params["recursive"] == "1"
            return _json(
                {
                    "truncated": False,
                    "tree": [
                        {"path": "docs", "type": "tree", "sha": "1" * 40},
                        {"path": "docs/a.md", "type": "blob", "sha": "2" * 40, "size": 12},
                        {"path": "link.md", "type": "blob", "mode": "120000", "sha": "3" * 40},
                    ],
                }
            )
        return httpx.Response(500)

    api = _api(handler)
    snapshot = await api.snapshot("encode", "httpx", "main")
    await api.close()
    assert snapshot.commit_sha == COMMIT
    assert [(f.path, f.blob_sha, f.size) for f in snapshot.files] == [("docs/a.md", "2" * 40, 12)]
    assert len(seen) == 2  # two API calls per sync
    assert "authorization" not in seen[0].headers
    assert seen[0].headers["user-agent"] == "enterprise-copilot-connector"


async def test_token_is_sent_when_configured() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json({"default_branch": "master", "private": False})

    api = _api(handler, github_token="ghp_test")
    info = await api.repository("encode", "httpx")
    await api.close()
    assert info.default_branch == "master"
    assert info.private is False
    assert seen[0].headers["authorization"] == "Bearer ghp_test"


async def test_truncated_tree_is_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/commits/" in request.url.path:
            return _json({"sha": COMMIT, "commit": {"tree": {"sha": TREE}}})
        return _json({"truncated": True, "tree": []})

    api = _api(handler)
    with pytest.raises(GitHubError) as info:
        await api.snapshot("big", "repo", "main")
    await api.close()
    assert info.value.reason == "too_large"


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(404), "not_found"),
        (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), "rate_limited"),
        (httpx.Response(429), "rate_limited"),
        (httpx.Response(403), "unavailable"),
        (httpx.Response(502), "unavailable"),
        (httpx.Response(200, content=b"not json"), "unavailable"),
        (httpx.Response(200, content=b"[1, 2]"), "unavailable"),
    ],
)
async def test_api_errors_become_safe_messages(response: httpx.Response, reason: str) -> None:
    api = _api(lambda request: response)
    with pytest.raises(GitHubError) as info:
        await api.repository("encode", "httpx")
    await api.close()
    assert info.value.reason == reason
    assert "Traceback" not in info.value.message


async def test_network_failure_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    api = _api(handler)
    with pytest.raises(GitHubError) as info:
        await api.snapshot("encode", "httpx", "main")
    with pytest.raises(GitHubError) as fetch_info:
        await api.fetch("encode", "httpx", COMMIT, "docs/a.md")
    await api.close()
    assert info.value.reason == fetch_info.value.reason == "unavailable"


async def test_fetch_downloads_the_file_at_the_commit() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("missing.md"):
            return httpx.Response(404)
        return httpx.Response(200, content=b"# Title\n")

    api = _api(handler, github_token="ghp_secret")
    data = await api.fetch("encode", "httpx", COMMIT, "docs/my file#1.md")
    with pytest.raises(GitHubError) as info:
        await api.fetch("encode", "httpx", COMMIT, "docs/missing.md")
    await api.close()
    assert data == b"# Title\n"
    assert info.value.reason == "not_found"
    url = seen[0].url
    assert url.host == "raw.githubusercontent.com"
    assert url.raw_path.decode() == f"/encode/httpx/{COMMIT}/docs/my%20file%231.md"
    assert "authorization" not in seen[0].headers  # the token is only for the API
