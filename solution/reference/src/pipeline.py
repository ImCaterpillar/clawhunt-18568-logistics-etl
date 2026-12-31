"""Refactored staged logistics dispatch pipeline.

Public contract (see instruction.md):
  Pipeline(config)
  .process(events: list[dict]) -> None
  .snapshot() -> dict            # JSON-serializable checkpoint
  .restore(snapshot: dict) -> None
  .result() -> dict              # deterministic dispatch summary

CLI:
  python -m src.pipeline --events events.jsonl --output out.json \
      [--checkpoint-dir DIR --stop-after N --resume-from CKPT.json]
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any

EVENT_TYPES = {"assign", "cancel_wave", "reroute", "dispatch"}


class Pipeline:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.delay = int(config.get("watermark_delay", 60))
        self.seen: set[str] = set()
        self.accepted: list[dict[str, Any]] = []
        self.max_event_time = 0
        self.late_count = 0
        self.max_time_recomputed = 0

    # ------------------------------------------------------------------ ingest
    def process(self, events: list[dict[str, Any]]) -> None:
        for ev in events:
            eid = ev["event_id"]
            if eid in self.seen:
                continue
            self.seen.add(eid)
            et = int(ev["event_time"])
            watermark = self.max_event_time - self.delay
            if et < watermark:
                self.late_count += 1
            if et > self.max_event_time:
                self.max_event_time = et
            self.accepted.append(ev)

    # ------------------------------------------------------------------ state
    def _derive(self) -> dict[str, Any]:
        waves_cfg = {w["wave_id"]: w for w in self.config["waves"]}
        vehicles = self.config["vehicles"]
        route_quota = self.config.get("route_quota", {})
        # Event-time reordering with deterministic tie-break by arrival index
        ordered = sorted(enumerate(self.accepted), key=lambda x: (int(x[1]["event_time"]), x[0]))

        active: dict[str, dict[str, Any]] = {}
        for wid, w in waves_cfg.items():
            active[wid] = {
                "wave_id": wid,
                "vehicle_id": w["vehicle_id"],
                "route_id": w["route_id"],
                "hub_id": w["hub_id"],
                "depends_on": list(w.get("depends_on", [])),
                "cancelled": False,
                "waybills": {},
                "ready_since": None,
                "dispatched": False,
                "dispatch_time": None,
            }
        waybill_to_wave: dict[str, str] = {}

        def try_dispatch_all() -> None:
            changed = True
            while changed:
                changed = False
                ready = [
                    s for s in active.values()
                    if s["ready_since"] is not None and not s["dispatched"] and not s["cancelled"]
                ]
                ready.sort(key=lambda s: (s["ready_since"], s["wave_id"]))
                for s in ready:
                    wid = s["wave_id"]
                    if any(not active[d]["dispatched"] for d in s["depends_on"]):
                        continue
                    cap = vehicles[s["vehicle_id"]]["capacity"]
                    total_w = sum(s["waybills"].values())
                    if total_w > cap:
                        continue
                    used = sum(
                        sum(o["waybills"].values())
                        for o in active.values()
                        if o["dispatched"] and o["route_id"] == s["route_id"]
                    )
                    if route_quota and s["route_id"] in route_quota:
                        if used + total_w > route_quota[s["route_id"]]:
                            continue
                    s["dispatched"] = True
                    s["dispatch_time"] = s["ready_since"]
                    changed = True

        for _, ev in ordered:
            t = ev["type"]
            if t not in EVENT_TYPES:
                continue
            wid = ev["wave_id"]
            if wid not in active:
                continue
            s = active[wid]
            if t == "dispatch":
                if not s["dispatched"] and not s["cancelled"]:
                    if s["ready_since"] is None:
                        s["ready_since"] = int(ev["event_time"])
                    try_dispatch_all()
                continue
            # Sealed after dispatch: immutable
            if s["dispatched"]:
                continue
            if t == "assign":
                wb = ev["waybill_id"]
                wgt = int(ev["weight"])
                # Waybill can only belong to one active wave at a time
                prev = waybill_to_wave.get(wb)
                if prev is not None and prev != wid and not active[prev]["dispatched"]:
                    active[prev]["waybills"].pop(wb, None)
                s["waybills"][wb] = wgt
                waybill_to_wave[wb] = wid
            elif t == "cancel_wave":
                s["cancelled"] = True
                s["ready_since"] = None
                for wb in list(s["waybills"]):
                    if waybill_to_wave.get(wb) == wid:
                        del waybill_to_wave[wb]
                s["waybills"].clear()
            elif t == "reroute":
                new_route = ev["new_route_id"]
                s["route_id"] = new_route

        try_dispatch_all()
        dispatched = []
        route_used: dict[str, int] = {}
        veh_load: dict[str, int] = {}
        for wid in sorted(active):
            s = active[wid]
            if s["dispatched"]:
                tw = sum(s["waybills"].values())
                dispatched.append({
                    "wave_id": wid,
                    "vehicle_id": s["vehicle_id"],
                    "route_id": s["route_id"],
                    "hub_id": s["hub_id"],
                    "waybills": sorted(s["waybills"]),
                    "total_weight": tw,
                    "dispatch_time": s["dispatch_time"],
                })
                route_used[s["route_id"]] = route_used.get(s["route_id"], 0) + tw
                veh_load[s["vehicle_id"]] = veh_load.get(s["vehicle_id"], 0) + tw
        pending = sorted(w for w, s in active.items() if not s["dispatched"])
        return {
            "applied_event_count": len(self.accepted),
            "late_event_count": self.late_count,
            "dispatched_waves": dispatched,
            "pending_wave_ids": pending,
            "route_quota_used": route_used,
            "vehicle_load": veh_load,
        }

    def result(self) -> dict[str, Any]:
        return self._derive()

    # ------------------------------------------------------------ checkpoint
    def snapshot(self) -> dict[str, Any]:
        return {
            "version": 1,
            "seen": sorted(self.seen),
            "accepted": list(self.accepted),
            "max_event_time": self.max_event_time,
            "late_count": self.late_count,
        }

    def restore(self, snapshot: dict[str, Any]) -> None:
        self.seen = set(snapshot["seen"])
        self.accepted = list(snapshot["accepted"])
        self.max_event_time = int(snapshot["max_event_time"])
        self.late_count = int(snapshot["late_count"])


def run_cli(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--config", default=None)
    ap.add_argument("--checkpoint-dir", default=None)
    ap.add_argument("--stop-after", type=int, default=None)
    ap.add_argument("--resume-from", default=None)
    ap.add_argument("--resume-after", type=int, default=None)
    args = ap.parse_args(argv)

    config = None
    if args.config:
        config = json.loads(open(args.config, encoding="utf-8").read())
    events = []
    with open(args.events, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                obj = json.loads(line)
                if "config" in obj and "event_id" not in obj:
                    config = obj["config"]
                else:
                    events.append(obj)
    if config is None:
        raise SystemExit("config missing: pass --config or embed first-line config record")

    p = Pipeline(config)
    if args.resume_from:
        p.restore(json.loads(open(args.resume_from, encoding="utf-8").read()))
        start = int(args.resume_after or 0)
        p.process(events[start:])
    elif args.stop_after is not None:
        p.process(events[: args.stop_after])
        if args.checkpoint_dir:
            os.makedirs(args.checkpoint_dir, exist_ok=True)
            with open(os.path.join(args.checkpoint_dir, "ckpt.json"), "w", encoding="utf-8") as f:
                json.dump(p.snapshot(), f)
            with open(os.path.join(args.checkpoint_dir, "cursor.txt"), "w", encoding="utf-8") as f:
                f.write(str(args.stop_after))
        # Do NOT write final output on partial crash stop; write partial marker
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump({"partial": True, "consumed": args.stop_after}, f)
        return 0
    else:
        p.process(events)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(p.result(), f, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
