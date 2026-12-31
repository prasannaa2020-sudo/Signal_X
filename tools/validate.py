"""
validate.py - are the numbers on the dashboard honest?

Runs every scenario in many different random worlds (new sea errors, new noise, a new vessel each time)
and checks the claims against the hidden truth.

    python tools/validate.py            100 worlds per scenario
    python tools/validate.py 20         a quick look
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "modules"))
from sample_data import SCENARIOS, generate_mission  # noqa: E402


def one_world(scenario, seed):
    m = generate_mission(scenario, seed=seed)
    R, S = m["records"], m["summary"]
    i = next(k for k, r in enumerate(R) if r["doppler_event"])
    return {
        "gps_rms": S["raw_gps_rmse_m"], "filter_rms": S["kf_rmse_m"],
        "circle_ok": 100.0 * np.mean([r["kf_err_m"] <= r["kf_r95_m"] for r in R]),
        "err_before": R[i - 1]["kf_err_m"], "err_after": R[i]["kf_err_m"],
        "r95_before": R[i - 1]["kf_r95_m"], "r95_after": R[i]["kf_r95_m"],
        "area_4h": S["search_area_95_km2"], "messages_ok": 100.0 * (1 - S["packets_lost"] / S["total_packets"]),
        "drift_ok": 100.0 * np.mean([s["true_inside_95"] for s in m["drift"]["snapshots"]]),
        "drift_ok_4h": 100.0 * m["drift"]["snapshots"][-1]["true_inside_95"]}


ROWS = [("GPS error while GPS works (RMS)", "gps_rms", "m"), ("Filter error, blackout included (RMS)", "filter_rms", "m"),
        ("True position inside the 95% circle", "circle_ok", "%"),
        ("Error just before the satellite fix", "err_before", "m"), ("Error just after the satellite fix", "err_after", "m"),
        ("95% radius just before", "r95_before", "m"), ("95% radius just after", "r95_after", "m"),
        ("Messages received", "messages_ok", "%"),
        ("True position inside search area, all times", "drift_ok", "%"),
        ("True position inside search area, 4 h", "drift_ok_4h", "%"), ("Search area after 4 h", "area_4h", "km2")]

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    table = {}
    for sid in SCENARIOS:
        worlds = []
        for k in range(n):
            worlds.append(one_world(sid, 1000 + k))
            print(f"\r  {sid}: {k + 1} / {n} worlds   ", end="", flush=True)
        table[sid] = worlds
    print(f"\n\nAVERAGE OVER {n} RANDOM WORLDS (simulation, not a sea trial)\n")
    print(" " * 46 + "".join(f"{sid:>21}" for sid in SCENARIOS))
    for label, key, unit in ROWS:
        print(f"  {label:<44}" + "".join(f"{np.mean([w[key] for w in table[sid]]):>17.1f} {unit:<3}" for sid in SCENARIOS))
