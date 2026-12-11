"""The repository secret scan (``scripts/secret_scan.py``).

Fake secrets are assembled at run time, so this file itself never matches a rule.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.secret_scan import forbidden, mask, scan_line, scan_working_tree


def _join(*parts: str) -> str:
    return "".join(parts)


@pytest.mark.parametrize(
    ("line", "rule"),
    [
        (
            _join("GOOGLE_CLIENT_SECRET=", "GOC", "SPX-", "a1B2c3D4e5F6g7H8i9J0k1L2m3"),
            "Google OAuth",
        ),
        (_join("key = AI", "za", "Sy" + "A" * 33), "Google API key"),
        (_join("token: gh", "p_", "x" * 36), "GitHub token"),
        (_join("AK", "IA", "ABCDEFGHIJKLMNOP"), "AWS access key"),
        (_join("-----BEGIN RSA ", "PRIVATE KEY-----"), "private key"),
        (_join("postgresql://neondb_owner:", "npg_", "Zx9", "Qw8Er7Ty6@ep-x.neon.tech/db"), "Neon"),
        (
            _join("DATABASE_URL=postgres://app:", "S3cr3tPassw0rd", "@db.internal:5432/app"),
            "database",
        ),
        (_join("Cookie: ec_session=", "Abc123_" * 6), "session cookie"),
        (_join('api_key = "', "sk-live-0123456789abcdef", '"'), "hard-coded secret"),
        (_join("MODAL_TOKEN_SECRET=as-", "q" * 22), "Modal token"),
    ],
)
def test_real_looking_secrets_are_found(line: str, rule: str) -> None:
    found = scan_line(line)
    assert found, line
    assert any(rule.lower() in name.lower() for name, _ in found), found


@pytest.mark.parametrize(
    "line",
    [
        "DATABASE_URL=postgresql+asyncpg://copilot:copilot@127.0.0.1:5432/copilot",
        "postgresql://u:p@127.0.0.1:1/prod",
        "postgresql://u:db-password-123@db.example.com/app",
        'GOOGLE_CLIENT_SECRET = "test-client-secret"',
        "password: <password>",
        "LLM_API_KEY=${LLM_API_KEY}",
        _join("token = gh", "p_", "x" * 36, "  # secret-scan: allow"),
        "The vault password for project falcon is tangerine-42.",
    ],
)
def test_placeholders_and_prose_are_not_findings(line: str) -> None:
    assert scan_line(line) == []


def test_masked_value_shows_only_four_characters() -> None:
    assert mask("supersecretvalue") == "supe...[16 chars]"
    assert "secretvalue" not in str(scan_line(_join("api_key='", "supersecretvalue", "'")))


def test_forbidden_paths() -> None:
    paths = [
        "backend/.env",
        "backend/.env.production",
        "backend/.env.example",
        "keys/deploy.pem",
        "home/.ssh/id_ed25519",
        "backend/app/main.py",
        "docs/environment.md",
    ]
    assert forbidden(paths) == [
        "backend/.env",
        "backend/.env.production",
        "home/.ssh/id_ed25519",
        "keys/deploy.pem",
    ]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)  # noqa: S603, S607


def test_working_tree_scan_finds_an_untracked_secret_but_not_ignored_files(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text(".env\n")
    (tmp_path / ".env").write_text(_join("GOOGLE_CLIENT_SECRET=GOC", "SPX-", "z" * 28) + "\n")
    (tmp_path / "config.py").write_text(_join("TOKEN = 'gh", "p_", "y" * 36, "'\n"))
    (tmp_path / "ok.py").write_text("print('hello')\n")

    findings = [str(f) for f in scan_working_tree(tmp_path)]
    assert len(findings) == 1
    assert findings[0].startswith("config.py:1: GitHub token (ghp_...")
    assert "y" * 36 not in findings[0]
