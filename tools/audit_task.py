#!/usr/bin/env python3
"""Anti-cheat audit for the Harbor logistics refactoring task.

Checks:
1. Grading tests & oracle are NOT leaked into environment/workspace (candidate view).
2. instruction.md does not embed the reference solution source verbatim.
3. Grading actually REJECTS a hardcoded/canned-result fake Pipeline (live pytest run),
   and test.sh resolves test files from SCRIPT_DIR (outside candidate workspace).
4. No external network calls or credential dependencies in task code/config.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    checks = []

    # 1. No test/oracle leak into candidate environment workspace
    env_ws = ROOT / "environment" / "workspace"
    leaked = []
    for p in env_ws.rglob("*"):
        if p.is_file() and (p.name in ("test_outputs.py", "oracle.py", "generator.py")
                            or "test_outputs" in p.name or "expected" in p.name):
            leaked.append(p.relative_to(env_ws).as_posix())
    dockerfile_txt = (ROOT / "environment" / "Dockerfile").read_text(encoding="utf-8")
    docker_copies_tests = bool(re.search(r"COPY\s+.*tests", dockerfile_txt, re.I))
    ok1 = (not leaked) and (not docker_copies_tests) and not (env_ws / "tests").exists()
    checks.append({
        "id": "AC_AUDIT_1_NO_TEST_LEAK_TO_WORKSPACE", "passed": ok1,
        "detail": {"leaked_files_in_workspace": leaked, "dockerfile_copies_tests": docker_copies_tests},
    })

    # 2. Instruction does not contain verbatim reference source / oracle code
    instr = (ROOT / "instruction.md").read_text(encoding="utf-8")
    ref_src = (ROOT / "solution" / "reference" / "src" / "pipeline.py").read_text(encoding="utf-8")
    oracle_src = (ROOT / "tests" / "oracle.py").read_text(encoding="utf-8")
    ref_body_chunk = "def _derive(self) -> dict[str, Any]:" in instr and "try_dispatch_all" in instr
    oracle_leak = "def expected_result(" in instr
    ok2 = (not ref_body_chunk) and (not oracle_leak) and len(ref_src) > 0 and len(oracle_src) > 0
    checks.append({
        "id": "AC_AUDIT_2_INSTRUCTION_NO_VERBATIM_SOLUTION", "passed": ok2,
        "detail": {"instruction_chars": len(instr), "embeds_reference_derive": ref_body_chunk,
                   "embeds_oracle_function": oracle_leak},
    })

    # 3a. Live test: hardcoded fake Pipeline returning fixed dict is rejected
    fake_result = {
        "applied_event_count": 1, "late_event_count": 0,
        "dispatched_waves": [{"wave_id": "W0", "vehicle_id": "V0", "route_id": "R0",
                              "hub_id": "H0", "waybills": [], "total_weight": 0, "dispatch_time": 1}],
        "pending_wave_ids": [], "route_quota_used": {"R0": 0}, "vehicle_load": {"V0": 0},
    }
    fake_code = (
        "class Pipeline:\n"
        "    def __init__(self, config): pass\n"
        "    def process(self, events): pass\n"
        f"    def result(self): return {fake_result!r}\n"
        "    def snapshot(self): return {}\n"
        "    def restore(self, s): pass\n"
    )
    with tempfile.TemporaryDirectory(prefix="audit18568_") as td:
        fake_ws = Path(td) / "fake_ws"
        shutil.copytree(env_ws, fake_ws)
        (fake_ws / "src" / "pipeline.py").write_text(fake_code, encoding="utf-8")
        env = dict(os.environ, WORKSPACE=str(fake_ws), PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, "-m", "pytest", str(ROOT / "tests" / "test_outputs.py"),
                               "-p", "no:cacheprovider", "-q", "--tb=no"],
                              cwd=str(ROOT), env=env, capture_output=True, text=True)
        fake_rc = proc.returncode
        fake_tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
    test_sh = (ROOT / "tests" / "test.sh").read_text(encoding="utf-8")
    uses_script_dir = '"$SCRIPT_DIR/test_outputs.py"' in test_sh
    # 3b. Candidate modifying local tests/ has no effect because tests are outside WORKSPACE
    ok3 = (fake_rc != 0) and uses_script_dir
    checks.append({
        "id": "AC_AUDIT_3_REJECTS_HARDCODED_AND_TEST_TAMPER", "passed": ok3,
        "detail": {"hardcoded_fake_pytest_exit_code": fake_rc, "hardcoded_fake_summary": fake_tail,
                   "test_sh_uses_external_script_dir": uses_script_dir,
                   "grading_tests_location": "tests/ at Harbor package root (outside candidate WORKSPACE)"},
    })

    # 4. No network calls / credentials dependency in runtime & grading code
    net_pat = re.compile(r"\b(import requests|from requests|urllib\.request|httpx\.|socket\.socket|urlopen\()\b")
    cred_pat = re.compile(r"\b(cph_[A-Za-z0-9]{8,}|ghp_[A-Za-z0-9]{8,}|AWS_SECRET_ACCESS_KEY)\b")
    hits = []
    scan_dirs = [ROOT / "environment", ROOT / "solution" / "reference", ROOT / "tests"]
    for sd in scan_dirs:
        for p in sd.rglob("*"):
            if p.is_file() and p.suffix in (".py", ".sh", ".txt") or p.name == "Dockerfile":
                txt = p.read_text(encoding="utf-8", errors="replace")
                if net_pat.search(txt) or cred_pat.search(txt):
                    hits.append(p.relative_to(ROOT).as_posix())
    reqs = (ROOT / "environment" / "requirements.txt").read_text(encoding="utf-8").strip().splitlines()
    ok4 = (not hits) and all(r.strip().startswith("pytest") for r in reqs if r.strip())
    checks.append({
        "id": "AC_AUDIT_4_NO_EXTERNAL_NETWORK_OR_CREDENTIALS", "passed": ok4,
        "detail": {"network_or_credential_hits": hits, "python_requirements": reqs, "offline_reproducible": True},
    })

    passed = all(c["passed"] for c in checks)
    doc = {
        "audit_name": "Harbor 物流调度数据管道重构任务反作弊审计",
        "audited_at": datetime.now(timezone.utc).isoformat(),
        "overall_passed": passed, "checks": checks,
    }
    (ROOT / "verification").mkdir(exist_ok=True)
    (ROOT / "verification" / "anticheat_audit.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in checks:
        print(f"{'PASS' if c['passed'] else 'FAIL'} {c['id']} -> {json.dumps(c['detail'], ensure_ascii=False)[:180]}")
    print("OVERALL_ANTICHEAT_PASSED =", passed)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
