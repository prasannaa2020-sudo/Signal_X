"""LEO Maritime Search & Rescue - terminal program.

Ties the six project modules together:
    environment -> kalman_filter / drift_model / doppler_sim -> sample_data -> server

Run with no arguments for a menu, or use a command:
    python main.py report  [scenario]     full mission report with map
    python main.py replay  [scenario]     packet-by-packet live replay
    python main.py compare                all scenarios side by side
    python main.py doppler                satellite Doppler analysis
    python main.py export  [scenario]     write CSV, NMEA and JSON files
    python main.py serve                  start the dashboard server

All data is synthetic simulation output, not real distress traffic.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "modules"))

try:
    import numpy  # noqa: F401
    import scipy  # noqa: F401
except ImportError:
    sys.exit("numpy and scipy are needed. Run:  python -m pip install -r requirements.txt")

import server  # noqa: E402
from doppler_sim import simulate_doppler_analysis  # noqa: E402
from drift_model import METERS_PER_DEG_LAT, OBJECT_CATEGORIES, meters_per_deg_lon  # noqa: E402
from environment import SCENARIO_ENVS, MaritimeEnvironment  # noqa: E402
from sample_data import SCENARIOS, generate_mission, records_to_csv  # noqa: E402

SCENARIO_IDS = list(SCENARIOS)
COLOUR = False


# ---------- display helpers ----------

def paint(text, code):
    return f"\033[{code}m{text}\033[0m" if COLOUR else str(text)


def title(text):
    print("\n" + paint(text, "1;36"))
    print(paint("-" * len(text), "36"))


def row(label, value):
    print(f"  {label:<30}{value}")


def clock(seconds):
    return f"T+{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


def draw_map(mission, width=68, height=20):
    """Plot the true track, the filter track and the search area."""
    records, last = mission["records"], mission["drift"]["snapshots"][-1]
    hull = last["hull_95_latlon"]
    layers = [
        ("#", [p for a, b in zip(hull, hull[1:] + hull[:1]) for p in interpolate(a, b)]),
        ("+", mission["drift"]["centroid_track"]),
        (".", [(r["true_lat"], r["true_lon"]) for r in records]),
        ("D", [(e["lat"], e["lon"]) for e in mission["doppler_fused_events"]]),
        ("S", [(records[0]["true_lat"], records[0]["true_lon"])]),
        ("K", [(records[-1]["kf_lat"], records[-1]["kf_lon"])]),
        ("X", [(last["centroid_lat"], last["centroid_lon"])]),
    ]
    points = [p for _, pts in layers for p in pts]
    south, north = min(p[0] for p in points), max(p[0] for p in points)
    west, east = min(p[1] for p in points), max(p[1] for p in points)
    kx = meters_per_deg_lon((south + north) / 2)
    # Terminal characters are about twice as tall as wide; keep true proportions.
    metres = max((east - west) * kx / (width - 1),
                 (north - south) * METERS_PER_DEG_LAT / (2 * (height - 1)), 1e-6)
    grid = [[" "] * width for _ in range(height)]
    for mark, pts in layers:
        for lat, lon in pts:
            x = round((lon - west) * kx / metres)
            y = round((north - lat) * METERS_PER_DEG_LAT / (2 * metres))
            grid[min(y, height - 1)][min(x, width - 1)] = mark
    codes = {"#": "33", "+": "35", ".": "32", "D": "1;34", "S": "1;32", "K": "1;36", "X": "1;31"}
    print("  +" + "-" * width + "+")
    for line in grid:
        print("  |" + "".join(paint(c, codes[c]) if c in codes else c for c in line) + "|")
    print("  +" + "-" * width + "+")
    print(f"  North is up. Width of map: {metres * (width - 1) / 1000:.1f} km")
    print("  S start   . true track   D Doppler fix   K last filter position")
    print(f"  + predicted drift   X predicted centre after {last['elapsed_h']:g} h   # 95% search area")


def interpolate(a, b, steps=40):
    return [(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
            for i in range(steps)]


# ---------- commands ----------

def build(opts, scenario=None):
    return generate_mission(
        scenario_id=scenario or opts.scenario, model=opts.model, q_std=opts.q,
        uere_m=opts.uere, inflate=opts.inflate, gate_chi2=opts.gate,
        object_type=opts.object, n_particles=opts.particles, horizon_hours=opts.hours)


def cmd_report(opts):
    m = build(opts)
    s, last, records = m["summary"], m["records"][-1], m["records"]
    env = MaritimeEnvironment(SCENARIO_ENVS[opts.scenario])
    now = env.summary_at(last["kf_lat"], last["kf_lon"], last["t_sec"])

    title(s["scenario_name"])
    print(f"  {s['scenario_description']}")
    print(paint("  Synthetic simulation data", "33"))

    title("Beacon at end of mission")
    row("Beacon", f"{last['beacon_id']}   {last['time_utc']} UTC / {last['time_ist']} IST")
    row("Filter position", f"{last['kf_lat']:.5f}, {last['kf_lon']:.5f}  (95% radius {last['kf_r95_m']:.0f} m)")
    row("Mode", last["mode"])
    row("Battery", f"{last['battery_pct']:.0f}%  sends every {last['tx_interval_s']} s")
    row("Tether", last["tether_status"])

    title("Sea conditions")
    row("Wind", f"{now['wind_speed_ms']:.1f} m/s from {now['wind_from_deg']:.0f} deg")
    row("Current", f"{now['current_speed_ms']:.2f} m/s towards {now['current_to_deg']:.0f} deg")

    title("Tracking")
    row("Packets", f"{s['total_packets']} sent, {s['packets_lost']} lost, {s['gps_valid_packets']} with a good GPS fix")
    row("Time without GPS", clock(s["seconds_without_gps"])[2:] + " min")
    row("Bad fixes rejected", s["rejected_outliers"])
    row("GPS error (RMS)", f"{s['raw_gps_rmse_m']:.1f} m  while GPS is available")
    row("Filter error (RMS)", f"{s['kf_rmse_m']:.1f} m")
    row("Worst filter error", f"{max(r['kf_err_m'] for r in records):.1f} m")
    row("Drift check error (RMS)", f"{s['drift_5m_rms_m']:.1f} m over 5-minute forecasts")
    row("Satellite Doppler updates", s["doppler_updates"])

    title("Events")
    for e in sorted(m["events"], key=lambda e: e["t_start_s"]):
        end = f" to {clock(e['t_end_s'])}" if "t_end_s" in e else ""
        print(f"  {clock(e['t_start_s']) + end:<20} {e['label']}")

    title(f"Search area - {m['drift']['object_label']}")
    print(f"  {'Hours':>6}{'95% km2':>11}{'50% km2':>11}{'Drift km':>11}   {'True position':<15}Centre")
    for d in m["drift"]["snapshots"]:
        print(f"  {d['elapsed_h']:>6.2f}{d['area_95_km2']:>11.2f}{d['area_50_km2']:>11.2f}"
              f"{d['drift_distance_km']:>11.2f}   {'inside' if d['true_inside_95'] else 'OUTSIDE':<15}{d['centroid_lat']:.4f}, {d['centroid_lon']:.4f}")
    print()
    draw_map(m)


def cmd_replay(opts):
    m = build(opts)
    title(f"Replay: {m['summary']['scenario_name']}")
    print("  Press Ctrl+C to stop\n")
    print(f"  {'Time':<9}{'Mode':<18}{'Lat':>9}{'Lon':>10}{'95% m':>8}{'Err m':>7}{'Batt':>6}  Status")
    seen_detached = False
    for i, r in enumerate(m["records"]):
        notes = []
        if r["rejected"]:
            notes.append(paint("BAD FIX REJECTED", "31"))
        if r["doppler_event"]:
            notes.append(paint("DOPPLER FIX", "34"))
        if r["tether_status"] == "DETACHED" and not seen_detached:
            notes.append(paint("TETHER DETACHED", "31"))
            seen_detached = True
        if not r["crc_ok"] and r["sent"]:
            notes.append(paint("CRC FAIL", "33"))
        if not r["sent"] and not notes:
            continue
        if not notes and i % opts.every:
            continue
        if r["stale_fix"]:
            notes.append(paint("no GPS", "33"))
        mode = "GPS" if r["has_gps_fix"] else "DOPPLER FALLBACK"
        print(f"  {clock(r['t_sec']):<9}{mode:<18}{r['kf_lat']:>9.5f}{r['kf_lon']:>10.5f}"
              f"{r['kf_r95_m']:>8.0f}{r['kf_err_m']:>7.1f}{r['battery_pct']:>5.0f}%  {', '.join(notes)}",
              flush=True)
        time.sleep(opts.delay)


def cmd_compare(opts):
    title("Scenario comparison")
    missions = []
    for sid in SCENARIO_IDS:
        m = build(opts, sid)
        i = next(i for i, r in enumerate(m["records"]) if r["doppler_event"])
        missions.append(m["summary"] | {"before": m["records"][i - 1]["kf_err_m"],
                                        "after": m["records"][i]["kf_err_m"],
                                        "r_before": m["records"][i - 1]["kf_r95_m"],
                                        "r_after": m["records"][i]["kf_r95_m"]})
    print(" " * 32 + "".join(f"{sid:>22}" for sid in SCENARIO_IDS))
    for label, key, unit in [
        ("Time without GPS", "seconds_without_gps", " s"), ("GPS error RMS", "raw_gps_rmse_m", " m"),
        ("Filter error RMS", "kf_rmse_m", " m"), ("Error before Doppler fix", "before", " m"),
        ("Error after Doppler fix", "after", " m"),
        ("95% radius before", "r_before", " m"), ("95% radius after", "r_after", " m"),
        ("Drift check RMS", "drift_5m_rms_m", " m"), ("95% search area", "search_area_95_km2", " km2")]:
        print(f"  {label:<30}" + "".join(f"{str(x[key]) + unit:>22}" for x in missions))


def cmd_doppler(opts):
    d = simulate_doppler_analysis(max_elev_deg=opts.elev, carrier_mhz=opts.carrier,
                                  crystal_ppm=opts.ppm, mc_trials=opts.trials)
    p, t, mc = d["solution"]["primary"], d["truth"], d["monte_carlo"]
    twin = d["solution"]["mirror_twin"]
    title(f"Doppler pass: {opts.elev:g} deg max elevation, {opts.carrier:g} MHz")
    row("Peak Doppler shift", f"{d['stft']['peak_doppler_hz'] / 1000:.2f} kHz")
    row("Frequency measurement error", f"{d['stft']['pitch_rmse_hz']:.2f} Hz RMS over {d['stft']['burst_count']} bursts")
    row("True position", f"{t['along_km']:.2f} km along, {t['cross_km']:.2f} km cross track")
    row("Solved position", f"{p['along_km']:.2f} km along, {p['cross_km']:.2f} km cross track")
    row("Error on this pass", f"{p['error_km'] * 1000:.0f} m")
    row("Mirror-image solution", f"{twin['cross_km']:.2f} km cross track ({twin['separation_km']:.0f} km away)")
    row(f"Error over {mc['trials']} trials", f"{mc['rmse_km']:.2f} km RMS, half within {mc['cep50_km']:.2f} km")
    title("Error by pass elevation")
    sweep = d["sweeps"]["by_elevation"]
    peak = max(x["total_rmse_km"] for x in sweep)
    for x in sweep:
        bar = "#" * max(1, round(36 * x["total_rmse_km"] / peak))
        print(f"  {x['max_elev_deg']:>3} deg  {x['total_rmse_km']:>6.2f} km  {paint(bar, '33')}")


def cmd_export(opts):
    m = build(opts)
    out = Path(opts.out)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        f"{opts.scenario}_telemetry.csv": records_to_csv(m["records"]),
        f"{opts.scenario}_gps.nmea": m["nmea_text"],
        f"{opts.scenario}_mission.json": json.dumps(
            {k: v for k, v in m.items() if k != "nmea_text"}, indent=2),
    }
    title("Exported")
    for name, text in files.items():
        # newline="" keeps the CSV's own line endings intact on Windows.
        with open(out / name, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        print(f"  {out / name}")


def cmd_serve(opts):
    base = f"http://127.0.0.1:{opts.port}"
    title("HTTP server")
    print(f"  Dashboard: {base}/")
    for path in ("/api/scenarios", "/api/mission?scenario=bay_of_bengal_full", "/api/doppler",
                 "/api/export/csv", "/api/export/nmea", "/api/export/json"):
        print(f"  {base}{path}")
    print("  Press Ctrl+C to stop\n", flush=True)
    try:
        server.start(opts.port).serve_forever()
    except OSError as exc:
        print(f"  Could not start on port {opts.port}: {exc}\n  Try:  python main.py serve --port 8090")


COMMANDS = {"report": cmd_report, "replay": cmd_replay, "compare": cmd_compare,
            "doppler": cmd_doppler, "export": cmd_export, "serve": cmd_serve}


# ---------- menu and arguments ----------

def choose(prompt, options, default):
    for n, (key, label) in enumerate(options, 1):
        print(f"  {n}. {label}" + ("  (current)" if key == default else ""))
    answer = input(f"{prompt}: ").strip()
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return options[int(answer) - 1][0]
    return default


def menu(opts):
    items = [("report", "Mission report and map"), ("replay", "Live replay"),
             ("compare", "Compare all scenarios"), ("doppler", "Satellite Doppler analysis"),
             ("export", "Export CSV, NMEA and JSON"), ("serve", "Start the dashboard server"),
             ("scenario", "Change scenario"), ("object", "Change drifting object"), ("quit", "Quit")]
    while True:
        title("LEO Maritime Search & Rescue")
        print(f"  Scenario: {SCENARIOS[opts.scenario]['name']}")
        print(f"  Object:   {OBJECT_CATEGORIES[opts.object]['label']}\n")
        for n, (_, label) in enumerate(items, 1):
            print(f"  {n}. {label}")
        answer = input("\nChoose 1-9: ").strip().lower()
        if answer in ("9", "q", "quit", "exit"):
            return
        if not (answer.isdigit() and 1 <= int(answer) <= len(items)):
            print("  Please type a number from 1 to 9.")
            continue
        key = items[int(answer) - 1][0]
        if key == "scenario":
            opts.scenario = choose("Scenario", [(k, v["name"]) for k, v in SCENARIOS.items()], opts.scenario)
        elif key == "object":
            opts.object = choose("Object", [(k, v["label"]) for k, v in OBJECT_CATEGORIES.items()], opts.object)
        else:
            try:
                COMMANDS[key](opts)
            except KeyboardInterrupt:
                print("\n  Stopped.")
            input("\nPress Enter for the menu ")


def number(kind, low, high):
    def parse(text):
        value = kind(text)
        if not (math.isfinite(value) and low <= value <= high):
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return value
    parse.__name__ = kind.__name__
    return parse


def parse_args():
    ap = argparse.ArgumentParser(description="LEO Maritime Search & Rescue terminal program")
    ap.add_argument("command", nargs="?", choices=list(COMMANDS), help="leave out for the menu")
    ap.add_argument("scenario", nargs="?", choices=SCENARIO_IDS, default=SCENARIO_IDS[0])
    g = ap.add_argument_group("filter and drift")
    g.add_argument("--model", choices=["cv", "rw"], default="cv", help="motion model")
    g.add_argument("--q", type=number(float, 1e-6, 10), default=0.004, help="process noise")
    g.add_argument("--uere", type=number(float, 0.1, 1000), default=5.0, help="GPS range error, m")
    g.add_argument("--inflate", type=number(float, 0.1, 100), default=2.0)
    g.add_argument("--gate", type=number(float, 0.1, 1e6), default=13.8, help="outlier gate")
    g.add_argument("--object", choices=list(OBJECT_CATEGORIES), default="fishing_boat")
    g.add_argument("--particles", type=number(int, 50, 20000), default=500)
    g.add_argument("--hours", type=number(float, 1, 48), default=4.0, help="drift forecast length")
    g = ap.add_argument_group("doppler")
    g.add_argument("--elev", type=number(float, 5, 89), default=60.0, help="max pass elevation, deg")
    g.add_argument("--carrier", type=number(float, 1, 10000), default=866.0, help="MHz")
    g.add_argument("--ppm", type=number(float, -100, 100), default=4.2, help="crystal error")
    g.add_argument("--trials", type=number(int, 10, 5000), default=100)
    g = ap.add_argument_group("other")
    g.add_argument("--delay", type=number(float, 0, 10), default=0.08, help="replay pause, s")
    g.add_argument("--every", type=number(int, 1, 1000), default=6, help="replay: show every Nth packet")
    g.add_argument("--out", default=str(ROOT / "data"), help="export folder")
    g.add_argument("--port", type=number(int, 1, 65535), default=8080)
    return ap.parse_args()


def main():
    global COLOUR
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    COLOUR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    if COLOUR and os.name == "nt":
        os.system("")  # switches on colour support in the older Windows console
    opts = parse_args()
    try:
        COMMANDS[opts.command](opts) if opts.command else menu(opts)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")


if __name__ == "__main__":
    main()
