"""Fails when the checked-in MP3Randomizer EXE may be older than its C# sources.

The single-file EXE (randovania/data/gollop_mp3_patcher/MP3Randomizer.exe) is built by hand from
tools/prime3_patcher/MP3Randomizer/ and committed. Single-file publishes are not byte-reproducible, so this
check compares Git history instead of bytes: every commit that changed the sources must be contained in the
newest commit that changed the EXE. The test project (tools/prime3_patcher/MP3Randomizer.Tests) is not part
of the EXE and is ignored.

Needs the full history (CI: actions/checkout with fetch-depth: 0). Run from anywhere inside the repo:

    python apworld/tools/release/check_patcher_exe.py
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

EXE_PATH = "randovania/data/gollop_mp3_patcher/MP3Randomizer.exe"
SOURCE_DIR = "tools/prime3_patcher/MP3Randomizer/"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def stale_source_commits(repo: Path, rev: str = "HEAD") -> list[str]:
    """Commits that changed the sources but are not contained in the newest EXE commit ("<sha> <subject>")."""
    exe_commit = git(repo, "rev-list", "-1", rev, "--", EXE_PATH)
    if not exe_commit:
        raise RuntimeError(f"no commit touches {EXE_PATH}; is the history complete (fetch-depth: 0)?")
    if git(repo, "rev-parse", "--is-shallow-repository") == "true":
        raise RuntimeError("shallow clone: the check needs the full history (fetch-depth: 0)")
    out = git(repo, "log", "--format=%h %s", f"{exe_commit}..{rev}", "--", SOURCE_DIR)
    return out.splitlines() if out else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--rev", default="HEAD")
    args = parser.parse_args(argv)
    stale = stale_source_commits(args.repo, args.rev)
    if stale:
        print(f"{EXE_PATH} is older than these changes to {SOURCE_DIR}:")
        for line in stale:
            print(f"  {line}")
        print("Rebuild the EXE (dotnet publish, see tools/prime3_patcher) and commit it.")
        return 1
    print(f"{EXE_PATH} is up to date with {SOURCE_DIR}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
