"""Independent batch oracle for dispatch semantics (lives ONLY in tests/)."""
from __future__ import annotations

from collections import defaultdict
from typing import Any


def expected_result(config: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    delay = int(config.get("watermark_delay", 60))
    seen: set[str] = set()
    unique: list[tuple[int, dict[str, Any]]] = []  # (arrival_seq, ev)
    max_et = 0
    late = 0
    for seq, ev in enumerate(events):
        if ev["event_id"] in seen:
            continue
        seen.add(ev["event_id"])
        et = int(ev["event_time"])
        if et < max_et - delay:
            late += 1
        if et > max_et:
            max_et = et
        unique.append((seq, ev))

    # Timestamp-ordered log (arrival sequence breaks ties)
    ordered = [ev for _, ev in sorted(unique, key=lambda item: (int(item[1]["event_time"]), item[0]))]

    state: dict[str, dict[str, Any]] = {}
    for w in config["waves"]:
        state[w["wave_id"]] = {
            "cfg": w,
            "route": w["route_id"],
            "loads": {},
            "ready_at": None,
            "done": False,
            "cancelled": False,
            "done_at": None,
        }
    routes = list(config.get("route_quota", {}).keys())
    route_quota = config.get("route_quota", {})

    def sweep() -> None:
        while True:
            candidates = sorted(
                [k for k, s in state.items() if s["ready_at"] is not None and not s["done"] and not s["cancelled"]],
                key=lambda k: (state[k]["ready_at"], k),
            )
            progressed = False
            for wid in candidates:
                s = state[wid]
                if s["done"]:
                    continue
                if any(not state[d]["done"] for d in s["cfg"].get("depends_on", [])):
                    continue
                wt = sum(s["loads"].values())
                if wt > config["vehicles"][s["cfg"]["vehicle_id"]]["capacity"]:
                    continue
                used_r = sum(
                    sum(o["loads"].values()) for o in state.values()
                    if o["done"] and o["route"] == s["route"]
                )
                if s["route"] in route_quota and used_r + wt > route_quota[s["route"]]:
                    continue
                s["done"] = True
                s["done_at"] = s["ready_at"]
                progressed = True
            if not progressed:
                break

    for ev in ordered:
        wid = ev["wave_id"]
        if wid not in state:
            continue
        s = state[wid]
        kind = ev["type"]
        if kind == "dispatch":
            if not s["done"] and not s["cancelled"]:
                if s["ready_at"] is None:
                    s["ready_at"] = int(ev["event_time"])
                sweep()
            continue
        if s["done"]:
            continue
        if kind == "assign":
            wb = ev["waybill_id"]
            for other in state.values():
                if other is not s and not other["done"]:
                    other["loads"].pop(wb, None)
            s["loads"][wb] = int(ev["weight"])
        elif kind == "cancel_wave":
            s["cancelled"] = True
            s["ready_at"] = None
            s["loads"] = {}
        elif kind == "reroute":
            s["route"] = ev["new_route_id"]

    sweep()

    out_waves = []
    route_tot: dict[str, int] = defaultdict(int)
    veh_tot: dict[str, int] = defaultdict(int)
    for wid in sorted(state):
        s = state[wid]
        if s["done"]:
            wt = sum(s["loads"].values())
            out_waves.append({
                "wave_id": wid,
                "vehicle_id": s["cfg"]["vehicle_id"],
                "route_id": s["route"],
                "hub_id": s["cfg"]["hub_id"],
                "waybills": sorted(s["loads"]),
                "total_weight": wt,
                "dispatch_time": s["done_at"],
            })
            route_tot[s["route"]] += wt
            veh_tot[s["cfg"]["vehicle_id"]] += wt
    return {
        "applied_event_count": len(unique),
        "late_event_count": late,
        "dispatched_waves": out_waves,
        "pending_wave_ids": sorted(w for w in state if not state[w]["done"]),
        "route_quota_used": dict(route_tot),
        "vehicle_load": dict(veh_tot),
    }
