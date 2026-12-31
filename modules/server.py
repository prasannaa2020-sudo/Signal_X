"""
server.py - small web server for the dashboard. Uses only Python's standard library.

    /                    the dashboard page (static/)
    /api/scenarios       list of missions and drifting objects
    /api/mission         one full mission with the chosen settings
    /api/doppler         one satellite pass plus Monte Carlo trials
    /api/export/<kind>   csv, nmea or json, with the same settings as the screen
    /api/alive           held open by each window, so the program can close itself after the last one

It listens on 127.0.0.1 only, so nobody else on the network can reach it.
"""
from __future__ import annotations

import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from doppler_sim import simulate_doppler_analysis
from drift_model import OBJECT_CATEGORIES
from sample_data import SCENARIOS, generate_mission, records_to_csv

STATIC_DIR = (Path(__file__).resolve().parent.parent / "static").resolve()

windows_open = 0
_lock = threading.Lock()
_CACHE: dict[tuple, dict] = {}


def get_mission_cached(**kwargs) -> dict:
    key = tuple(sorted(kwargs.items()))
    if key not in _CACHE:
        if len(_CACHE) > 12:
            _CACHE.clear()
        _CACHE[key] = generate_mission(**kwargs)
    return _CACHE[key]


def _number(qs, key, default, low, high) -> float:
    try:
        value = float(qs.get(key, [default])[0])
    except ValueError:
        value = default
    return max(low, min(high, value)) if value == value else default


def mission_from_query(qs) -> dict:
    model = qs.get("model", ["cv"])[0]
    return get_mission_cached(
        scenario_id=qs.get("scenario", ["bay_of_bengal_full"])[0], model=model if model in ("cv", "rw") else "cv",
        q_std=_number(qs, "q", 0.004, 0.001, 1.0), uere_m=_number(qs, "uere", 5.0, 1.0, 20.0),
        inflate=_number(qs, "inflate", 2.0, 1.0, 5.0), gate_chi2=_number(qs, "gate", 13.8, 0.0, 50.0),
        object_type=qs.get("object_type", ["fishing_boat"])[0],
        n_particles=int(_number(qs, "n_particles", 500, 100, 1500)),
        horizon_hours=_number(qs, "horizon_h", 4.0, 0.5, 8.0))


def without_nmea(mission) -> dict:
    return {k: v for k, v in mission.items() if k != "nmea_text"}


class DashboardHandler(BaseHTTPRequestHandler):
    quiet = False

    def log_message(self, format, *args):
        if not self.quiet:
            print(f"[SAR] {format % args}")

    def _send(self, body: bytes, content_type: str, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj):
        self._send(json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        if url.path == "/api/scenarios":
            self._send_json({"scenarios": list(SCENARIOS.values()), "object_categories": OBJECT_CATEGORIES})
        elif url.path == "/api/mission":
            self._send_json(without_nmea(mission_from_query(qs)))
        elif url.path == "/api/doppler":
            self._send_json(simulate_doppler_analysis(
                max_elev_deg=_number(qs, "max_elev", 60.0, 15.0, 86.0),
                carrier_mhz=_number(qs, "carrier_mhz", 866.0, 400.0, 920.0),
                crystal_ppm=_number(qs, "crystal_ppm", 4.2, -15.0, 15.0),
                mc_trials=int(_number(qs, "mc_trials", 100, 30, 200))))
        elif url.path == "/api/alive":
            self._hold_open()
        elif url.path.startswith("/api/export/"):
            self._export(url.path.rsplit("/", 1)[1], mission_from_query(qs))
        else:
            self._static(url.path)

    def _static(self, path):
        file = (STATIC_DIR / (path.lstrip("/") or "index.html")).resolve()
        if STATIC_DIR not in file.parents or not file.is_file():
            self._send(b"Not found", "text/plain; charset=utf-8", status=404)
            return
        self._send(file.read_bytes(), mimetypes.guess_type(str(file))[0] or "application/octet-stream")

    def _export(self, kind, m):
        name = m["scenario"]["id"]
        if kind == "csv":
            self._send(records_to_csv(m["records"]).encode("utf-8"), "text/csv; charset=utf-8", filename=f"{name}_telemetry.csv")
        elif kind == "nmea":
            self._send(m["nmea_text"].encode("utf-8"), "text/plain; charset=utf-8", filename=f"{name}_gps.nmea")
        elif kind == "json":
            self._send(json.dumps(without_nmea(m), indent=2).encode("utf-8"), "application/json; charset=utf-8", filename=f"{name}_mission.json")
        else:
            self._send(b"Not found", "text/plain; charset=utf-8", status=404)

    def _hold_open(self):
        global windows_open
        with _lock:
            windows_open += 1
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while True:
                self.wfile.write(b": open\n\n")
                self.wfile.flush()
                time.sleep(1)
        except OSError:
            pass                                          # the window was closed
        finally:
            with _lock:
                windows_open -= 1


def start(port: int = 0) -> ThreadingHTTPServer:
    """Port 0 lets the system pick a free port."""
    return ThreadingHTTPServer(("127.0.0.1", port), DashboardHandler)
