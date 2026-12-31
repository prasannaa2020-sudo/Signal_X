"""
doppler_sim.py - find a beacon from the pitch change of its radio signal during one satellite pass.

  1. simulate a circular low-Earth-orbit pass (550 km high, about 7.6 km/s)
  2. simulate short radio bursts, add noise, and measure each burst's frequency with an FFT
  3. least squares: which position (and crystal error) best explains the measured frequencies?
  4. show the mirror-image answer on the other side of the track, which one pass cannot rule out
  5. repeat many times (Monte Carlo) to see how large the error usually is

Not modelled: the beacon's own drift during the pass, and a crystal whose frequency wanders during the
pass. Both would make a real result worse than this one.

Local axes: x along the satellite track, y across it, z up.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.optimize import least_squares

EARTH_R_M = 6371000.0
C_LIGHT = 299792458.0
DEFAULT_LEO_ALT_M = 550000.0
DEFAULT_LEO_SPEED_MS = math.sqrt(3.986004418e14 / (EARTH_R_M + DEFAULT_LEO_ALT_M))


def ground_distance_for_max_elev(max_elev_deg: float, alt_m: float = DEFAULT_LEO_ALT_M) -> float:
    """Distance (m) from the satellite's ground track that gives this highest elevation."""
    el = math.radians(max(5.0, min(89.5, max_elev_deg)))
    rho = EARTH_R_M / (EARTH_R_M + alt_m)
    gamma = math.acos(min(1.0, rho * math.cos(el))) - el
    return EARTH_R_M * gamma


def max_elev_for_cross_track(cross_track_m: float, alt_m: float = DEFAULT_LEO_ALT_M) -> float:
    gamma = abs(cross_track_m) / EARTH_R_M
    r_sat = EARTH_R_M + alt_m
    num, den = r_sat * math.cos(gamma) - EARTH_R_M, r_sat * math.sin(gamma)
    return 90.0 if den < 1e-6 else math.degrees(math.atan2(num, den))


def _sat_pos_local(t, alt_m=DEFAULT_LEO_ALT_M, v_ms=DEFAULT_LEO_SPEED_MS):
    """Satellite position and velocity, closest to the origin at t = 0."""
    r_sat = EARTH_R_M + alt_m
    omega = v_ms / r_sat
    theta = omega * t
    zero = np.zeros_like(t)
    pos = np.stack([r_sat * np.sin(theta), zero, r_sat * np.cos(theta) - EARTH_R_M], axis=-1)
    vel = np.stack([r_sat * omega * np.cos(theta), zero, -r_sat * omega * np.sin(theta)], axis=-1)
    return pos, vel


def _doppler_model(t, along_m, cross_m, bias_hz, carrier_hz, alt_m=DEFAULT_LEO_ALT_M):
    """Frequency shift (Hz) the satellite hears, including the beacon crystal's own offset."""
    sat_p, sat_v = _sat_pos_local(t, alt_m=alt_m)
    r_xy = math.hypot(along_m, cross_m)
    gamma = r_xy / EARTH_R_M
    scale = EARTH_R_M * math.sin(gamma) / r_xy if r_xy > 1e-3 else 1.0
    beacon_p = np.array([along_m * scale, cross_m * scale, EARTH_R_M * math.cos(gamma) - EARTH_R_M])
    los = beacon_p - sat_p
    u_los = los / np.linalg.norm(los, axis=-1)[..., None]
    v_rel = np.sum(sat_v * u_los, axis=-1)
    return v_rel / C_LIGHT * carrier_hz + bias_hz


def _stft_estimate_burst_freq(true_shift_hz, rng, fs_hz=6400.0, burst_dur_s=0.08, nfft=1024, snr_db=14.0):
    """Make one noisy radio burst and measure its frequency: FFT peak plus a parabola through 3 points."""
    n = int(fs_hz * burst_dur_s)
    t = np.arange(n) / fs_hz
    f_center = true_shift_hz % (fs_hz * 0.4) - fs_hz * 0.2
    f_offset_base = true_shift_hz - f_center
    signal = np.exp(2j * math.pi * f_center * t)
    noise_std = 10.0 ** (-snr_db / 20.0)
    iq = signal + noise_std * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / math.sqrt(2.0)
    mag = np.abs(np.fft.fftshift(np.fft.fft(iq * np.hanning(n), n=nfft)))
    freqs = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / fs_hz))
    k = int(np.argmax(mag))
    delta = 0.0
    if 0 < k < nfft - 1:
        y0, y1, y2 = (math.log(mag[j] + 1e-12) for j in (k - 1, k, k + 1))
        denom = y0 - 2.0 * y1 + y2
        delta = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
    f_est = freqs[k] + delta * (freqs[1] - freqs[0])
    return float(f_offset_base + f_est)


def solve_doppler_pass(t_bursts, f_meas, carrier_hz, freq_sigma_hz, side_sign=1, alt_m=DEFAULT_LEO_ALT_M) -> dict:
    """Least squares for along-track, across-track and crystal offset, on one chosen side of the track."""
    init_bias = float(np.median(f_meas))
    best_cost, best_init = float("inf"), np.array([0.0, side_sign * 150000.0, init_bias])
    for al in (-100000.0, 0.0, 100000.0):                       # coarse search for a good start
        for cr_mag in (30000.0, 120000.0, 260000.0, 480000.0, 750000.0):
            cr = side_sign * cr_mag
            r = _doppler_model(t_bursts, al, cr, init_bias, carrier_hz, alt_m) - f_meas
            cost = float(np.dot(r, r))
            if cost < best_cost:
                best_cost, best_init = cost, np.array([al, cr, init_bias])
    lb = np.array([-2500000.0, 1000.0 if side_sign > 0 else -2500000.0, init_bias - 30000.0])
    ub = np.array([2500000.0, 2500000.0 if side_sign > 0 else -1000.0, init_bias + 30000.0])
    best_init = np.clip(best_init, lb + 10.0, ub - 10.0)

    def resid(p):
        return (_doppler_model(t_bursts, p[0], p[1], p[2], carrier_hz, alt_m) - f_meas) / max(1.0, freq_sigma_hz)

    sol = least_squares(resid, best_init, bounds=(lb, ub), max_nfev=80)
    along_est, cross_est, bias_est = sol.x
    J = sol.jac
    try:
        cov = np.linalg.inv(J.T @ J + np.eye(3) * 1e-12)
        cov_pos = cov[:2, :2]
        sigma_along = min(float(math.sqrt(max(1.0, cov_pos[0, 0]))), 150000.0)
        sigma_cross = min(float(math.sqrt(max(1.0, cov_pos[1, 1]))), 450000.0)
    except np.linalg.LinAlgError:
        cov_pos = np.diag([250000.0, 25000000.0])
        sigma_along, sigma_cross = 500.0, 5000.0
    return {"along_m": float(along_est), "cross_m": float(cross_est), "bias_hz": float(bias_est),
            "sigma_along_m": float(sigma_along), "sigma_cross_m": float(sigma_cross),
            "r95_along_m": float(2.4477 * sigma_along), "r95_cross_m": float(2.4477 * sigma_cross),
            "cov2": cov_pos.tolist(),
            "rms_resid_hz": float(np.sqrt(np.mean(sol.fun ** 2)) * freq_sigma_hz)}


def _rounded(values, digits, minus=0.0):
    return [round(float(v - minus), digits) for v in values]


def simulate_doppler_analysis(max_elev_deg=60.0, carrier_mhz=866.0, crystal_ppm=4.2, pass_duration_s=420.0,
                              burst_interval_s=12.0, mc_trials=100, seed=42, track_heading_deg=18.0) -> dict:
    rng = np.random.default_rng(seed)
    carrier_hz = carrier_mhz * 1e6
    true_bias_hz = carrier_hz * (crystal_ppm * 1e-6)
    true_cross_m = ground_distance_for_max_elev(max_elev_deg)
    true_along_m = 28000.0

    t_bursts = np.arange(-pass_duration_s / 2.0, pass_duration_s / 2.0 + 1.0, burst_interval_s)
    f_true = _doppler_model(t_bursts, true_along_m, true_cross_m, true_bias_hz, carrier_hz)
    f_meas = np.array([_stft_estimate_burst_freq(float(ft), rng, fs_hz=6400.0, burst_dur_s=0.042, nfft=512, snr_db=6.5)
                       + float(rng.normal(0.0, 4.2)) for ft in f_true])
    pitch_errors = f_meas - f_true
    stft_rmse_hz = float(np.sqrt(np.mean(pitch_errors ** 2)))
    freq_sigma_hz = max(12.0, stft_rmse_hz)

    t_dense = np.linspace(-pass_duration_s / 2.0, pass_duration_s / 2.0, 120)
    f_dense = _doppler_model(t_dense, true_along_m, true_cross_m, true_bias_hz, carrier_hz)
    df_dt_peak_hz_s = float(np.min(np.gradient(f_dense, t_dense)))

    sol_primary = solve_doppler_pass(t_bursts, f_meas, carrier_hz, freq_sigma_hz, side_sign=1)
    sol_mirror = solve_doppler_pass(t_bursts, f_meas, carrier_hz, freq_sigma_hz, side_sign=-1)
    err_primary_m = math.hypot(sol_primary["along_m"] - true_along_m, sol_primary["cross_m"] - true_cross_m)

    # Monte Carlo: solve the same pass again and again with fresh noise
    ea, ec = [], []
    for _ in range(mc_trials):
        noise = rng.normal(0.0, freq_sigma_hz, size=f_true.shape)
        s = solve_doppler_pass(t_bursts, f_true + noise, carrier_hz, freq_sigma_hz, side_sign=1)
        ea.append(s["along_m"] - true_along_m)
        ec.append(s["cross_m"] - true_cross_m)
    mc_errors = np.array([math.hypot(a, c) for a, c in zip(ea, ec)])
    rmse_m = float(np.sqrt(np.mean(mc_errors ** 2)))

    # Expected error for passes of different height (from the geometry)
    sweep = []
    for el in [20, 30, 40, 50, 60, 70, 78, 84]:
        ct_m = ground_distance_for_max_elev(el)
        f_el = _doppler_model(t_bursts, 0.0, ct_m, true_bias_hz, carrier_hz)
        eps_a, eps_c, eps_b = 50.0, 50.0, 1.0
        Ja = (_doppler_model(t_bursts, eps_a, ct_m, true_bias_hz, carrier_hz) - f_el) / eps_a
        Jc = (_doppler_model(t_bursts, 0.0, ct_m + eps_c, true_bias_hz, carrier_hz) - f_el) / eps_c
        Jb = (_doppler_model(t_bursts, 0.0, ct_m, true_bias_hz + eps_b, carrier_hz) - f_el) / eps_b
        J = np.stack([Ja, Jc, Jb], axis=-1) / freq_sigma_hz
        cov = np.linalg.inv(J.T @ J + np.eye(3) * 1e-12)
        sa = float(math.sqrt(max(1.0, cov[0, 0])))
        sc = float(math.sqrt(max(1.0, cov[1, 1])))
        sweep.append({"max_elev_deg": el, "cross_track_km": round(ct_m / 1000.0, 1),
                      "along_rmse_km": round(sa / 1000.0, 3),
                      "cross_rmse_km": round(sc / 1000.0, 3),
                      "total_rmse_km": round(math.hypot(sa, sc) / 1000.0, 3)})
    by_cross = sorted(({k: s[k] for k in ("cross_track_km", "max_elev_deg", "along_rmse_km", "cross_rmse_km", "total_rmse_km")}
                       for s in sweep), key=lambda d: d["cross_track_km"])

    km = lambda v, d=3: round(v / 1000.0, d)
    return {
        "params": {"max_elev_deg": max_elev_deg, "carrier_mhz": carrier_mhz, "crystal_ppm": crystal_ppm,
                   "true_bias_hz": round(true_bias_hz, 1), "pass_duration_s": pass_duration_s,
                   "burst_interval_s": burst_interval_s, "mc_trials": mc_trials, "track_heading_deg": track_heading_deg,
                   "leo_altitude_km": km(DEFAULT_LEO_ALT_M, 1), "leo_speed_kms": km(DEFAULT_LEO_SPEED_MS, 2)},
        "truth_m": [true_along_m, true_cross_m],
        "truth": {"along_km": km(true_along_m, 2), "cross_km": km(true_cross_m, 2)},
        "stft": {"pitch_rmse_hz": round(stft_rmse_hz, 2),
                 "peak_doppler_hz": round(float(np.max(np.abs(f_true - true_bias_hz))), 1),
                 "max_slope_hz_s": round(df_dt_peak_hz_s, 1), "burst_count": len(t_bursts),
                 "t_bursts_s": _rounded(t_bursts, 1), "f_meas_hz": _rounded(f_meas, 1, true_bias_hz),
                 "f_true_hz": _rounded(f_true, 1, true_bias_hz), "t_dense_s": _rounded(t_dense, 1),
                 "f_dense_hz": _rounded(f_dense, 1, true_bias_hz), "pitch_errors_hz": _rounded(pitch_errors, 2)},
        "solution": {
            "primary": {"along_km": km(sol_primary["along_m"]), "cross_km": km(sol_primary["cross_m"]),
                        "bias_hz": round(sol_primary["bias_hz"], 1), "error_km": km(err_primary_m),
                        "r95_along_km": km(sol_primary["r95_along_m"]), "r95_cross_km": km(sol_primary["r95_cross_m"])},
            "mirror_twin": {"along_km": km(sol_mirror["along_m"]), "cross_km": km(sol_mirror["cross_m"]),
                            "separation_km": km(math.hypot(sol_primary["along_m"] - sol_mirror["along_m"],
                                                           sol_primary["cross_m"] - sol_mirror["cross_m"]), 2)},
            "cov2_m2": sol_primary["cov2"]},
        "monte_carlo": {"trials": mc_trials, "rmse_km": km(rmse_m), "cep50_km": km(float(np.median(mc_errors))),
                        "r95_along_km": km(float(np.percentile(np.abs(ea), 95))),
                        "r95_cross_km": km(float(np.percentile(np.abs(ec), 95))),
                        "scatter_km": [[km(a), km(c)] for a, c in zip(ea, ec)][:150]},
        "sweeps": {"by_elevation": sweep, "by_cross_track": by_cross}}


def doppler_error_east_north(analysis: dict):
    """
    Turn one solved pass into (error east/north in metres, 2x2 covariance) for the Kalman filter.
    The error is what the least-squares solver really got wrong on this pass, not a made-up number.
    """
    p, t, psi = analysis["solution"]["primary"], analysis["truth_m"], math.radians(analysis["params"]["track_heading_deg"])
    R = np.array([[math.sin(psi), -math.cos(psi)], [math.cos(psi), math.sin(psi)]])     # (along, across) -> (east, north)
    err = np.array([p["along_km"] * 1000.0 - t[0], p["cross_km"] * 1000.0 - t[1]])
    return R @ err, R @ np.array(analysis["solution"]["cov2_m2"]) @ R.T
