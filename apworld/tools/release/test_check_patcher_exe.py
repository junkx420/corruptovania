"""Tests for apworld/tools/release/check_patcher_exe.py. Run from the repo root:

    python -m pytest -q apworld/tools/release
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import check_patcher_exe as cpe

SOURCE = "tools/prime3_patcher/MP3Randomizer/Program.cs"
TESTS = "tools/prime3_patcher/MP3Randomizer.Tests/Tests.cs"


def commit(repo: Path, path: str, content: str) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    subprocess.run(["git", "-C", str(repo), "add", path], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                    "-m", f"change {path}"], check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    commit(tmp_path, SOURCE, "v1")
    commit(tmp_path, cpe.EXE_PATH, "exe1")
    return tmp_path


def test_up_to_date(repo: Path) -> None:
    assert cpe.stale_source_commits(repo) == []
    assert cpe.main(["--repo", str(repo)]) == 0


def test_source_change_after_exe_is_stale(repo: Path) -> None:
    commit(repo, SOURCE, "v2")
    stale = cpe.stale_source_commits(repo)
    assert len(stale) == 1
    assert stale[0].endswith(f"change {SOURCE}")
    assert cpe.main(["--repo", str(repo)]) == 1


def test_rebuild_fixes_it(repo: Path) -> None:
    commit(repo, SOURCE, "v2")
    commit(repo, cpe.EXE_PATH, "exe2")
    assert cpe.stale_source_commits(repo) == []


def test_test_project_is_ignored(repo: Path) -> None:
    commit(repo, TESTS, "test")
    assert cpe.stale_source_commits(repo) == []


def test_missing_exe(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    commit(tmp_path, SOURCE, "v1")
    with pytest.raises(RuntimeError, match="no commit touches"):
        cpe.stale_source_commits(tmp_path)
