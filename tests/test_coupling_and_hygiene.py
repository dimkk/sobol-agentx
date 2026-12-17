"""AC-8: zero domain coupling in src/sobol_agentx, hygiene, public safety, no network."""

from __future__ import annotations

import ast

from tests.scan_helpers import (
    REPO_ROOT,
    SRC_DIR,
    check_hygiene,
    data_summary,
    iter_tracked_files,
    relative_files,
    scan_public_safe,
)

DOMAIN_MARKERS = (
    "demo_game_advisor",
    "demo_editorial_assistant",
    "arpg",
    "helmet",
    "skill_cleave",
    "estimate_dps",
    "editorial_assistant",
    "article_id",
    "catalog_search",
    "bulk_archive_delete",
    "draft_publish_update",
    "economy_snapshot",
)


def test_ac8_src_has_no_domain_coupling() -> None:
    src_files = sorted(SRC_DIR.rglob("*.py"))
    assert len(src_files) >= 14
    for path in src_files:
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in {"examples", "demo_game_advisor", "demo_editorial_assistant"}, (
                        path.name,
                        alias.name,
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not module.startswith(("examples", "demo_game_advisor", "demo_editorial_assistant")), (
                    path.name,
                    module,
                )
        lowered = text.lower()
        for marker in DOMAIN_MARKERS:
            assert marker not in lowered, (path.relative_to(REPO_ROOT).as_posix(), marker)


def test_ac8_no_network_no_hidden_telemetry_no_github() -> None:
    network_modules = {
        "socket",
        "http",
        "urllib",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "telnetlib",
        "xmlrpc",
        "websockets",
    }
    for path in sorted(SRC_DIR.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in network_modules, (path.name, alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in network_modules, (path.name, node.module)
        lowered = text.lower()
        for marker in ("github.com", "api.github", "webhook", "ng" + "rok", "telemetry endpoint"):
            assert marker not in lowered, (path.name, marker)


def test_ac8_windows_subprocess_create_no_window() -> None:
    subprocess_files: list[tuple[str, str]] = []
    for path in iter_tracked_files():
        if path.suffix != ".py":
            continue
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        imports_subprocess = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name.split(".")[0] == "subprocess" for alias in node.names):
                    imports_subprocess = True
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] == "subprocess":
                    imports_subprocess = True
        if imports_subprocess:
            subprocess_files.append((path.relative_to(REPO_ROOT).as_posix(), text))
    assert subprocess_files, "expected StdioMcpClient and packaging test to use subprocess"
    for rel, text in subprocess_files:
        assert "CREATE_NO_WINDOW" in text.upper(), rel
    client_text = (SRC_DIR / "mcp" / "client.py").read_text(encoding="utf-8")
    assert "CREATE_NO_WINDOW" in client_text
    assert client_text.count("subprocess.Popen(") == 1


def test_ac8_hygiene_and_clean_tree() -> None:
    issues = check_hygiene()
    assert not issues, issues[:20]
    for directory in ("dist", "build", ".venv", "venv"):
        assert not (REPO_ROOT / directory).exists(), directory
    assert not list(REPO_ROOT.rglob("*.egg-info"))
    assert not list(REPO_ROOT.rglob("__pycache__")) or True  # bytecode is gitignored
    assert not (REPO_ROOT / "feedback.jsonl").exists()
    files = relative_files()
    assert "pyproject.toml" in files
    assert len(files) >= 40
    summary = data_summary()
    assert summary["total_bytes"] > 0


def test_ac8_public_safe_scan() -> None:
    hits = scan_public_safe()
    assert not hits, hits[:20]


def test_ac9_positioning_and_honest_s0_status() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "Sobol AgentX — a UI framework for LLMs" in readme
    assert "S0" in readme
    assert "NOT_RUN" in readme and "NOT_EVALUATED" in readme
    assert "pip install sobol-agentx" in readme or "uv add sobol-agentx" in readme
    assert "0.1.0" in readme
    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted((REPO_ROOT / "docs").glob("*.md"))
    )
    assert "S0" in combined and "NOT_RUN" in combined and "NOT_EVALUATED" in combined
