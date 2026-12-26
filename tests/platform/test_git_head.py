"""git_head decide se o motor esta "no commit e sem mudancas": o que nao se conferiu nunca conta como limpo."""
import subprocess
from pathlib import Path

import pytest

from agent_bar.platform.sketchup_sample import git_head


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                   capture_output=True)


@pytest.fixture
def engine(tmp_path: Path) -> Path:
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "server.py").write_text("x = 1\n", "utf-8")
    (tmp_path / ".gitignore").write_text(".venv/\n__pycache__/\n*.pyc\nbuild/\n*.egg-info/\n", "utf-8")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "engine")
    return tmp_path


def put(root: Path, name: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text("y = 2\n", "utf-8")


def test_ignored_files_and_outputs_outside_src_leave_the_engine_clean(engine):
    for name in (".venv/Scripts/python.exe", ".venv/Lib/site-packages/a.py", "src/pkg/__pycache__/server.pyc", "output.txt",
                 "out/run.json", "NVIDIA Corporation/cache/x.bin", "src/pkg.egg-info/PKG-INFO"):
        put(engine, name)
    assert git_head(engine)["dirty"] is False


@pytest.mark.parametrize("name", ["src/pkg/server/__init__.py", "src/outro.py", "src/pkg/com espaço.py"])
def test_an_untracked_file_under_src_is_a_change(engine, name):
    put(engine, name)
    assert git_head(engine)["dirty"] is True


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_a_change_git_was_told_to_overlook_is_a_change(engine, flag):
    git(engine, "update-index", flag, "src/pkg/server.py")
    put(engine, "src/pkg/server.py")
    assert git_head(engine)["dirty"] is True


def test_a_status_that_fails_is_never_clean(engine):
    (engine / ".git" / "index").write_bytes(b"broken")
    assert git_head(engine) is None


@pytest.mark.parametrize("name", ["json.py", "pkg/__init__.py", "pkg/__init__.pyc", "src/pkg/server/__init__.pyc",
                                  "src/pkg/build/mod.py"])
def test_an_ignored_or_root_file_that_python_would_import_is_a_change(engine, name):
    put(engine, name)
    assert git_head(engine)["dirty"] is True


def test_a_file_excluded_on_this_machine_only_is_still_seen(engine):
    (engine / ".git" / "info").mkdir(exist_ok=True)
    (engine / ".git" / "info" / "exclude").write_text("*.py\n", "utf-8")
    put(engine, "src/json.py")
    assert git_head(engine)["dirty"] is True


@pytest.mark.parametrize("staged", [False, True])
def test_a_tracked_change_is_a_change(engine, staged):
    put(engine, "src/pkg/server.py")
    if staged:
        git(engine, "add", "src/pkg/server.py")
    assert git_head(engine)["dirty"] is True
