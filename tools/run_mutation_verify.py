#!/usr/bin/env python3
"""Inject >=5 representative mutants into copies of the reference and verify rejection."""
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
REF_FILE = ROOT / "solution" / "reference" / "src" / "pipeline.py"

MUTANTS = [
    {"id": "MUT-01", "name": "dedup-disabled", "description": "关闭 event_id 幂等去重（重复事件重复计入）",
     "old": "if eid in self.seen:", "new": "if False:"},
    {"id": "MUT-02", "name": "arrival-order-replay", "description": "事件推导退化为按到达顺序而非 event_time 排序",
     "old": "key=lambda x: (int(x[1][\"event_time\"]), x[0])", "new": "key=lambda x: x[0]"},
    {"id": "MUT-03", "name": "watermark-late-disabled", "description": "迟到事件水线判定恒为 False（late_event_count 失效）",
     "old": "if et < watermark:", "new": "if False:"},
    {"id": "MUT-04", "name": "vehicle-capacity-bypass", "description": "绕过车辆装载容量上限检查",
     "old": "if total_w > cap:\n                        continue", "new": "if False:\n                        continue"},
    {"id": "MUT-05", "name": "route-quota-bypass", "description": "绕过线路配额上限检查",
     "old": "if used + total_w > route_quota[s[\"route_id\"]]:", "new": "if False:"},
    {"id": "MUT-06", "name": "dag-dependency-bypass", "description": "忽略波次 depends_on 前置依赖门禁",
     "old": "if any(not active[d][\"dispatched\"] for d in s[\"depends_on\"]):", "new": "if False:"},
    {"id": "MUT-07", "name": "checkpoint-loses-dedup-set", "description": "checkpoint 恢复时清空去重集合导致重放重复摄入",
     "old": "self.seen = set(snapshot[\"seen\"])", "new": "self.seen = set()"},
    {"id": "MUT-08", "name": "ready-time-overwritten", "description": "重复 dispatch 事件覆盖首次就绪时间 ready_since",
     "old": "if s[\"ready_since\"] is None:", "new": "if True:"},
]


def main() -> int:
    base = REF_FILE.read_text(encoding="utf-8")
    records = []
    with tempfile.TemporaryDirectory(prefix="mut18568_") as td:
        for m in MUTANTS:
            if base.count(m["old"]) != 1:
                raise SystemExit(f"Mutant anchor not unique/found: {m['id']} count={base.count(m['old'])}")
            mut_src = base.replace(m["old"], m["new"], 1)
            ws = Path(td) / m["id"]
            shutil.copytree(ROOT / "environment" / "workspace", ws)
            shutil.rmtree(ws / "src")
            shutil.copytree(ROOT / "solution" / "reference" / "src", ws / "src")
            (ws / "src" / "pipeline.py").write_text(mut_src, encoding="utf-8")
            for pc in (ws / "src").rglob("__pycache__"):
                shutil.rmtree(pc)

            env = dict(os.environ, WORKSPACE=str(ws), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
            t0 = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", str(ROOT / "tests" / "test_outputs.py"),
                 "-p", "no:cacheprovider", "-q", "--tb=line"],
                cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            dur = time.perf_counter() - t0
            out = (proc.stdout or "") + (proc.stderr or "")
            failed_lines = [ln for ln in out.splitlines() if ln.startswith("FAILED ")]
            rejected = proc.returncode != 0
            rec = {
                "mutant_id": m["id"], "name": m["name"], "description": m["description"],
                "file_mutated": "src/pipeline.py",
                "original_snippet": m["old"], "mutated_snippet": m["new"],
                "pytest_exit_code": proc.returncode, "rejected": rejected,
                "duration_sec": round(dur, 3), "failed_test_count": len(failed_lines),
                "failed_tests_sample": failed_lines[:4],
                "summary_line": out.strip().splitlines()[-1] if out.strip() else "",
                "executed_at": datetime.now(timezone.utc).isoformat(),
            }
            records.append(rec)
            print(f"{rec['mutant_id']} rejected={rejected} exit={rec['pytest_exit_code']} ({rec['summary_line']})")

    killed = sum(1 for r in records if r["rejected"])
    doc = {
        "total_mutants": len(records), "killed_mutants": killed,
        "mutation_score": killed / len(records), "all_rejected": killed == len(records),
        "generated_at": datetime.now(timezone.utc).isoformat(), "mutants": records,
    }
    vdir = ROOT / "verification"
    vdir.mkdir(exist_ok=True)
    (vdir / "mutation_report.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# 变异测试报告（Mutation Testing Report）", "",
          f"- 变异体总数：{len(records)}；被测试套件拒绝（杀死）：{killed}；变异得分：{doc['mutation_score']:.2%}",
          f"- 生成时间：{doc['generated_at']}", "",
          "| 编号 | 变异体 | 业务缺陷描述 | pytest 退出码 | 失败测试数 | 是否拒绝 | 典型失败项 |",
          "|---|---|---|---|---|---|---|"]
    for r in records:
        sample = (r["failed_tests_sample"][0].split(" - ")[0].replace("FAILED ", "") if r["failed_tests_sample"] else "N/A")
        md.append(f"| {r['mutant_id']} | `{r['name']}` | {r['description']} | {r['pytest_exit_code']} | {r['failed_test_count']} | {'是' if r['rejected'] else '否'} | `{sample}` |")
    md += ["", "每个变异体均在独立临时工作区中仅修改 `src/pipeline.py` 的指定片段后运行完整 `tests/test_outputs.py`，退出码非 0 证明判分测试能捕获该缺陷。"]
    (vdir / "mutation_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return 0 if doc["all_rejected"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
