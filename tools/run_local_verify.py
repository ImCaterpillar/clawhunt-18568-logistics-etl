#!/usr/bin/env python3
"""Windows-native (no Docker/WSL) end-to-end local verification.

(a) Copy environment/workspace into a clean temp dir, run pytest -> expect non-zero.
(b) Apply solution/reference/src into a fresh clean workspace (solve.sh logic), run
    pytest -> expect 100% pass.
(c) Run milestone DAG + checkpoint verification on the reference workspace.

Writes real logs under evidence/ and summary JSON under verification/.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_pytest(workspace: Path) -> tuple[int, str, float]:
    env = dict(os.environ, WORKSPACE=str(workspace), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, "-m", "pytest", str(ROOT / "tests" / "test_outputs.py"),
         "-p", "no:cacheprovider", "-q"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
    return p.returncode, out, time.perf_counter() - t0


def apply_reference(dst: Path) -> None:
    src_target = dst / "src"
    if src_target.exists():
        shutil.rmtree(src_target)
    shutil.copytree(ROOT / "solution" / "reference" / "src", src_target)
    for pc in src_target.rglob("__pycache__"):
        shutil.rmtree(pc)


def main() -> int:
    evidence = ROOT / "evidence"
    evidence.mkdir(exist_ok=True)
    (ROOT / "verification").mkdir(exist_ok=True)
    report: dict = {"started_at": datetime.now(timezone.utc).isoformat(), "platform": sys.platform}

    with tempfile.TemporaryDirectory(prefix="lv18568_") as td:
        empty_ws = Path(td) / "empty_ws"
        ref_ws = Path(td) / "ref_ws"
        shutil.copytree(ROOT / "environment" / "workspace", empty_ws)
        shutil.copytree(ROOT / "environment" / "workspace", ref_ws)

        rc_empty, out_empty, t_empty = run_pytest(empty_ws)
        (evidence / "initial_unmodified_pytest.log").write_text(
            f"$ pytest tests/test_outputs.py -q  (WORKSPACE={empty_ws}, unmodified legacy)\n"
            f"exit_code={rc_empty}\n\n{out_empty}", encoding="utf-8")
        report["empty_submission"] = {"exit_code": rc_empty, "passed_clean": rc_empty != 0,
                                     "duration_sec": round(t_empty, 3), "summary_tail": out_empty.strip().splitlines()[-1]}

        apply_reference(ref_ws)
        rc_ref, out_ref, t_ref = run_pytest(ref_ws)
        (evidence / "reference_solution_pytest.log").write_text(
            f"$ solve.sh equivalent (copy solution/reference/src -> src)\n"
            f"$ pytest tests/test_outputs.py -q  (WORKSPACE={ref_ws})\nexit_code={rc_ref}\n\n{out_ref}",
            encoding="utf-8")
        report["reference_solution"] = {"exit_code": rc_ref, "all_passed": rc_ref == 0,
                                        "duration_sec": round(t_ref, 3), "summary_tail": out_ref.strip().splitlines()[-1]}

        # Milestone DAG + checkpoint verification on reference
        m_out = ROOT / "verification" / "milestone_verification.json"
        mp = subprocess.run([sys.executable, str(ROOT / "tools" / "verify_milestones.py"),
                             "--workspace", str(ref_ws), "--output", str(m_out)],
                            capture_output=True, text=True)
        report["milestones_exit_code"] = mp.returncode
        report["milestones_stdout"] = mp.stdout.strip()
        mdoc = json.loads(m_out.read_text(encoding="utf-8")) if m_out.exists() else {}

    report["overall_passed"] = (
        report["empty_submission"]["passed_clean"]
        and report["reference_solution"]["all_passed"]
        and report["milestones_exit_code"] == 0
        and bool(mdoc.get("all_checkpoints_passed"))
    )
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    (ROOT / "verification" / "local_verify.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_log = (
        f"[AC2] Initial unmodified workspace pytest exit_code={report['empty_submission']['exit_code']} "
        f"(non-zero expected) | {report['empty_submission']['summary_tail']}\n"
        f"[AC2] Reference solution pytest exit_code={report['reference_solution']['exit_code']} "
        f"(0 expected) | {report['reference_solution']['summary_tail']}\n"
        f"[AC4] Milestone DAG & all 5 checkpoints exit_code={report['milestones_exit_code']} "
        f"topo={mdoc.get('topological_order')}\n"
        f"OVERALL_PASSED={report['overall_passed']}\n"
    )
    (evidence / "local_verify.log").write_text(summary_log, encoding="utf-8")
    print(summary_log)
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
