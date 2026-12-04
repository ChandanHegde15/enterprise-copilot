"""Read-only access to public GitHub repositories (requirement R5).

A sync costs two API calls: the commit the ref points to, then that commit's full file tree,
which lists every file with its git blob SHA. Comparing blob SHAs with the stored ones tells
exactly which files were added, changed or removed. File contents come from
raw.githubusercontent.com pinned to the commit (not counted against the API rate limit), and
each download is checked against its blob SHA.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import Settings
from app.ingestion.extract import MARKDOWN, PLAIN_TEXT

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_REF = re.compile(r"^[A-Za-z0-9._/-]{1,255}$")
SHA = re.compile(r"^[0-9a-f]{40}$")

# Text formats a repository connector indexes. Markdown keeps its heading paths; everything
# else (plain text, reStructuredText, code, configuration) is indexed as plain text.
CODE_EXTENSIONS = frozenset(
    {
        *(".txt", ".rst", ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".java", ".kt"),
        *(".rs", ".rb", ".php", ".cs", ".c", ".h", ".cpp", ".hpp", ".swift", ".scala", ".sh"),
        *(".sql", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".json", ".css", ".html"),
    }
)
MARKDOWN_EXTENSIONS = frozenset({".md", ".markdown"})
DEFAULT_GLOBS = ["**/*.md"]


class GitHubError(Exception):
    """A failure with a message that is safe to show to users."""

    def __init__(self, message: str, *, reason: str) -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason  # not_found, rate_limited, unavailable, too_large, corrupt


@dataclass(frozen=True, slots=True)
class RepoInfo:
    owner: str
    name: str
    default_branch: str
    private: bool


@dataclass(frozen=True, slots=True)
class RepoFile:
    path: str
    blob_sha: str
    size: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    commit_sha: str
    files: list[RepoFile]


class GitHubClient(Protocol):
    async def repository(self, owner: str, name: str) -> RepoInfo: ...

    async def snapshot(self, owner: str, name: str, ref: str) -> Snapshot: ...

    async def fetch(self, owner: str, name: str, commit_sha: str, path: str) -> bytes: ...

    async def close(self) -> None: ...


# ------------------------------------------------------------------------------ helpers


def parse_repository(text: str) -> tuple[str, str]:
    """``owner/name`` or a github.com URL → (owner, name), lower case. Raises ValueError."""
    value = text.strip()
    if value.startswith(("https://", "http://")):
        parts = urlsplit(value)
        if parts.hostname not in ("github.com", "www.github.com"):
            raise ValueError("only github.com repositories are supported")
        value = parts.path
    value = value.strip("/").removesuffix(".git")
    pieces = value.split("/")
    if len(pieces) != 2 or not _OWNER.fullmatch(pieces[0]) or not _REPO.fullmatch(pieces[1]):
        raise ValueError("expected 'owner/name' or https://github.com/owner/name")
    if pieces[1] in (".", ".."):
        raise ValueError("invalid repository name")
    return pieces[0].lower(), pieces[1].lower()


def validate_ref(ref: str) -> str:
    ref = ref.strip()
    if not _REF.fullmatch(ref) or ".." in ref or ref.startswith(("/", "-")) or ref.endswith("/"):
        raise ValueError("ref must be a branch, tag or commit SHA")
    return ref


def glob_regex(pattern: str) -> re.Pattern[str]:
    """A glob over repository paths: ``*`` and ``?`` stay inside one folder, ``**`` crosses
    folders (``docs/**/*.md`` matches ``docs/a.md`` and ``docs/x/y/b.md``)."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def validate_glob(pattern: str) -> str:
    pattern = pattern.strip().lstrip("/")
    if not pattern or len(pattern) > 200 or ".." in pattern.split("/"):
        raise ValueError("invalid glob")
    return pattern


def matches_any(path: str, patterns: list[re.Pattern[str]]) -> bool:
    return any(p.fullmatch(path) for p in patterns)


def media_type_for(path: str) -> str | None:
    """The media type to index a repository file as, or None if it is not a text format."""
    suffix = PurePosixPath(path.lower()).suffix
    if suffix in MARKDOWN_EXTENSIONS:
        return MARKDOWN
    if suffix in CODE_EXTENSIONS:
        return PLAIN_TEXT
    return None


def git_blob_sha(data: bytes) -> str:
    """The SHA git gives a file's content (what the tree lists for it)."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


# ------------------------------------------------------------------------- real client


class GitHubAPI:
    """The GitHub REST API (anonymous, or with ``GITHUB_TOKEN`` for a higher rate limit)."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "enterprise-copilot-connector",
        }
        token = settings.github_token.get_secret_value()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._raw_url = settings.github_raw_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=settings.github_api_url.rstrip("/"),
            headers=headers,
            timeout=settings.github_timeout_s,
            transport=transport,
            follow_redirects=True,  # renamed repositories redirect
        )
        self._raw = httpx.AsyncClient(
            headers={"User-Agent": headers["User-Agent"]},
            timeout=settings.github_timeout_s,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()
        await self._raw.aclose()

    async def repository(self, owner: str, name: str) -> RepoInfo:
        data = await self._get_json(f"/repos/{owner}/{name}", missing="Repository not found.")
        return RepoInfo(
            owner=owner,
            name=name,
            default_branch=str(data["default_branch"]),
            private=bool(data.get("private")),
        )

    async def snapshot(self, owner: str, name: str, ref: str) -> Snapshot:
        commit = await self._get_json(
            f"/repos/{owner}/{name}/commits/{quote(ref, safe='/')}",
            missing=f"Branch, tag or commit '{ref}' not found in {owner}/{name}.",
        )
        commit_sha = str(commit["sha"])
        tree_sha = str(commit["commit"]["tree"]["sha"])
        tree = await self._get_json(
            f"/repos/{owner}/{name}/git/trees/{tree_sha}?recursive=1",
            missing="Repository tree not found.",
        )
        if tree.get("truncated"):
            raise GitHubError(
                "The repository is too large to list in one request; it is not supported.",
                reason="too_large",
            )
        files = [
            RepoFile(path=str(e["path"]), blob_sha=str(e["sha"]), size=int(e.get("size", 0)))
            for e in tree.get("tree", [])
            if e.get("type") == "blob" and e.get("mode") != "120000"  # skip symlinks
        ]
        return Snapshot(commit_sha=commit_sha, files=files)

    async def fetch(self, owner: str, name: str, commit_sha: str, path: str) -> bytes:
        url = f"{self._raw_url}/{owner}/{name}/{commit_sha}/{quote(path, safe='/')}"
        try:
            response = await self._raw.get(url)
        except httpx.HTTPError as exc:
            raise _unavailable() from exc
        if response.status_code == 404:
            raise GitHubError(f"File '{path}' not found at {commit_sha[:7]}.", reason="not_found")
        if response.status_code != 200:
            raise _unavailable()
        return response.content

    async def _get_json(self, path: str, *, missing: str) -> dict:
        try:
            response = await self._client.get(path)
        except httpx.HTTPError as exc:
            raise _unavailable() from exc
        if response.status_code in (404, 422):
            # Private repositories also answer 404 to anonymous requests.
            raise GitHubError(
                missing + " Only public repositories are supported.", reason="not_found"
            )
        if response.status_code == 429 or (
            response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            raise GitHubError(
                "GitHub's rate limit was reached. Try again later (or set GITHUB_TOKEN).",
                reason="rate_limited",
            )
        if response.status_code != 200:
            raise _unavailable()
        try:
            data = response.json()
        except ValueError as exc:
            raise _unavailable() from exc
        if not isinstance(data, dict):
            raise _unavailable()
        return data


def _unavailable() -> GitHubError:
    return GitHubError("GitHub could not be reached. Try again later.", reason="unavailable")
