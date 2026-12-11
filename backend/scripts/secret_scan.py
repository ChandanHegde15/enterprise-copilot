"""Secret scan of the repository: every commit in the history plus the files that would be
committed next (tracked and untracked, minus what git ignores).

Standard library only, so it runs anywhere git does (CI runs it on the full history):

    .venv/Scripts/python -m scripts.secret_scan          # from backend/

Findings are printed with the secret masked (first four characters only), never in full.
Exit code 1 if anything is found. A line that holds a deliberate fake (a test placeholder)
can carry the comment ``secret-scan: allow``.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

ALLOW_MARKER = "secret-scan: allow"

# (name, pattern). The value reported is group "secret" if present, else the whole match.
RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("Google OAuth client secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Neon password", re.compile(r"\bnpg_[A-Za-z0-9]{10,}")),
    ("Render API key", re.compile(r"\brnd_[A-Za-z0-9]{20,}")),
    ("Modal token", re.compile(r"\b(?:ak|as)-[A-Za-z0-9]{20,}\b")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    (
        "database URL with a password",
        re.compile(r"postgres(?:ql)?(?:\+\w+)?://[^\s:/@'\"]+:(?P<secret>[^\s@'\"]+)@[^\s'\"]+"),
    ),
    (
        "session cookie value",
        re.compile(r"\bec_session=(?P<secret>[A-Za-z0-9_-]{30,})"),
    ),
    (
        "hard-coded secret",
        re.compile(
            r"""(?ix)\b(?:secret|password|passwd|api_?key|access_?token|auth_?token)\w*
            \s*[:=]\s*["'](?P<secret>[^"'\s]{16,})["']"""
        ),
    ),
]

# Values that are known placeholders (local Docker, tests, docs), compared exactly.
PLACEHOLDERS = frozenset(
    {"copilot", "p", "pass", "password", "secret", "postgres", "user", "<password>", "xxx"}
)
# A match pointing at a reserved example domain or this machine is a placeholder too.
_PLACEHOLDER_HOST = re.compile(
    r"@(?:[\w-]+\.)*example\.(?:com|org|net)\b|@127\.0\.0\.1\b|@localhost\b"
)
_PLACEHOLDER_HINT = re.compile(r"^(?:<.*>|\$\{.*\}|\$\w+|x+|\*+|\.\.\.|test[-_].*|fake[-_].*)$")

# Paths that must never be in the repository at all: environment files, keys, certificates.
FORBIDDEN_PATHS = re.compile(
    r"(?:^|/)(?:\.env(?:\.(?!example$)[^/]+)?|[^/]+\.(?:pem|key|p12|pfx)|id_(?:rsa|ed25519)[^/]*)$"
)


@dataclass(frozen=True, slots=True)
class Finding:
    where: str  # "path:line" or "commit abc1234 path"
    rule: str
    masked: str

    def __str__(self) -> str:
        return f"{self.where}: {self.rule} ({self.masked})"


def mask(value: str) -> str:
    return f"{value[:4]}...[{len(value)} chars]"


def _is_placeholder(value: str) -> bool:
    return value.lower() in PLACEHOLDERS or bool(_PLACEHOLDER_HINT.match(value))


def scan_line(line: str) -> list[tuple[str, str]]:
    """(rule, masked value) for every secret on one line."""
    if ALLOW_MARKER in line:
        return []
    found = []
    for name, pattern in RULES:
        for match in pattern.finditer(line):
            value = match.groupdict().get("secret") or match.group()
            if _is_placeholder(value) or _PLACEHOLDER_HOST.search(match.group()):
                continue
            found.append((name, mask(value)))
    return found


def scan_text(text: str, where: str) -> Iterator[Finding]:
    for number, line in enumerate(text.splitlines(), start=1):
        for rule, masked in scan_line(line):
            yield Finding(f"{where}:{number}", rule, masked)


def forbidden(paths: Iterable[str]) -> list[str]:
    return sorted({p for p in paths if FORBIDDEN_PATHS.search(p.replace("\\", "/"))})


# --------------------------------------------------------------------------------- git


def _git(root: Path, *args: str) -> str:
    # Fixed git arguments only; nothing comes from outside the script.
    result = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607 (git from PATH, as a developer would run it)
        cwd=root,
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout


def scan_working_tree(root: Path) -> list[Finding]:
    files = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    findings: list[Finding] = []
    for rel in sorted(filter(None, files.split("\0"))):
        path = root / rel
        if not path.is_file():
            continue
        data = path.read_bytes()
        if b"\0" in data[:8192]:  # binary
            continue
        findings.extend(scan_text(data.decode("utf-8", errors="replace"), rel))
    findings.extend(
        Finding(p, "file that must not be committed", "-")
        for p in forbidden(filter(None, files.split("\0")))
    )
    return findings


def scan_history(root: Path) -> list[Finding]:
    """Every line ever added in any commit on any branch, and every path ever committed."""
    log = _git(root, "log", "--all", "-p", "--no-color", "--no-ext-diff", "--format=@@commit %h")
    findings: list[Finding] = []
    commit, path = "?", "?"
    for line in log.splitlines():
        if line.startswith("@@commit "):
            commit = line.split()[1]
        elif line.startswith("+++ b/"):
            path = line[6:]
        elif line.startswith("+") and not line.startswith("+++"):
            findings.extend(
                Finding(f"commit {commit} {path}", rule, masked)
                for rule, masked in scan_line(line[1:])
            )
    names = _git(root, "log", "--all", "--name-only", "--format=")
    findings.extend(
        Finding(f"history {p}", "file that must not be committed", "-")
        for p in forbidden(filter(None, names.splitlines()))
    )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-history", action="store_true", help="only the working tree")
    args = parser.parse_args()
    root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    findings = scan_working_tree(root)
    commits = 0
    if not args.no_history:
        findings += scan_history(root)
        commits = len(_git(root, "rev-list", "--all").split())
    unique = list(dict.fromkeys(str(f) for f in findings))
    for line in unique:
        print(line)
    scope = "working tree" + (f" and {commits} commits" if commits else "")
    print(f"secret scan: {len(unique)} finding(s) in the {scope}")
    return 1 if unique else 0


if __name__ == "__main__":
    sys.exit(main())
