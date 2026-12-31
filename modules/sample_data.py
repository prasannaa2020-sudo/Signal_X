"""
sample_data.py - builds one complete simulated rescue mission.

We cannot stage a real open-ocean drift or a real satellite pass, so this file creates the whole
mission: true drift, satellites in the sky, GPS errors, NMEA text, packets, battery and events.
The true position is used only to create the measurements and to grade the results.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math

import numpy as np

from doppler_sim import doppler_error_east_north, simulate_doppler_analysis
from drift_model import (METERS_PER_DEG_LAT, OBJECT_CATEGORIES, compute_5min_validation, inside_polygon,
                         meters_per_deg_lon, run_particle_drift)
from environment import SCENARIO_ENVS, HiddenSea, MaritimeEnvironment
from kalman_filter import CHI2_95_2D_SQRT, MaritimeKalmanFilter

# Each standard mission is the most typical of 100 random worlds (closest to the median), not the best one.
SCENARIOS = {
    "bay_of_bengal_full": {
        "id": "bay_of_bengal_full", "name": "Bay of Bengal — Full Rescue Mission",
        "description": "30-min open-ocean drift off Chennai with a short GPS dropout, a satellite pass, "
                       "2 false GPS jumps, and tether detachment.",
        "duration_s": 1800, "step_s": 5, "start_lat": 13.065, "start_lon": 80.705, "beacon_id": "PS03-BEACON-01",
        "dropout_windows": [(580, 740)], "outlier_steps": [95, 225], "tether_detach_s": 860, "doppler_fix_s": 690,
        "start_batt_pct": 86.0, "batt_drain_per_min": 0.42, "solar_peak": True, "freq_mhz": 866.0, "seed": 1043},
    "gps_dropout_doppler": {
        "id": "gps_dropout_doppler", "name": "Long GPS Blackout — Satellite Pass Fix",
        "description": "2-hour drift with a 70-min GPS blackout. One simulated LEO satellite pass gives a Doppler "
                       "position after an hour in the dark.",
        "duration_s": 7200, "step_s": 10, "start_lat": 13.12, "start_lon": 80.78, "beacon_id": "PS03-BEACON-02",
        "dropout_windows": [(1200, 5400)], "outlier_steps": [60, 620], "tether_detach_s": 540, "doppler_fix_s": 4800,
        "start_batt_pct": 74.0, "batt_drain_per_min": 0.24, "solar_peak": False, "freq_mhz": 866.0, "seed": 1090},
    "low_battery_storm": {
        "id": "low_battery_storm", "name": "Squall & Low-Battery Adaptive TX",
        "description": "Strong 15.5 m/s wind squall, wider leeway drift cloud, battery falling past 25% and 10%, "
                       "so the beacon sends less and less often.",
        "duration_s": 1800, "step_s": 5, "start_lat": 13.02, "start_lon": 80.66, "beacon_id": "PS03-BEACON-03",
        "dropout_windows": [(1020, 1140)], "outlier_steps": [140, 265], "tether_detach_s": 390, "doppler_fix_s": 1090,
        "start_batt_pct": 31.0, "batt_drain_per_min": 0.85, "solar_peak": False, "freq_mhz": 866.0, "seed": 1078},
}


PACKET_LOSS = 0.04          # assumed share of packets damaged on the way while conditions are good


# ------------------------------------------------------------------ NMEA text, as a GPS module sends it
def nmea_checksum(sentence_body: str) -> str:
    cs = 0
    for ch in sentence_body:
        cs ^= ord(ch)
    return f"{cs:02X}"


def _deg_to_nmea_lat(lat):
    hemi = "N" if lat >= 0 else "S"
    lat = abs(lat)
    d = int(lat)
    return f"{d:02d}{(lat - d) * 60.0:07.4f}", hemi


def _deg_to_nmea_lon(lon):
    hemi = "E" if lon >= 0 else "W"
    lon = abs(lon)
    d = int(lon)
    return f"{d:03d}{(lon - d) * 60.0:07.4f}", hemi


def build_nmea_block(rec, sats, timestamp_utc) -> list[str]:
    t_str, d_str = timestamp_utc.strftime("%H%M%S.00"), timestamp_utc.strftime("%d%m%y")
    if rec["has_gps_fix"]:
        lat_s, lat_h = _deg_to_nmea_lat(rec["gps_lat"])
        lon_s, lon_h = _deg_to_nmea_lon(rec["gps_lon"])
        bodies = [f"GPGGA,{t_str},{lat_s},{lat_h},{lon_s},{lon_h},1,{rec['sats_used']:02d},{rec['hdop']:.2f},"
                  f"{rec['alt_m']:.1f},M,-85.4,M,,",
                  f"GPRMC,{t_str},A,{lat_s},{lat_h},{lon_s},{lon_h},{rec['true_speed_ms'] * 1.94384:.2f},"
                  f"{rec['true_heading_deg']:.1f},{d_str},,,A"]
    else:
        bodies = [f"GPGGA,{t_str},,,,,0,00,99.9,,M,,M,,", f"GPRMC,{t_str},V,,,,,0.00,0.0,{d_str},,,N"]

    used = [f"{s['prn']:02d}" for s in sats if s["used"]][:12]
    pdop = min(99.9, rec["hdop"] * 1.45) if rec["has_gps_fix"] else 99.9
    vdop = min(99.9, rec["hdop"] * 1.06) if rec["has_gps_fix"] else 99.9
    bodies.append(f"GPGSA,A,{rec['fix_type']},{','.join(used + [''] * (12 - len(used)))},{pdop:.1f},{rec['hdop']:.1f},{vdop:.1f}")

    for prefix, csats in (("GPGSV", sats),):
        n_msgs = (len(csats) + 3) // 4
        for mi in range(n_msgs):
            parts = []
            for s in csats[mi * 4:(mi + 1) * 4]:
                snr = f"{int(round(s['cn0_dbhz'])):02d}" if s["cn0_dbhz"] >= 1 else ""
                parts.append(f"{s['prn']:02d},{int(round(s['elev_deg'])):02d},{int(round(s['az_deg'])):03d},{snr}")
            bodies.append(f"{prefix},{n_msgs},{mi + 1},{len(csats):02d}," + ",".join(parts))
    return [f"${b}*{nmea_checksum(b)}" for b in bodies]


# ------------------------------------------------------------------ beacon behaviour
def adaptive_tx_interval(batt_pct):
    """The lower the battery, the less often the beacon sends."""
    if batt_pct >= 80.0:
        return 10, "80–100%"
    if batt_pct >= 50.0:
        return 20, "50–80%"
    if batt_pct >= 25.0:
        return 30, "25–50%"
    if batt_pct >= 10.0:
        return 60, "10–25%"
    return 120, "<10% (CRITICAL)"


def _init_constellation() -> list[dict]:
    """GPS satellites only, to keep it simple. The beacon's NEO-8M can also use other systems."""
    rows = [(2, "GPS", 42, 68, 0.015, -0.008, 38.0), (5, "GPS", 125, 48, 0.011, 0.006, 35.0),
            (12, "GPS", 210, 61, -0.012, -0.005, 39.0), (17, "GPS", 292, 37, 0.009, 0.009, 32.0),
            (23, "GPS", 340, 22, 0.013, 0.004, 27.0), (28, "GPS", 168, 14, -0.008, -0.003, 21.0),
            (31, "GPS", 82, 11, 0.007, 0.002, 18.0), (7, "GPS", 62, 54, 0.006, 0.002, 34.0),
            (10, "GPS", 190, 41, -0.007, 0.004, 31.0), (20, "GPS", 258, 29, 0.009, -0.005, 26.0),
            (26, "GPS", 318, 16, 0.005, 0.003, 20.0),
            # these rise during the longer mission
            (15, "GPS", 30, -12, 0.006, 0.009, 36.0), (18, "GPS", 150, -20, -0.005, 0.010, 35.0),
            (24, "GPS", 245, -15, 0.007, 0.009, 34.0)]
    return [dict(zip(("prn", "constellation", "az0", "el0", "daz", "del", "bias_snr"), r)) for r in rows]


def _estimate_hdop_from_geometry(used_sats) -> float:
    """HDOP from where the used satellites are: spread out = small, bunched up = large."""
    if len(used_sats) < 3:
        return 99.9
    rows = []
    for s in used_sats:
        el, az = math.radians(max(5.0, s["elev_deg"])), math.radians(s["az_deg"])
        rows.append([math.cos(el) * math.sin(az), math.cos(el) * math.cos(az), math.sin(el), 1.0])
    A = np.array(rows)
    try:
        Q = np.linalg.inv(A.T @ A + np.eye(4) * 1e-4)
        hdop = math.sqrt(max(0.5, float(Q[0, 0] + Q[1, 1])))
        return round(min(18.0, max(0.85, hdop)), 2)
    except np.linalg.LinAlgError:
        return 6.5


def _rms(values) -> float:
    return float(np.sqrt(np.mean(np.square(values)))) if values else 0.0


# ------------------------------------------------------------------ the mission
def generate_mission(scenario_id="bay_of_bengal_full", model="cv", q_std=0.004, uere_m=5.0, inflate=2.0,
                     gate_chi2=13.8, object_type="fishing_boat", n_particles=500, horizon_hours=4.0, seed=None) -> dict:
    """seed=None plays the standard mission; any other number creates a different random world."""
    sc = SCENARIOS.get(scenario_id, SCENARIOS["bay_of_bengal_full"])
    if seed is not None:
        sc = {**sc, "seed": int(seed)}
    env = MaritimeEnvironment(SCENARIO_ENVS[sc["id"]])            # the forecast the software may use
    sea = HiddenSea(env, np.random.default_rng([sc["seed"], 1]))   # what the sea really does
    cat = OBJECT_CATEGORIES.get(object_type, OBJECT_CATEGORIES["fishing_boat"])
    rng = np.random.default_rng(sc["seed"])
    normal = lambda sd: float(rng.normal(0.0, sd))

    t0_utc = dt.datetime(2026, 12, 30, 4, 30, 0, tzinfo=dt.timezone.utc)
    duration_s, step_s = sc["duration_s"], sc["step_s"]
    n_steps = duration_s // step_s + 1
    ref_lat, ref_lon = sc["start_lat"], sc["start_lon"]
    mlon = meters_per_deg_lon(ref_lat)
    lat_of = lambda y: ref_lat + y / METERS_PER_DEG_LAT
    lon_of = lambda x: ref_lon + x / mlon

    # this vessel's own wind push: a random draw from its category, unknown to the software
    own = np.random.default_rng([sc["seed"], 2])
    a_d, a_c = max(0.0, own.normal(cat["a_d"], cat["sigma_d"])), max(0.0, own.normal(cat["a_c"], cat["sigma_c"]))
    b_d, b_c = own.normal(cat["b_d"], cat["sigma_d"] * 1.5), own.normal(cat["b_c"], cat["sigma_c"] * 1.5)
    side = own.choice([-1.0, 1.0])

    def drift_velocity(field, lat, lon, t, truth):
        """Current + wind push. The software only knows the forecast and the category average."""
        (wu, wv), (cu, cv) = field.wind_at(lat, lon, t), field.current_at(lat, lon, t)
        w = math.hypot(wu, wv) + 1e-6
        ld = a_d * w + b_d if truth else cat["a_d"] * w + cat["b_d"]
        lc = side * (a_c * w + b_c) if truth else 0.0
        return float(cu + ld * wu / w + lc * wv / w), float(cv + ld * wv / w - lc * wu / w)

    constellation = _init_constellation()
    records, nmea_all_lines = [], []
    true_x = true_y = bias_x = bias_y = 0.0
    last_good_lat, last_good_lon, last_fix_t = ref_lat, ref_lon, 0

    kf = MaritimeKalmanFilter(model=model, q_std=q_std, uere_m=uere_m, inflate=inflate, gate_chi2=gate_chi2)
    kf_uninflated = MaritimeKalmanFilter(model=model, q_std=q_std, uere_m=uere_m, inflate=1.0, gate_chi2=gate_chi2)
    doppler_result = simulate_doppler_analysis(max_elev_deg=60.0, carrier_mhz=sc["freq_mhz"], mc_trials=80,
                                               seed=sc["seed"] % 1000)
    raw_gps_errs, raw_hdops, kf_errs, doppler_fused_events = [], [], [], []
    kf_contained_infl = kf_contained_uninfl = gps_valid_count = 0
    batt_pct, seq_num, packets_sent, packets_lost, next_tx = sc["start_batt_pct"], 1000, 0, 0, 0
    outliers_due, outlier_idx, dark_steps = sorted(sc["outlier_steps"]), [], 0

    def contained(snap):
        d = np.array([snap["x_m"] - true_x, snap["y_m"] - true_y])
        return float(d @ np.linalg.solve(np.array(snap["cov2"]), d)) <= 5.9915

    for idx in range(n_steps):
        t_sec = idx * step_s
        ts_utc = t0_utc + dt.timedelta(seconds=t_sec)
        ts_ist = ts_utc + dt.timedelta(hours=5, minutes=30)
        cur_lat, cur_lon = lat_of(true_y), lon_of(true_x)

        # --- the true drift: current + wind push + small random motion
        vx, vy = drift_velocity(sea, cur_lat, cur_lon, t_sec, truth=True)
        true_vx, true_vy = vx + normal(0.04), vy + normal(0.04)
        if idx > 0:
            true_x += true_vx * step_s
            true_y += true_vy * step_s
            cur_lat, cur_lon = lat_of(true_y), lon_of(true_x)
        true_spd = math.hypot(true_vx, true_vy)
        true_hdg = math.degrees(math.atan2(true_vx, true_vy)) % 360.0

        in_dropout = any(s0 <= t_sec <= s1 for s0, s1 in sc["dropout_windows"])

        # --- battery decides how often the beacon sends
        solar_on = sc["solar_peak"] and not 480 <= t_sec <= 780
        batt_pct = max(4.0, min(100.0, batt_pct - (sc["batt_drain_per_min"] - (0.2 if solar_on else 0.0)) * (step_s / 60.0)))
        tx_interval_s, tx_band = adaptive_tx_interval(batt_pct)
        sent = t_sec >= next_tx
        if sent:
            next_tx = t_sec + tx_interval_s
            seq_num += 1
        rssi_dbm = -94.0 - 8.0 * (t_sec / duration_s) + (-11.0 if in_dropout else 0.0) + normal(2.5)
        snr_db = 8.2 - 3.0 * (t_sec / duration_s) + (-5.5 if in_dropout else 0.0) + normal(1.1)
        crc_ok = rng.random() >= (0.14 if in_dropout else PACKET_LOSS) and rssi_dbm > -118.0
        is_outlier = sent and not in_dropout and bool(outliers_due) and idx >= outliers_due[0]
        if is_outlier:
            crc_ok = True                                 # make sure the false jump really arrives
            outlier_idx.append(idx)
            outliers_due.pop(0)
        if idx == 0:
            crc_ok = True
        received = sent and crc_ok
        packets_sent += sent
        packets_lost += sent and not crc_ok

        # --- the sky: which satellites are heard, and which are strong enough to use
        sats, usable_sats = [], []
        for s0 in constellation:
            az = (s0["az0"] + s0["daz"] * t_sec) % 360.0
            el = min(88.0, s0["el0"] + s0["del"] * t_sec)
            if el < 5.0:
                continue                                  # below the horizon
            if in_dropout:
                cn0 = max(6.0, s0["bias_snr"] - 22.0 + normal(2.2))
            else:
                cn0 = max(10.0, min(46.0, s0["bias_snr"] + normal(1.8)))
            heard = cn0 >= 8.0
            entry = {"prn": s0["prn"], "constellation": s0["constellation"], "az_deg": round(az, 1),
                     "elev_deg": round(el, 1), "cn0_dbhz": round(cn0, 1), "heard": heard, "used": False}
            if heard:
                sats.append(entry)
                if cn0 >= 25.0 and el >= 10.0:
                    usable_sats.append(entry)
        usable_sats.sort(key=lambda s: s["cn0_dbhz"], reverse=True)
        has_fix = not in_dropout and len(usable_sats) >= 3
        if has_fix:
            dip = 2 if idx % 23 in (0, 1, 2) else 1 if idx % 13 == 0 else 0
            n_pick = max(4, min(len(usable_sats), 8 - dip))
            for s in usable_sats[:n_pick]:
                s["used"] = True
            sats_used, fix_quality, fix_type = n_pick, 1, 3 if n_pick >= 4 else 2
            hdop = _estimate_hdop_from_geometry(usable_sats[:n_pick])
        else:
            sats_used, fix_quality, fix_type, hdop = 0, 0, 1, 99.9

        # --- the GPS fix: a slowly wandering error plus fresh noise, and sometimes a big false jump
        if has_fix:
            sigma_axis = hdop * uere_m
            bias_x = 0.96 * bias_x + normal(sigma_axis * 0.25)
            bias_y = 0.96 * bias_y + normal(sigma_axis * 0.25)
            noise_x = bias_x + normal(sigma_axis * 0.72)
            noise_y = bias_y + normal(sigma_axis * 0.72)
            if is_outlier:
                noise_x += 175.0 * (1 if idx % 2 == 0 else -1)
                noise_y += 145.0
            meas_x, meas_y = true_x + noise_x, true_y + noise_y
            gps_lat, gps_lon = lat_of(meas_y), lon_of(meas_x)
            last_good_lat, last_good_lon, last_fix_t, stale_age_s = gps_lat, gps_lon, t_sec, 0
        else:
            gps_lat, gps_lon = last_good_lat, last_good_lon
            stale_age_s = t_sec - last_fix_t

        # --- the Kalman filter: guess, then blend with whatever was measured
        if idx > 0:
            # the random-walk model needs a drift speed: use the forecast, never the true speed
            at = kf.snapshot()
            fvx, fvy = drift_velocity(env, lat_of(at["y_m"]), lon_of(at["x_m"]), t_sec, truth=False)
            pred_snap = kf.predict(step_s, drift_vx=fvx, drift_vy=fvy)
            kf_uninflated.predict(step_s, drift_vx=fvx, drift_vy=fvy)
        else:
            pred_snap = kf.snapshot()
        pred_lat, pred_lon = lat_of(pred_snap["y_m"]), lon_of(pred_snap["x_m"])

        doppler_event_here = rejected = reset_flag = False
        mahal_d2, gps_r95_m, gps_r95_eff_m = 0.0, None, None
        dark_steps += not has_fix
        if has_fix and received:
            upd = kf.update_gps(meas_x, meas_y, hdop)
            kf_uninflated.update_gps(meas_x, meas_y, hdop)
            rejected, reset_flag, mahal_d2 = upd["rejected"], upd["reset"], upd["mahalanobis_d2"]
            gps_r95_m, gps_r95_eff_m = upd["gps_r95_raw_m"], upd["gps_r95_eff_m"]
            if not is_outlier:
                raw_gps_errs.append(math.hypot(meas_x - true_x, meas_y - true_y))
                raw_hdops.append(hdop)
        if not has_fix and abs(t_sec - sc["doppler_fix_s"]) < step_s * 0.51:
            # The position the least-squares solver found for this pass. Its mirror-image answer is
            # hundreds of km away, so the last known position is enough to rule it out.
            doppler_event_here = True
            d_err, d_cov = doppler_error_east_north(doppler_result)
            dx_d, dy_d = true_x + float(d_err[0]), true_y + float(d_err[1])
            primary = doppler_result["solution"]["primary"]
            kf.update_doppler(dx_d, dy_d, d_cov)
            kf_uninflated.update_doppler(dx_d, dy_d, d_cov)
            doppler_fused_events.append({
                "t_sec": t_sec, "time_utc": ts_utc.strftime("%H:%M:%S"),
                "lat": round(lat_of(dy_d), 5), "lon": round(lon_of(dx_d), 5),
                "r95_along_m": round(primary["r95_along_km"] * 1000.0, 1),
                "r95_cross_m": round(primary["r95_cross_km"] * 1000.0, 1),
                "error_m": round(float(np.hypot(*d_err)), 1)})

        kf_snap, kf_un_snap = kf.snapshot(), kf_uninflated.snapshot()
        kf_err = math.hypot(kf_snap["x_m"] - true_x, kf_snap["y_m"] - true_y)
        kf_errs.append(kf_err)
        if has_fix and received and not is_outlier:
            gps_valid_count += 1
            kf_contained_infl += contained(kf_snap)
            kf_contained_uninfl += contained(kf_un_snap)

        batt_temp_c = 31.2 + (2.6 if solar_on else -0.4) + normal(0.2)
        latency_s = round(max(0.18, 0.42 + normal(0.08) + (0.25 if doppler_event_here else 0.0)), 2)

        rec = {
            "idx": idx, "t_sec": t_sec, "time_utc": ts_utc.strftime("%H:%M:%S"), "time_ist": ts_ist.strftime("%H:%M:%S"),
            "iso_utc": ts_utc.isoformat(), "beacon_id": sc["beacon_id"], "seq": seq_num, "sos": True,
            "sent": sent, "received": received,
            "mode": "GPS_DEFAULT" if has_fix else "FALLBACK_DOPPLER",
            "true_lat": round(cur_lat, 6), "true_lon": round(cur_lon, 6), "true_speed_ms": round(true_spd, 3),
            "true_heading_deg": round(true_hdg, 1),
            "gps_lat": round(gps_lat, 6), "gps_lon": round(gps_lon, 6), "alt_m": round(1.8 + 0.5 * math.sin(t_sec * 0.18), 1),
            "has_gps_fix": has_fix, "stale_fix": not has_fix and stale_age_s > 0, "stale_age_s": stale_age_s,
            "fix_quality": fix_quality, "fix_type": fix_type, "sats_used": sats_used, "sats_heard": len(sats), "hdop": hdop,
            "sigma_axis_m": round(hdop * uere_m, 2) if has_fix else None, "gps_r95_m": gps_r95_m, "gps_r95_eff_m": gps_r95_eff_m,
            "pred_lat": round(pred_lat, 6), "pred_lon": round(pred_lon, 6), "pred_r95_m": pred_snap["ellipse_95"]["radius_m"],
            "kf_lat": round(lat_of(kf_snap["y_m"]), 6), "kf_lon": round(lon_of(kf_snap["x_m"]), 6),
            "kf_vx_ms": kf_snap["vx_ms"], "kf_vy_ms": kf_snap["vy_ms"], "kf_speed_ms": kf_snap["speed_ms"],
            "kf_heading_deg": kf_snap["heading_deg"], "kf_r95_m": kf_snap["ellipse_95"]["radius_m"],
            "kf_ellipse": kf_snap["ellipse_95"], "kf_cov2": kf_snap["cov2"], "kf_err_m": round(kf_err, 2),
            "rejected": rejected, "reset": reset_flag, "mahalanobis_d2": mahal_d2, "doppler_event": doppler_event_here,
            "battery_pct": round(batt_pct, 1), "battery_v": round(3.32 + 0.88 * (batt_pct / 100.0), 2),
            "battery_temp_c": round(batt_temp_c, 1), "solar_charging": solar_on, "tx_interval_s": tx_interval_s, "tx_band": tx_band,
            "tether_status": "DETACHED" if t_sec >= sc["tether_detach_s"] else "ATTACHED",
            "rssi_dbm": round(rssi_dbm, 1), "snr_db": round(snr_db, 1), "crc_ok": crc_ok, "packets_lost": packets_lost,
            "latency_s": latency_s, "env": env.summary_at(cur_lat, cur_lon, t_sec), "satellites": sats}
        rec["nmea"] = build_nmea_block(rec, sats, ts_utc)
        if received:
            nmea_all_lines.extend(rec["nmea"])
        records.append(rec)

    # ------------------------------------------------------------ drift forecasts
    def forecast(rec, n, seed):
        return run_particle_drift(env=env, start_lat=rec["kf_lat"], start_lon=rec["kf_lon"],
                                  start_cov2_m2=np.array(rec["kf_cov2"]), t0_sec=rec["t_sec"], object_type=object_type,
                                  n_particles=n, horizon_hours=horizon_hours, seed=seed)

    last = records[-1]
    drift_result = forecast(last, n_particles, sc["seed"] % 997)
    mid_rec = records[min(len(records) - 1, sc["doppler_fix_s"] // step_s)]
    drift_blackout = forecast(mid_rec, min(n_particles, 400), (sc["seed"] + 31) % 997)

    # Grade the forecast: let the hidden sea carry the vessel on, then ask if it is inside the search area
    x, y, t, truth_end, targets = true_x, true_y, last["t_sec"], [], [s["elapsed_min"] * 60 for s in drift_result["snapshots"]]
    truth_future = [[round(lat_of(y), 5), round(lon_of(x), 5)]]
    while len(truth_end) < len(targets):
        vx, vy = drift_velocity(sea, lat_of(y), lon_of(x), t, truth=True)
        x, y, t = x + vx * 60.0, y + vy * 60.0, t + 60
        if (t - last["t_sec"]) % 600 == 0:
            truth_future.append([round(lat_of(y), 5), round(lon_of(x), 5)])
        if t - last["t_sec"] >= targets[len(truth_end)] - 1e-6:
            truth_end.append((lat_of(y), lon_of(x)))
    for snap, (la, lo) in zip(drift_result["snapshots"], truth_end):
        snap["true_lat"], snap["true_lon"] = round(la, 5), round(lo, 5)
        snap["true_inside_95"] = inside_polygon(la, lo, snap["hull_95_latlon"])
        snap["miss_distance_km"] = round(math.hypot((la - snap["centroid_lat"]) * METERS_PER_DEG_LAT, (lo - snap["centroid_lon"]) * mlon) / 1000.0, 2)
    drift_result["true_track_after"] = truth_future
    validations_5m = compute_5min_validation(env, records, object_type=object_type, interval_s=300.0)

    lats, lons = [r["true_lat"] for r in records], [r["true_lon"] for r in records]
    lat_pad, lon_pad = 0.08, 0.12
    vector_field = env.vector_field_grid(min(lats) - lat_pad * 0.4, max(lats) + lat_pad * 1.4,
                                         min(lons) - lon_pad * 0.4, max(lons) + lon_pad * 1.4, t_sec=last["t_sec"], nx=7, ny=6)

    # ------------------------------------------------------------ summary and events
    raw_gps_rmse, kf_rmse = _rms(raw_gps_errs), _rms(kf_errs)
    avg_hdop = float(np.mean(raw_hdops)) if raw_hdops else 1.5
    events = [{"type": "dropout", "label": "GPS Dropout (FALLBACK)", "t_start_s": s0, "t_end_s": s1,
               "idx_start": s0 // step_s, "idx_end": s1 // step_s} for s0, s1 in sc["dropout_windows"]]
    events += [{"type": "outlier", "label": "Gated Outlier (red ×)", "t_start_s": o * step_s, "idx": o}
               for o in outlier_idx]
    events.append({"type": "tether", "label": "Tether DETACHED", "t_start_s": sc["tether_detach_s"], "idx": sc["tether_detach_s"] // step_s})
    events.append({"type": "doppler", "label": "LEO Doppler Pass Fusion", "t_start_s": sc["doppler_fix_s"], "idx": sc["doppler_fix_s"] // step_s})
    events += [{"type": "validation", "label": f"5-min Drift Check #{v['cycle']}", "t_start_s": v["t_end_s"], "idx": int(v["t_end_s"] // step_s)}
               for v in validations_5m]
    valid = max(1, gps_valid_count)
    mc = doppler_result["monte_carlo"]
    summary = {
        "data_origin": "SYNTHETIC SIMULATION", "scenario_id": sc["id"], "scenario_name": sc["name"],
        "scenario_description": sc["description"], "total_packets": packets_sent, "gps_valid_packets": gps_valid_count,
        "seconds_without_gps": dark_steps * step_s, "rejected_outliers": kf.total_rejected, "filter_resets": kf.total_resets,
        "doppler_updates": kf.total_doppler_updates, "packets_lost": packets_lost, "avg_hdop": round(avg_hdop, 2),
        "raw_gps_rmse_m": round(raw_gps_rmse, 2), "calibrated_uere_m": round(raw_gps_rmse / max(0.5, avg_hdop), 2),
        "kf_rmse_m": round(kf_rmse, 2), "containment_inflated_pct": round(100.0 * kf_contained_infl / valid, 1),
        "containment_uninflated_pct": round(100.0 * kf_contained_uninfl / valid, 1),
        "stft_pitch_rmse_hz": doppler_result["stft"]["pitch_rmse_hz"], "doppler_only_rmse_km": mc["rmse_km"],
        "doppler_r95_along_km": mc["r95_along_km"], "doppler_r95_cross_km": mc["r95_cross_km"],
        "search_area_95_km2": drift_result["final_area_95_km2"],
        "forecast_inside_95": sum(s["true_inside_95"] for s in drift_result["snapshots"]), "forecast_checks": len(drift_result["snapshots"]),
        "avg_latency_s": round(float(np.mean([r["latency_s"] for r in records])), 2),
        "drift_5m_rms_m": validations_5m[-1]["rolling_rms_m"] if validations_5m else 0.0,
        "freq_band_note": "866 MHz, inside India's licence-exempt 865–868 MHz band, G.S.R. 853(E)"}
    return {
        "scenario": sc, "filter_params": {"model": model, "q_std": q_std, "uere_m": uere_m, "inflate": inflate, "gate_chi2": gate_chi2},
        "object_categories": OBJECT_CATEGORIES, "summary": summary, "events": events, "records": records,
        "doppler": doppler_result, "doppler_fused_events": doppler_fused_events, "drift": drift_result,
        "drift_blackout": drift_blackout, "validations_5m": validations_5m, "vector_field": vector_field,
        "nmea_text": "\n".join(nmea_all_lines)}


CSV_COLUMNS = """idx t_sec time_utc time_ist beacon_id seq sos sent received mode true_lat true_lon true_speed_ms true_heading_deg
gps_lat gps_lon alt_m has_gps_fix stale_fix stale_age_s fix_quality fix_type sats_used sats_heard hdop sigma_axis_m gps_r95_m
gps_r95_eff_m kf_lat kf_lon kf_speed_ms kf_heading_deg kf_r95_m kf_err_m rejected reset mahalanobis_d2 doppler_event
battery_pct battery_v battery_temp_c solar_charging tx_interval_s tether_status rssi_dbm snr_db crc_ok packets_lost latency_s
wind_speed_ms wind_from_deg current_speed_ms current_to_deg sats_detail_json""".split()


def records_to_csv(records) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    w.writeheader()
    for r in records:
        row = {k: r.get(k, "") for k in CSV_COLUMNS}
        for k in ("wind_speed_ms", "wind_from_deg", "current_speed_ms", "current_to_deg"):
            row[k] = r["env"][k]
        row["sats_detail_json"] = json.dumps([{"prn": s["prn"], "sys": s["constellation"], "az": s["az_deg"],
                                               "el": s["elev_deg"], "cn0": s["cn0_dbhz"], "used": s["used"]} for s in r["satellites"]])
        w.writerow(row)
    return buf.getvalue()
