"""Tests for apworld/tools/check_pyright.py (the pyright run itself is checked in CI). Run from the repo root:

    python -m pytest -q apworld/tools/test_check_pyright.py
"""

from __future__ import annotations

from pathlib import Path

import check_pyright as cp


def diag(path: Path, rule: str | None, severity: str = "error") -> dict:
    result = {"file": str(path), "severity": severity, "message": "m",
              "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}}
    if rule is not None:
        result["rule"] = rule
    return result


def test_count_errors(tmp_path: Path) -> None:
    report = {"generalDiagnostics": [
        diag(tmp_path / "a" / "x.py", "reportArgumentType"),
        diag(tmp_path / "a" / "x.py", "reportArgumentType"),
        diag(tmp_path / "a" / "x.py", "reportCallIssue"),
        diag(tmp_path / "y.py", None),
        diag(tmp_path / "y.py", "reportPossiblyUnbound", severity="warning"),
    ]}
    assert cp.count_errors(report, tmp_path) == {
        "a/x.py": {"reportArgumentType": 2, "reportCallIssue": 1},
        "y.py": {"unknown": 1},
    }


def test_compare() -> None:
    baseline = {"a.py": {"r1": 2, "r2": 1}, "gone.py": {"r1": 1}}
    counts = {"a.py": {"r1": 3}, "new.py": {"r1": 1}}
    new, lower = cp.compare(counts, baseline)
    assert new == ["a.py: 3 x r1 (baseline 2)", "new.py: 1 x r1 (baseline 0)"]
    assert lower == ["a.py: 0 x r2 (baseline 1)", "gone.py: 0 x r1 (baseline 1)"]


def test_compare_equal() -> None:
    assert cp.compare({"a.py": {"r": 1}}, {"a.py": {"r": 1}}) == ([], [])
