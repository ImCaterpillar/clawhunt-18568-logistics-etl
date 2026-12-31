"""Grading test suite for logistics dispatch pipeline refactoring."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from generator import generate_case  # noqa: E402
from oracle import expected_result  # noqa: E402

WORKSPACE = Path(os.environ.get("WORKSPACE", os.getcwd())).resolve()
sys.path.insert(0, str(WORKSPACE))


def _load_pipeline_cls():
    if not (WORKSPACE / "src" / "pipeline.py").exists():
        pytest.fail(f"Candidate module missing: {WORKSPACE / 'src' / 'pipeline.py'}")
    from src.pipeline import Pipeline  # noqa: WPS433
    return Pipeline


def _run(cfg, events):
    Pipeline = _load_pipeline_cls()
    p = Pipeline(cfg)
    p.process(events)
    return p.result()


# --------------------------------------------------------------------- AC/exact
@pytest.mark.parametrize("seed", [11, 2027, 987654])
def test_exact_match_hidden_seeds(seed):
    cfg, evs = generate_case(seed=seed, num_events=4000, num_waves=45)
    got = _run(cfg, evs)
    exp = expected_result(cfg, evs)
    assert got == exp


def test_input_sensitivity_no_hardcoded_output():
    cfg, evs = generate_case(seed=777, num_events=1500, num_waves=25)
    r1 = _run(cfg, evs)
    cfg2, evs2 = generate_case(seed=778, num_events=1500, num_waves=25)
    r2 = _run(cfg2, evs2)
    assert r1 != r2
    assert r2 == expected_result(cfg2, evs2)


# ----------------------------------------------------------- idempotency / dedup
def test_duplicate_and_replay_idempotency():
    cfg, evs = generate_case(seed=33, num_events=3000, num_waves=30, dup_rate=0.3)
    p = _load_pipeline_cls()(cfg)
    p.process(evs[:1200])
    p.process(evs[:1200])  # replay exact same prefix
    p.process(evs)
    p.process(evs)  # full replay again
    assert p.result() == expected_result(cfg, evs)


# --------------------------------------------------------------- out-of-order
def test_out_of_order_invariance_and_late_events():
    cfg, evs = generate_case(seed=55, num_events=2500, num_waves=35, late_rate=0.0)
    # Make all event_times distinct so permutation strictly changes only arrival order
    for i, ev in enumerate(evs):
        ev["event_time"] = 1_700_000_000 + i * 10
    # Inject genuine late arrivals: move some early events near the end of the stream
    rng = random.Random(5)
    tail_extra = [dict(evs[i], event_id=f"LATE{i}") for i in range(0, 200, 4)]
    for e in tail_extra:
        e["event_time"] += 25  # slightly after window start but far behind current max
    shuffled = list(evs) + tail_extra
    rng.shuffle(shuffled)
    got = _run(cfg, shuffled)
    exp = expected_result(cfg, shuffled)
    assert got == exp
    assert got["late_event_count"] > 0

    # Without ties, sorting stream by event_time must yield identical dispatch decisions
    sorted_stream = sorted(evs, key=lambda e: e["event_time"])
    g_sorted = _run(cfg, sorted_stream)["dispatched_waves"]
    g_unsorted = _run(cfg, evs)["dispatched_waves"]
    assert g_sorted == g_unsorted


# ------------------------------------------------------------- capacity/quota/DAG
def test_capacity_route_quota_and_dag_constraints():
    cfg, evs = generate_case(seed=909, num_events=8000, num_waves=60)
    out = _run(cfg, evs)
    deps = {w["wave_id"]: w.get("depends_on", []) for w in cfg["waves"]}
    assert out == expected_result(cfg, evs)
    done_ids = {d["wave_id"] for d in out["dispatched_waves"]}
    for d in out["dispatched_waves"]:
        cap = cfg["vehicles"][d["vehicle_id"]]["capacity"]
        assert d["total_weight"] <= cap, f"Vehicle {d['vehicle_id']} over capacity"
        for dep in deps[d["wave_id"]]:
            assert dep in done_ids, f"{d['wave_id']} dispatched before dependency {dep}"
    for route, used in out["route_quota_used"].items():
        if route in cfg["route_quota"]:
            assert used <= cfg["route_quota"][route], f"Route {route} quota exceeded"


def test_tight_capacity_and_route_quota_enforced():
    cfg = {
        "waves": [
            {"wave_id": "A1", "vehicle_id": "T1", "route_id": "Q1", "hub_id": "H0", "depends_on": []},
            {"wave_id": "A2", "vehicle_id": "T3", "route_id": "Q2", "hub_id": "H0", "depends_on": []},
            {"wave_id": "A3", "vehicle_id": "T1", "route_id": "Q1", "hub_id": "H0", "depends_on": []},
            {"wave_id": "B1", "vehicle_id": "T2", "route_id": "Q1", "hub_id": "H0", "depends_on": ["A1"]},
        ],
        "vehicles": {"T1": {"capacity": 200}, "T2": {"capacity": 200}, "T3": {"capacity": 200}},
        "route_quota": {"Q1": 320},
        "watermark_delay": 60,
    }
    evs = [
        {"event_id": "1", "event_time": 100, "type": "assign", "wave_id": "A1", "waybill_id": "w1", "weight": 180},
        {"event_id": "2", "event_time": 101, "type": "dispatch", "wave_id": "A1"},
        {"event_id": "3", "event_time": 102, "type": "assign", "wave_id": "A2", "waybill_id": "w2", "weight": 260},
        {"event_id": "4", "event_time": 103, "type": "dispatch", "wave_id": "A2"},  # A2 exceeds T1 capacity 200
        {"event_id": "5", "event_time": 104, "type": "assign", "wave_id": "A3", "waybill_id": "w3", "weight": 170},
        {"event_id": "6", "event_time": 105, "type": "dispatch", "wave_id": "A3"},  # A3 blocked by route quota 320 (180+170>320)
        {"event_id": "7", "event_time": 106, "type": "assign", "wave_id": "B1", "waybill_id": "w4", "weight": 120},
        {"event_id": "8", "event_time": 107, "type": "dispatch", "wave_id": "B1"},
    ]
    out = _run(cfg, evs)
    assert out == expected_result(cfg, evs)
    ids = {d["wave_id"] for d in out["dispatched_waves"]}
    assert "A1" in ids
    assert "A2" not in ids, "Over-capacity wave A2 must not dispatch"
    assert "A3" not in ids, "Wave exceeding route quota must not dispatch"
    assert "B1" in ids and out["route_quota_used"]["Q1"] == 300  # 180 + 120 <= 320 quota


# ------------------------------------------------------------------ checkpoint
def test_checkpoint_restore_equivalence_and_cli(tmp_path):
    cfg, evs = generate_case(seed=1234, num_events=3000, num_waves=35)
    Pipeline = _load_pipeline_cls()
    p1 = Pipeline(cfg)
    p1.process(evs)
    baseline = p1.result()

    p2 = Pipeline(cfg)
    for cut_a, cut_b in [(0, 777), (777, 1611), (1611, len(evs))]:
        p2.process(evs[cut_a:cut_b])
        snap = json.loads(json.dumps(p2.snapshot()))  # serialize round-trip
        p3 = Pipeline(cfg)
        p3.restore(snap)
        p2 = p3
    p2.process(evs[len(evs):])  # empty tail
    assert p2.result() == baseline

    # Resume on duplicate tail must also be idempotent
    p2.process(evs[1500:1800])
    assert p2.result() == baseline

    # CLI stop/resume parity
    cfg_path = tmp_path / "cfg.json"
    ev_path = tmp_path / "ev.jsonl"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    ev_path.write_text("\n".join(json.dumps(e) for e in evs) + "\n", encoding="utf-8")
    out_full = tmp_path / "full.json"
    out_part = tmp_path / "part.json"
    out_res = tmp_path / "res.json"
    ck_dir = tmp_path / "ck"

    env = dict(os.environ, PYTHONPATH=str(WORKSPACE))
    subprocess.run([sys.executable, "-m", "src.pipeline", "--events", str(ev_path),
                    "--config", str(cfg_path), "--output", str(out_full)],
                   cwd=str(WORKSPACE), env=env, check=True)
    subprocess.run([sys.executable, "-m", "src.pipeline", "--events", str(ev_path),
                    "--config", str(cfg_path), "--output", str(out_part),
                    "--checkpoint-dir", str(ck_dir), "--stop-after", "1500"],
                   cwd=str(WORKSPACE), env=env, check=True)
    ck_file = ck_dir / "ckpt.json"
    assert ck_file.exists()
    subprocess.run([sys.executable, "-m", "src.pipeline", "--events", str(ev_path),
                    "--config", str(cfg_path), "--output", str(out_res),
                    "--resume-from", str(ck_file), "--resume-after", "1500"],
                   cwd=str(WORKSPACE), env=env, check=True)
    assert json.loads(out_res.read_text(encoding="utf-8")) == json.loads(out_full.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ performance
def test_scale_50k_events_performance():
    cfg, evs = generate_case(seed=2025, num_events=50_000, num_waves=120)
    Pipeline = _load_pipeline_cls()
    t0 = time.perf_counter()
    p = Pipeline(cfg)
    p.process(evs)
    out = p.result()
    elapsed = time.perf_counter() - t0
    assert out["applied_event_count"] <= len(evs)
    assert elapsed < 5.0, f"50k events took {elapsed:.2f}s (limit 5.0s)"


# ------------------------------------------------------------- anti-cheat static
def test_candidate_does_not_read_tests_or_reference():
    src_file = WORKSPACE / "src" / "pipeline.py"
    text = src_file.read_text(encoding="utf-8")
    for bad in ("oracle.py", "expected_result", "tests.generator", "tests/oracle"):
        assert bad not in text, f"Suspicious reference to {bad} in candidate code"
