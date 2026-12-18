"""Shared pytest fixtures for sobol-agentx tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"

for entry in (
    (str(REPO_ROOT),) if os.getenv("AGENTX_TEST_WHEEL") else (str(SRC_DIR), str(REPO_ROOT))
):
    if entry not in sys.path:
        sys.path.insert(0, entry)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def src_dir() -> Path:
    return SRC_DIR


@pytest.fixture(scope="session")
def subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    parts = [] if os.getenv("AGENTX_TEST_WHEEL") else [str(SRC_DIR), str(REPO_ROOT)]
    if existing:
        parts.append(existing)
    if parts:
        env["PYTHONPATH"] = os.pathsep.join(parts)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def secret_fixtures() -> dict[str, str]:
    """Build secret-like values without embedding them as literals in source."""
    bearer = "Bea" + "rer " + "to" + "ken" + "AbCdEfGh12345678"
    jwt = "eyJ" + "hbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxMjM0In0" + "." + "c2lnbmF0dXJlfDEyMzQ"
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
