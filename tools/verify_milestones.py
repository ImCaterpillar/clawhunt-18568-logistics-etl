#!/usr/bin/env python3
"""Validate milestone DAG (acyclic, topological order) and execute checkpoint checks."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_dag(path: Path) -> tuple[list[dict], dict[str, list[str]], list[str]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    ms = doc["milestones"]
    ids = [m["id"] for m in ms]
    if len(ids) != len(set(ids)):
        raise SystemExit("Duplicate milestone ids")
    deps = {m["id"]: list(m.get("depends_on", [])) for m in ms}
    for mid, ds in deps.items():
        for d in ds:
            if d not in deps:
                raise SystemExit(f"Unknown dependency {d} in {mid}")
            if d == mid:
                raise SystemExit(f"Self loop at {mid}")
    # Kahn's algorithm for cycle check + topological order
    indeg = {k: 0 for k in deps}
    children: dict[str, list[str]] = {k: [] for k in deps}
    for k, ds in deps.items():
        for d in ds:
            indeg[k] += 1
            children[d].append(k)
    queue = sorted([k for k, v in indeg.items() if v == 0])
    topo: list[str] = []
    while queue:
        n = queue.pop(0)
        topo.append(n)
        for c in sorted(children[n]):
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
        queue.sort()
    if len(topo) != len(deps):
        raise SystemExit(f"Cycle detected in milestone DAG: processed {len(topo)}/{len(deps)}")
    return ms, deps, topo


def run_checkpoints(workspace: Path, milestones: list[dict]) -> list[dict]:
    records = []
    for m in milestones:
        cp = m["checkpoint"]
        t0 = time.perf_counter()
        started = datetime.now(timezone.utc).isoformat()
        cmd = [sys.executable, "-m", "pytest", str(ROOT / "tests" / "test_outputs.py"),
               "-p", "no:cacheprovider", "-q", "-k", cp["test_filter"]]
        env = dict(os.environ, WORKSPACE=str(workspace), PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
        elapsed = time.perf_counter() - t0
        finished = datetime.now(timezone.utc).isoformat()
        steps_est = cp.get("estimated_steps", 8)
        rec = {
            "milestone_id": m["id"],
            "checkpoint_id": cp["id"],
            "definition": cp["definition"],
            "command": " ".join(cmd),
            "started_at": started,
            "finished_at": finished,
            "wait_duration_sec": round(elapsed, 4),
            "wall_time_sec": round(elapsed, 4),
            "exit_code": proc.returncode,
            "passed": proc.returncode == 0,
            "step_cost": {"steps_executed": steps_est, "estimated_tokens": cp.get("estimated_tokens", 2500)},
            "stdout_tail": proc.stdout[-600:].strip(),
        }
        records.append(rec)
        print(f"[{m['id']}] checkpoint {cp['id']} passed={rec['passed']} ({elapsed:.2f}s)")
    return records


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--milestones", default=str(ROOT / "milestones.json"))
    ap.add_argument("--workspace", default=None, help="If set, run checkpoint tests against this candidate workspace")
    ap.add_argument("--output", default=None)
    args = ap.parse_args()
    ms, deps, topo = load_dag(Path(args.milestones))
    print(f"DAG valid (acyclic, {len(ms)} nodes). Topological order: {' -> '.join(topo)}")
    out: dict = {
        "dag_acyclic": True,
        "milestone_count": len(ms),
        "topological_order": topo,
        "edges": {k: v for k, v in deps.items()},
        "validated_at": datetime.now(timezone.utc).isoformat(),
    }
    if args.workspace:
        recs = run_checkpoints(Path(args.workspace).resolve(), ms)
        out["checkpoints"] = recs
        out["all_checkpoints_passed"] = all(r["passed"] for r in recs)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if out.get("all_checkpoints_passed", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
