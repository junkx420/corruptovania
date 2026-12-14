"""Runs pyright on apworld/ and compares the errors with the baseline in apworld/pyright-baseline.json.

Errors are counted per file and rule, so moving code around does not break the check. It fails when a
file has more errors of a rule than the baseline allows; fewer is fine (run with --update to record it).
Settings: apworld/pyrightconfig.json. Run from anywhere:

    python apworld/tools/check_pyright.py [--pythonpath <python>] [--update]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

APWORLD = Path(__file__).resolve().parents[1]
BASELINE = APWORLD / "pyright-baseline.json"

Counts = dict[str, dict[str, int]]


def count_errors(report: dict, root: Path) -> Counts:
    """{relative posix path: {rule: number of errors}} of a ``pyright --outputjson`` report."""
    counter: Counter[tuple[str, str]] = Counter()
    for diag in report["generalDiagnostics"]:
        if diag["severity"] != "error":
            continue
        path = Path(diag["file"]).resolve()
        name = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()
        counter[name, diag.get("rule", "unknown")] += 1
    counts: Counts = {}
    for (name, rule), number in sorted(counter.items()):
        counts.setdefault(name, {})[rule] = number
    return counts


def compare(counts: Counts, baseline: Counts) -> tuple[list[str], list[str]]:
    """(new problems, baseline entries that can be lowered)."""
    new, lower = [], []
    for name in sorted(set(counts) | set(baseline)):
        for rule in sorted(set(counts.get(name, {})) | set(baseline.get(name, {}))):
            found, allowed = counts.get(name, {}).get(rule, 0), baseline.get(name, {}).get(rule, 0)
            if found > allowed:
                new.append(f"{name}: {found} x {rule} (baseline {allowed})")
            elif found < allowed:
                lower.append(f"{name}: {found} x {rule} (baseline {allowed})")
    return new, lower


def run_pyright(pythonpath: str | None) -> dict:
    exe = shutil.which("pyright")
    if exe is None:
        raise RuntimeError("pyright is not on PATH (pip install pyright)")
    command = [exe, "--outputjson", "--project", str(APWORLD)]
    if pythonpath:
        command += ["--pythonpath", pythonpath]
    result = subprocess.run(command, check=False, capture_output=True, text=True, encoding="utf-8", cwd=APWORLD)
    if result.returncode not in (0, 1):  # 1 = errors found
        raise RuntimeError(f"pyright failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
    return json.loads(result.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pythonpath", help="Python environment pyright resolves third-party imports with")
    parser.add_argument("--update", action="store_true", help="write the current errors as the new baseline")
    args = parser.parse_args(argv)

    report = run_pyright(args.pythonpath)
    counts = count_errors(report, APWORLD)
    if args.update:
        BASELINE.write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {BASELINE.name}: {sum(sum(r.values()) for r in counts.values())} errors.")
        return 0

    baseline: Counts = json.loads(BASELINE.read_text(encoding="utf-8"))
    new, lower = compare(counts, baseline)
    total = sum(sum(r.values()) for r in counts.values())
    print(f"pyright: {report['summary']['filesAnalyzed']} files, {total} errors "
          f"(baseline {sum(sum(r.values()) for r in baseline.values())}).")
    if lower:
        print("Fewer errors than the baseline (run with --update to lower it):")
        print("".join(f"  {line}\n" for line in lower), end="")
    if new:
        print("New pyright errors:")
        print("".join(f"  {line}\n" for line in new), end="")
        for diag in report["generalDiagnostics"]:
            if diag["severity"] == "error":
                start = diag["range"]["start"]
                print(f"{diag['file']}:{start['line'] + 1}:{start['character'] + 1}: {diag['message']} "
                      f"({diag.get('rule', 'unknown')})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
