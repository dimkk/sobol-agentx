"""AC-1: clean wheel install and editable install in isolated virtual environments."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from examples.demo_game_advisor.server import ITEM_LOOKUP_QUERY
from sobol_agentx import StdioMcpClient, result_structured
from tests.scan_helpers import REPO_ROOT


def _creationflags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_creationflags(),
    )


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("VIRTUAL_ENV", None)
    env.pop("PYTHONHOME", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("UV_NO_PROGRESS", "1")
    return env


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _create_venv(tmp_path: Path, name: str) -> tuple[Path, str | None]:
    venv_dir = tmp_path / name
    uv = shutil.which("uv")
    if uv:
        proc = _run([uv, "venv", str(venv_dir), "--python", sys.executable], cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr + proc.stdout
    else:
        proc = _run([sys.executable, "-m", "venv", str(venv_dir)], cwd=tmp_path)
        assert proc.returncode == 0, proc.stderr + proc.stdout
    return _venv_python(venv_dir), uv


def _install(
    venv_python: Path,
    uv: str | None,
    target: str,
    *,
    editable: bool = False,
) -> None:
    target_args = ["-e", target] if editable else [target]
    if uv:
        proc = _run(
            [uv, "pip", "install", "--python", str(venv_python), *target_args],
            cwd=venv_python.parent,
            env=_clean_env(),
        )
    else:
        proc = _run(
            [
                str(venv_python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                *target_args,
            ],
            cwd=venv_python.parent,
            env=_clean_env(),
        )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def _build_wheel(tmp_path: Path) -> Path:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    proc = _run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist_dir)],
        cwd=REPO_ROOT,
        env=_clean_env(),
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    wheels = sorted(dist_dir.glob("sobol_agentx-0.1.0-*.whl"))
    assert len(wheels) == 1, list(dist_dir.iterdir())
    return wheels[0]


def _assert_import_check(venv_python: Path, tmp_path: Path, *, expect_site_packages: bool) -> None:
    script = (
        "import sobol_agentx\n"
        "assert sobol_agentx.__version__ == '0.1.0'\n"
        "schema = sobol_agentx.load_bundled_schema('error-envelope')\n"
        "assert schema['$id'] == 'urn:agentx:schema:error-envelope:1'\n"
        "print(sobol_agentx.__file__)\n"
    )
    proc = _run([str(venv_python), "-c", script], cwd=tmp_path, env=_clean_env())
    assert proc.returncode == 0, proc.stderr + proc.stdout
    location = Path(proc.stdout.strip().splitlines()[-1]).resolve()
    if expect_site_packages:
        assert "site-packages" in location.as_posix(), location
        assert (REPO_ROOT / "src").resolve().as_posix() not in location.as_posix(), location
    else:
        assert str((REPO_ROOT / "src").resolve()) in str(location), location


def test_ac1_clean_wheel_install_and_demo_smoke(tmp_path: Path) -> None:
    wheel = _build_wheel(tmp_path)
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    assert "sobol_agentx/__init__.py" in names
    assert "sobol_agentx/py.typed" in names
    assert "sobol_agentx/app.py" in names
    for schema_name in (
        "agentx-contract.v2",
        "capability-index",
        "elicitation-request",
        "error-envelope",
        "lifecycle-result",
        "telemetry-event",
        "tool-metadata",
    ):
        assert f"sobol_agentx/schemas/{schema_name}.schema.json" in names
    assert not any(name.startswith(("examples/", "tests/")) for name in names)

    venv_python, uv = _create_venv(tmp_path, "venv_clean")
    _install(venv_python, uv, str(wheel))
    _assert_import_check(venv_python, tmp_path, expect_site_packages=True)

    env = _clean_env()
    # The core imports in an empty environment. Only the game uses the GraphQL extra.
    _install(venv_python, uv, "graphql-core>=3.2,<4")
    game_feedback = tmp_path / "clean_game_feedback.jsonl"
    game_env = dict(env)
    game_env["AGENTX_FEEDBACK_PATH"] = str(game_feedback)
    with StdioMcpClient(
        [str(venv_python), "-m", "examples.demo_game_advisor.server"],
        cwd=REPO_ROOT,
        env=game_env,
    ) as client:
        init = client.initialize()
        assert init["serverInfo"] == {"name": "arpg-advisor", "version": "0.1.0"}
        tools = {tool["name"] for tool in client.list_tools()}
        assert "graphql_execute" in tools
        executed = result_structured(
            client.call_tool(
                "graphql_execute",
                {"document": ITEM_LOOKUP_QUERY, "variables": {"slot": "ring", "maxLevel": 20}},
            )
        )
        assert executed["data"]["data"]["items"]["coverage"] == "covered"
        assert executed["data"]["data"]["items"]["excludedUnknownLevelCount"] == 1
        discover = result_structured(client.call_tool("agentx_discover", {}))
        assert discover["counts"] == {"supported": 2, "gated": 1, "unsupported": 1}
        assert client.stray_stdout_lines == []

    editorial_feedback = tmp_path / "clean_editorial_feedback.jsonl"
    editorial_env = dict(env)
    editorial_env["AGENTX_FEEDBACK_PATH"] = str(editorial_feedback)
    reader = {"subject": "clean-reader", "roles": ["reader"]}
    with StdioMcpClient(
        [str(venv_python), "-m", "examples.demo_editorial_assistant.server"],
        cwd=REPO_ROOT,
        env=editorial_env,
    ) as client:
        init = client.initialize()
        assert init["serverInfo"] == {"name": "editorial-assistant", "version": "0.1.0"}
        search = result_structured(client.call_tool("catalog_search", {"query": "guide"}, caller=reader))
        assert search["data"]["total"] == 2
        denied = client.call_tool(
            "plan_draft_publish_update",
            {
                "article_id": "article_release_notes",
                "title": "Release notes v2",
                "summary": "Updated notes for the catalog release.",
                "status": "published",
            },
            caller=reader,
        )
        assert denied["isError"] is True
        assert result_structured(denied)["status"] == 403
    with StdioMcpClient(
        [
            str(venv_python),
            "-c",
            "from examples.demo_editorial_assistant.app import build_app; build_app().serve_stdio()",
        ],
        cwd=REPO_ROOT,
        env=editorial_env,
    ) as client:
        plan = result_structured(
            client.call_tool(
                "plan_draft_publish_update",
                {
                    "article_id": "article_release_notes",
                    "title": "Release notes v2",
                    "summary": "Updated notes for the catalog release.",
                    "status": "published",
                },
            )
        )
        assert plan["lifecycle"]["status"] == "plan" or plan["lifecycle"]["status"] == "ok"
        handle = plan["lifecycle"]["plan_handle"]
        applied = result_structured(client.call_tool("apply_draft_publish_update", handle))
        assert applied["data"]["revision"] == 2
        assert client.stray_stdout_lines == []


def test_ac1_editable_install(tmp_path: Path) -> None:
    venv_python, uv = _create_venv(tmp_path, "venv_editable")
    _install(venv_python, uv, str(REPO_ROOT), editable=True)
    _assert_import_check(venv_python, tmp_path, expect_site_packages=False)
