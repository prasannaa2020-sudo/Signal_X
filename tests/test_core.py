"""Small checks with known answers. Run:  python tests/test_core.py"""
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "modules"))
from doppler_sim import _doppler_model, solve_doppler_pass  # noqa: E402
from drift_model import inside_polygon  # noqa: E402
from environment import from_bearing_to_uv, to_bearing_to_uv  # noqa: E402
from kalman_filter import CHI2_95_2D_SQRT, MaritimeKalmanFilter  # noqa: E402
from sample_data import generate_mission, nmea_checksum  # noqa: E402


def test_wind_and_current_directions():
    u, v = from_bearing_to_uv(10, 45)             # wind FROM the north-east pushes south-west
    assert u < 0 and v < 0
    assert np.allclose(to_bearing_to_uv(1, 90), (1, 0))


def test_nmea_checksum_matches_a_published_example():
    assert nmea_checksum("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,") == "47"


def test_95_percent_radius():
    p = np.random.default_rng(0).normal(size=(200_000, 2))
    assert abs(np.mean(np.hypot(*p.T) <= CHI2_95_2D_SQRT) - 0.95) < 0.003


def test_kalman_learns_speed_and_rejects_a_jump():
    kf = MaritimeKalmanFilter(q_std=0.001)
    for k in range(80):
        kf.predict(10)
        kf.update_gps(4.0 * k, -2.0 * k, 1.0)     # 0.4 m/s east, 0.2 m/s south
    s = kf.snapshot()
    assert abs(s["vx_ms"] - 0.4) < 0.01 and abs(s["vy_ms"] + 0.2) < 0.01
    kf.predict(10)
    assert kf.update_gps(5000, 0, 1.0)["rejected"]


def test_doppler_solver_finds_a_hidden_beacon():
    t = np.arange(-210, 211, 12.0)
    f = _doppler_model(t, 15_000, 250_000, 3000, 866e6)
    s = solve_doppler_pass(t, f, 866e6, 12.0)
    assert math.hypot(s["along_m"] - 15_000, s["cross_m"] - 250_000) < 20 and abs(s["bias_hz"] - 3000) < 1


def test_inside_polygon():
    square = [[0, 0], [0, 1], [1, 1], [1, 0]]
    assert inside_polygon(0.5, 0.5, square) and not inside_polygon(1.5, 0.5, square)


def test_mission_repeats_and_lost_messages_are_not_used():
    a, b = generate_mission(), generate_mission()
    assert a["records"] == b["records"]
    for r in a["records"]:
        assert r["received"] == (r["sent"] and r["crc_ok"])
        if not r["received"]:
            assert r["gps_r95_m"] is None         # the filter never saw a message that did not arrive


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok  ", name)
