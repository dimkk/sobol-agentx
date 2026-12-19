"""Test helpers for hygiene and public-safety scans."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src" / "sobol_agentx"

EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    ".ruff_cache",
    ".mypy_cache",
    ".venv",
    "venv",
    "build",
    "dist",
}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".whl"}
BINARY_IMAGE_SUFFIXES = {".png"}


def _j(*parts: str) -> str:
    return "".join(parts)


_PRIVATE_TERMS = [
    _j("sobol", "-advisor"),
    _j("solutions", "-library"),
    _j("po", "e2", "mcp"),
    _j("dimkk", "-obol-infra"),
    _j("shadow", "-pacer"),
    _j("repo", "e"),
    _j("po", "b2"),
    _j("po", "e", ".", "ninja"),
    _j("po", "e2", "scout"),
    _j("ee2", "-offline"),
    _j("pacer", "ctl"),
    _j("pacer", ":", "//"),
    _j("po", "e2"),
    _j("trade", "2"),
    _j("mary", "volk"),
    _j("e", "conf"),
    _j("ky", "3a"),
    "\u041b\u0451\u0448\u0430",
    "\u0421\u0431\u0435\u0440",
]

_PATTERN_SPECS: list[tuple[str, re.Pattern[str]]] = [
    # Public adapter names are allowed. Repository links and stand details never are.
    ("internal_url", re.compile(r"(?:github[.]com[/:]|git@)[^\s]+/(?:matryoshka|shadowpacer)\b", re.I)),
    ("internal_url", re.compile(r"\bWIN-[A-Z0-9]{8,}\b", re.I)),
    (
        "private_name",
        re.compile("|".join(re.escape(term) for term in _PRIVATE_TERMS), re.IGNORECASE),
    ),
    ("personal_path", re.compile(_j("C:", "\\\\", "Us", "ers", "\\\\"))),
    ("personal_path", re.compile(_j("C:", "/", "Us", "ers", "/"))),
    ("personal_path", re.compile(_j("/", "Us", "ers", "/"))),
    ("personal_path", re.compile(_j("/home/", "[a-z0-9_-]+"))),
    ("internal_url", re.compile(_j("ng", "rok"))),
    ("internal_url", re.compile(_j(r"127\.0\.0\.1:1809", "[78]"))),
    ("secret", re.compile(_j("s", "k-") + r"[A-Za-z0-9]")),
    ("secret", re.compile(_j("gh", "[pousr]_") + r"[A-Za-z0-9]{8,}")),
    ("secret", re.compile(_j("git", "hub[_]pat_") + r"[A-Za-z0-9_]{8,}")),
    ("secret", re.compile(_j("AK", "IA") + r"[0-9A-Z]{16}")),
    ("secret", re.compile(_j("Bea", r"rer\s+") + r"[A-Za-z0-9._-]{16,}")),
    ("secret", re.compile(_j("Bearer", r"\s+") + r"[A-Za-z0-9._~+/=-]{8,}")),
    ("secret", re.compile(_j("-----BE", "GIN .*", "PRIV", "ATE KEY-----"))),
    ("secret", re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")),
    ("secret", re.compile(r"[A-Za-z0-9._%+-]+" + "@" + r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("process_leak", re.compile(_j(r"\bPR", r"\s*#?\d+"))),
    ("process_leak", re.compile(_j("Strong", "-Model Gate"))),
    ("process_leak", re.compile(_j("Neon", " MEDIUM"))),
    ("process_leak", re.compile(_j("Neon", " LOW"))),
    ("process_leak", re.compile(_j("T6", "-SBR-"))),
    ("process_leak", re.compile(_j(r"\bSb", "er\\b"))),
]

PUBLIC_PATTERNS: list[tuple[str, re.Pattern[str]]] = _PATTERN_SPECS


def iter_tracked_files() -> list[Path]:
    files: list[Path] = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT)
        if any(
            part in EXCLUDED_DIRS or part.endswith(".egg-info") for part in relative.parts
        ):
            continue
        if path.suffix in EXCLUDED_SUFFIXES:
            continue
        files.append(path)
    return sorted(files, key=lambda item: item.relative_to(REPO_ROOT).as_posix())


def relative_files() -> list[str]:
    return [path.relative_to(REPO_ROOT).as_posix() for path in iter_tracked_files()]


def check_hygiene() -> list[str]:
    issues: list[str] = []
    for path in iter_tracked_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        raw = path.read_bytes()
        if path.suffix.lower() in BINARY_IMAGE_SUFFIXES:
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                issues.append(f"invalid PNG header: {rel}")
            continue
        if raw.startswith(b"\xef\xbb\xbf"):
            issues.append(f"BOM: {rel}")
        if b"\r" in raw:
            issues.append(f"CR/CRLF: {rel}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            issues.append(f"UTF-8 decode error in {rel}: {exc}")
            continue
        for number, line in enumerate(text.split("\n"), start=1):
            if line != line.rstrip(" \t"):
                issues.append(f"trailing whitespace: {rel}:{number}")
    return issues


def scan_public_safe() -> list[tuple[str, str, str, str]]:
    hits: list[tuple[str, str, str, str]] = []
    for path in iter_tracked_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for category, pattern in PUBLIC_PATTERNS:
            for match in pattern.finditer(text):
                sample = match.group(0)[:24]
                hits.append((category, rel, pattern.pattern[:60], sample))
    return hits


def data_summary() -> dict[str, Any]:
    files = relative_files()
    return {
        "files": len(files),
        "total_bytes": sum((REPO_ROOT / rel).stat().st_size for rel in files),
    }


def secret_fixtures() -> dict[str, str]:
    """Build secret-like values without embedding them as literals in source."""
    bearer = "Bea" + "rer " + "to" + "ken" + "AbCdEfGh12345678"
    jwt = (
        "eyJ"
        + "hbGciOiJIUzI1NiJ9"
        + "."
        + "eyJzdWIiOiIxMjM0In0"
        + "."
        + "c2lnbmF0dXJlfDEyMzQ"
    )
    api_key = "s" + "k-" + "AbCdEfGh1234567890"
    gh_token = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    pat = "github" + "_pat_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5"
    aws = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
    private_key = (
        "-----BE"
        + "GIN "
        + "PRIV"
        + "ATE KEY-----"
        + "MIIBOgIBAAJBAK"
        + "-----E"
        + "ND "
        + "PRIV"
        + "ATE KEY-----"
    )
    windows_path = "C:" + "\\" + "Users" + "\\" + "alice" + "\\" + "notes.txt"
    posix_path = "/" + "Users/" + "alice" + "/Documents/plan.txt"
    home_path = "/" + "home/" + "bob" + "/.config/token.txt"
    email = "alice" + "@" + "example" + ".com"
    return {
        "bearer": bearer,
        "jwt": jwt,
        "api_key": api_key,
        "gh_token": gh_token,
        "pat": pat,
        "aws": aws,
        "private_key": private_key,
        "windows_path": windows_path,
        "posix_path": posix_path,
        "home_path": home_path,
        "email": email,
    }
