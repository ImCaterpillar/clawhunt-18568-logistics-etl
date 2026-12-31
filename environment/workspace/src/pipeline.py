"""Legacy monolithic dispatch pipeline (contains coupled engineering defects).

Refactor this module into a staged, idempotent pipeline per instruction.md while
preserving the public interface: Pipeline(config), process, snapshot, restore,
result, and the python -m src.pipeline CLI.
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any


class Pipeline:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.delay = int(config.get("watermark_delay", 60))
        self.events: list[dict[str, Any]] = []
        self.max_event_time = 0
        self.late_count = 0

    def process(self, events: list[dict[str, Any]]) -> None:
        # DEFECT 1: no event_id deduplication; duplicates corrupt assignments/weights
        for ev in events:
            self.events.append(ev)
            if int(ev["event_time"]) > self.max_event_time:
                self.max_event_time = int(ev["event_time"])
            # DEFECT 2: watermark computed after updating max, never flags late correctly
            if int(ev["event_time"]) < self.max_event_time - self.delay:
                self.late_count += 1

    def _derive(self) -> dict[str, Any]:
        waves = {w["wave_id"]: w for w in self.config["waves"]}
        vehicles = self.config["vehicles"]
        # DEFECT 3: replays in arrival order instead of event_time order
        waybills: dict[str, dict[str, int]] = {wid: {} for wid in waves}
        cancelled: set[str] = set()
        ready: dict[str, int] = {}
        dispatched: dict[str, dict[str, Any]] = {}
        route_used: dict[str, int] = {}

        for ev in self.events:  # arrival-order mutable state machine, no sealing
            wid = ev["wave_id"]
            if wid not in waves:
                continue
            t = ev["type"]
            if t == "cancel_wave":
                cancelled.add(wid)
                waybills[wid].clear()
            elif t == "reroute" and wid not in dispatched:
                waves[wid]["route_id"] = ev["new_route_id"]  # mutates config!
            elif t == "assign" and wid not in cancelled:
                waybills[wid][ev["waybill_id"]] = int(ev["weight"])
            elif t == "dispatch" and wid not in cancelled:
                ready.setdefault(wid, int(ev["event_time"]))
            # DEFECT 4: dispatches immediately in arrival order, ignoring DAG deps and route quota
            if wid in ready and wid not in dispatched:
                tw = sum(waybills[wid].values())
                if tw <= vehicles[waves[wid]["vehicle_id"]]["capacity"]:
                    r = waves[wid]["route_id"]
                    dispatched[wid] = {
                        "wave_id": wid,
                        "vehicle_id": waves[wid]["vehicle_id"],
                        "route_id": r,
                        "hub_id": waves[wid]["hub_id"],
                        "waybills": sorted(waybills[wid]),
                        "total_weight": tw,
                        "dispatch_time": ready[wid],
                    }
                    route_used[r] = route_used.get(r, 0) + tw

        # DEFECT 5: re-derives dispatched list after late mutations (inconsistent snapshot)
        out = []
        for wid in sorted(dispatched):
            d = dispatched[wid]
            d["total_weight"] = sum(waybills[wid].values())  # post-dispatch mutation leak
            d["waybills"] = sorted(waybills[wid])
            out.append(d)
        veh_load: dict[str, int] = {}
        for d in out:
            veh_load[d["vehicle_id"]] = veh_load.get(d["vehicle_id"], 0) + d["total_weight"]
        return {
            "applied_event_count": len(self.events),
            "late_event_count": self.late_count,
            "dispatched_waves": out,
            "pending_wave_ids": sorted(w for w in waves if w not in dispatched),
            "route_quota_used": route_used,
            "vehicle_load": veh_load,
        }

    def result(self) -> dict[str, Any]:
        return self._derive()

    def snapshot(self) -> dict[str, Any]:
        # DEFECT 6: checkpoint omits dedup/watermark bookkeeping and is lossy
        return {"version": 1, "events": self.events[-50:]}

    def restore(self, snapshot: dict[str, Any]) -> None:
        self.events = list(snapshot["events"])
        self.max_event_time = 0
        self.late_count = 0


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
    config = json.loads(open(args.config, encoding="utf-8").read()) if args.config else None
    events = []
    with open(args.events, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                obj = json.loads(line)
                if "config" in obj and "event_id" not in obj:
                    config = obj["config"]
                else:
                    events.append(obj)
    p = Pipeline(config)
    if args.resume_from:
        p.restore(json.loads(open(args.resume_from, encoding="utf-8").read()))
        p.process(events[int(args.resume_after or 0):])
    elif args.stop_after is not None:
        p.process(events[: args.stop_after])
        if args.checkpoint_dir:
            os.makedirs(args.checkpoint_dir, exist_ok=True)
            with open(os.path.join(args.checkpoint_dir, "ckpt.json"), "w", encoding="utf-8") as f:
                json.dump(p.snapshot(), f)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump({"partial": True}, f)
        return 0
    else:
        p.process(events)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(p.result(), f, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())
