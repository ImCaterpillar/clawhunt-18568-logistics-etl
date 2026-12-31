"""Deterministic synthetic logistics event generator (no real production data)."""
from __future__ import annotations

import argparse
import json
import random
from typing import Any


def generate_case(seed: int = 42, num_events: int = 3000, num_waves: int = 40,
                  num_hubs: int = 4, num_routes: int = 6, num_vehicles: int = 12,
                  dup_rate: float = 0.12, late_rate: float = 0.15,
                  watermark_delay: int = 120) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rng = random.Random(seed)
    vehicles = {f"V{i:03d}": {"capacity": rng.choice([800, 1000, 1200])} for i in range(num_vehicles)}
    routes = [f"R{i:02d}" for i in range(num_routes)]
    route_quota = {r: rng.choice([3000, 4000, 5000]) for r in routes}
    hubs = [f"H{i:02d}" for i in range(num_hubs)]

    waves = []
    for i in range(num_waves):
        deps = []
        if i > 0 and rng.random() < 0.35:
            deps.append(f"W{rng.randrange(i):03d}")
        waves.append({
            "wave_id": f"W{i:03d}",
            "vehicle_id": f"V{i % num_vehicles:03d}",
            "route_id": rng.choice(routes),
            "hub_id": rng.choice(hubs),
            "depends_on": deps,
        })
    config = {
        "waves": waves,
        "vehicles": vehicles,
        "routes": routes,
        "route_quota": route_quota,
        "watermark_delay": watermark_delay,
        "seed": seed,
    }

    events: list[dict[str, Any]] = []
    base_time = 1_700_000_000
    waybill_seq = 0
    for i in range(num_waves * 4):
        wid = f"W{i % num_waves:03d}"
        waybill_seq += 1
        events.append({
            "event_id": f"E{len(events):07d}",
            "event_time": base_time + i * 5 + rng.randint(0, 20),
            "type": "assign",
            "wave_id": wid,
            "waybill_id": f"WB{waybill_seq:07d}",
            "weight": rng.randint(10, 90),
        })

    # Remaining events: assigns, cancels, reroutes, dispatches, duplicates, out-of-order
    while len(events) < num_events:
        wid = f"W{rng.randrange(num_waves):03d}"
        kind = rng.choices(["assign", "reroute", "cancel_wave", "dispatch"], weights=[50, 15, 10, 25])[0]
        et = base_time + len(events) * 3 + rng.randint(-180 if rng.random() < late_rate else -5, 90)
        ev: dict[str, Any] = {
            "event_id": f"E{len(events):07d}",
            "event_time": max(base_time, et),
            "type": kind,
            "wave_id": wid,
        }
        if kind == "assign":
            waybill_seq += 1
            ev["waybill_id"] = f"WB{waybill_seq:07d}"
            ev["weight"] = rng.randint(10, 90)
        elif kind == "reroute":
            ev["new_route_id"] = rng.choice(routes)
        events.append(ev)
        if rng.random() < dup_rate and events:
            dup = dict(rng.choice(events[-25:]))
            events.append(dup)

    # Shuffle locally in windows to simulate out-of-order arrival while keeping causal spread
    window = 200
    for s in range(0, len(events), window):
        chunk = events[s:s + window]
        rng.shuffle(chunk)
        events[s:s + window] = chunk
    return config, events[:num_events]


def write_case(config: dict[str, Any], events: list[dict[str, Any]], prefix: str) -> None:
    with open(prefix + ".config.json", "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    with open(prefix + ".jsonl", "w", encoding="utf-8") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--num-events", type=int, default=3000)
    ap.add_argument("--out-prefix", required=True)
    args = ap.parse_args()
    cfg, evs = generate_case(args.seed, args.num_events)
    write_case(cfg, evs, args.out_prefix)
