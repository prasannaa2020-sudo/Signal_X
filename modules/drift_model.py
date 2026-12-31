"""
drift_model.py - particle cloud that answers "where could the target be in N hours?"

Method after Breivik & Allen (2008):
  * hundreds of particles start inside the Kalman filter's uncertainty oval
  * every particle is carried by the surface current plus a wind push called leeway:
        leeway speed = a * wind speed + b      (separate downwind and crosswind a, b per object)
  * every particle gets slightly different a, b and a fixed left or right side of the wind
  * every particle also gets its own guess of how wrong the wind and current forecast is
  * small random changes in wind and current are added at each step (Brownian motion)
  * the search area is the outline around the innermost 95% of particles
"""
from __future__ import annotations

import math

import numpy as np
from scipy.spatial import ConvexHull

from environment import CURRENT_ERROR_MS, WIND_ERROR_MS, MaritimeEnvironment

# Illustrative starting coefficients. Replace with values measured for the real beacon.
OBJECT_CATEGORIES: dict[str, dict] = {
    "fishing_boat": {
        "label": "Fishing Boat (disabled, ~10 m)",
        "a_d": 0.037, "b_d": 0.02, "sigma_d": 0.008, "a_c": 0.011, "b_c": 0.01, "sigma_c": 0.006,
        "notes": "Typical small coastal craft (synthetic starting coeffs)"},
    "life_raft": {
        "label": "Life Raft (unballasted, 4–6 person)",
        "a_d": 0.048, "b_d": 0.06, "sigma_d": 0.012, "a_c": 0.015, "b_c": 0.015, "sigma_c": 0.008,
        "notes": "Higher windage and crosswind divergence"},
    "piw": {
        "label": "Person in Water (PIW, vertical)",
        "a_d": 0.012, "b_d": 0.03, "sigma_d": 0.004, "a_c": 0.003, "b_c": 0.005, "sigma_c": 0.002,
        "notes": "Dominated by surface ocean current (~0.5 m)"},
    "beacon_buoy": {
        "label": "Floating Emergency Beacon (detached)",
        "a_d": 0.021, "b_d": 0.015, "sigma_d": 0.005, "a_c": 0.005, "b_c": 0.004, "sigma_c": 0.003,
        "notes": "Low profile waterproof float enclosure"},
}

METERS_PER_DEG_LAT = 111320.0


def meters_per_deg_lon(lat_deg: float) -> float:
    return METERS_PER_DEG_LAT * math.cos(math.radians(lat_deg))


def _polygon_area_km2(coords_xy_m: np.ndarray) -> float:
    if len(coords_xy_m) < 3:
        return 0.0
    x, y = coords_xy_m[:, 0], coords_xy_m[:, 1]
    area_m2 = 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
    return float(area_m2 / 1e6)


def _hull_polygon_latlon(xy_m, ref_lat, ref_lon, percentile=95.0):
    """Outline and area (km^2) around the innermost `percentile`% of the particles."""
    if len(xy_m) < 5:
        return [], 0.0
    center = np.median(xy_m, axis=0)
    dists = np.linalg.norm(xy_m - center, axis=1)
    inner = xy_m[dists <= np.percentile(dists, percentile)]
    if len(inner) < 4:
        inner = xy_m
    verts = inner[ConvexHull(inner).vertices]
    mlon = meters_per_deg_lon(ref_lat)
    poly_ll = [[round(ref_lat + float(p[1]) / METERS_PER_DEG_LAT, 5), round(ref_lon + float(p[0]) / mlon, 5)]
               for p in verts]
    return poly_ll, _polygon_area_km2(verts)


def run_particle_drift(env: MaritimeEnvironment, start_lat, start_lon, start_cov2_m2, t0_sec,
                       object_type="fishing_boat", n_particles=500, horizon_hours=4.0, dt_sec=60.0,
                       wind_rw_std_ms=0.08, curr_rw_std_ms=0.015, seed=7) -> dict:
    cat = OBJECT_CATEGORIES.get(object_type, OBJECT_CATEGORIES["fishing_boat"])
    rng = np.random.default_rng(seed)

    # 1. start inside the Kalman oval
    cov2 = 0.5 * (start_cov2_m2 + start_cov2_m2.T)
    eigvals, eigvecs = np.linalg.eigh(cov2)
    cov_safe = eigvecs @ np.diag(np.maximum(eigvals, 25.0)) @ eigvecs.T
    xy = rng.multivariate_normal(mean=[0.0, 0.0], cov=cov_safe, size=n_particles)

    # 2. every particle gets its own leeway numbers
    a_d = np.maximum(0.0, rng.normal(cat["a_d"], cat["sigma_d"], size=n_particles))
    b_d = rng.normal(cat["b_d"], cat["sigma_d"] * 1.5, size=n_particles)
    a_c = np.maximum(0.0, rng.normal(cat["a_c"], cat["sigma_c"], size=n_particles))
    b_c = rng.normal(cat["b_c"], cat["sigma_c"] * 1.5, size=n_particles)
    side_sign = rng.choice([-1.0, 1.0], size=n_particles)
    wind_pert = rng.normal(0.0, WIND_ERROR_MS, size=(n_particles, 2))      # "what if the forecast is wrong?"
    curr_pert = rng.normal(0.0, CURRENT_ERROR_MS, size=(n_particles, 2))

    total_sec = int(horizon_hours * 3600.0)
    steps = max(1, int(total_sec / dt_sec))
    snapshot_targets_s = sorted({int(h * 3600) for h in (0.25, 0.5, 1.0, 2.0, 3.0, 4.0, 6.0) if h <= horizon_hours + 1e-6})
    if total_sec not in snapshot_targets_s:
        snapshot_targets_s.append(total_sec)

    mlon = meters_per_deg_lon(start_lat)
    snapshots = []
    centroid_track = [[round(start_lat, 5), round(start_lon, 5)]]
    sqrt_dt = math.sqrt(dt_sec)

    def to_ll(x, y):
        return [round(start_lat + float(y) / METERS_PER_DEG_LAT, 5), round(start_lon + float(x) / mlon, 5)]

    # 3. push everything forward in small steps
    for step in range(1, steps + 1):
        t_cur = t0_sec + step * dt_sec
        c_lat = start_lat + float(np.mean(xy[:, 1])) / METERS_PER_DEG_LAT
        c_lon = start_lon + float(np.mean(xy[:, 0])) / mlon
        wu, wv = env.wind_at(c_lat, c_lon, t_cur)
        cu, cv = env.current_at(c_lat, c_lon, t_cur)
        wind_pert += rng.normal(0.0, wind_rw_std_ms * sqrt_dt / 65.0, size=(n_particles, 2))
        curr_pert += rng.normal(0.0, curr_rw_std_ms * sqrt_dt / 35.0, size=(n_particles, 2))

        w_u, w_v = wu + wind_pert[:, 0], wv + wind_pert[:, 1]
        w_spd = np.hypot(w_u, w_v) + 1e-6
        dw_x, dw_y = w_u / w_spd, w_v / w_spd            # downwind direction
        cw_x, cw_y = w_v / w_spd, -w_u / w_spd           # crosswind direction
        ld = a_d * w_spd + b_d
        lc = side_sign * (a_c * w_spd + b_c)
        xy[:, 0] += (cu + curr_pert[:, 0] + ld * dw_x + lc * cw_x) * dt_sec
        xy[:, 1] += (cv + curr_pert[:, 1] + ld * dw_y + lc * cw_y) * dt_sec

        elapsed_s = int(step * dt_sec)
        c_dx, c_dy = float(np.mean(xy[:, 0])), float(np.mean(xy[:, 1]))
        if step % max(1, steps // 24) == 0 or elapsed_s in snapshot_targets_s:
            centroid_track.append(to_ll(c_dx, c_dy))
        if any(abs(elapsed_s - tgt) < dt_sec * 0.51 for tgt in snapshot_targets_s):
            poly95, area95 = _hull_polygon_latlon(xy, start_lat, start_lon, percentile=95.0)
            poly50, area50 = _hull_polygon_latlon(xy, start_lat, start_lon, percentile=50.0)
            sample_idx = np.linspace(0, n_particles - 1, min(n_particles, 260), dtype=int)
            snapshots.append({
                "elapsed_min": round(elapsed_s / 60.0, 1), "elapsed_h": round(elapsed_s / 3600.0, 2),
                "centroid_lat": to_ll(c_dx, c_dy)[0], "centroid_lon": to_ll(c_dx, c_dy)[1],
                "drift_distance_km": round(math.hypot(c_dx, c_dy) / 1000.0, 2),
                "area_95_km2": round(area95, 3), "area_50_km2": round(area50, 3),
                "hull_95_latlon": poly95, "hull_50_latlon": poly50,
                "particles_latlon": [to_ll(xy[i, 0], xy[i, 1]) for i in sample_idx]})

    final_area = snapshots[-1]["area_95_km2"] if snapshots else 0.0
    return {
        "object_type": object_type, "object_label": cat["label"],
        "leeway_params": {"a_downwind": cat["a_d"], "b_downwind": cat["b_d"], "a_crosswind": cat["a_c"],
                          "b_crosswind": cat["b_c"], "sigma_d": cat["sigma_d"], "sigma_c": cat["sigma_c"],
                          "notes": cat["notes"]},
        "n_particles": n_particles, "horizon_hours": horizon_hours,
        "start_lat": round(start_lat, 5), "start_lon": round(start_lon, 5),
        "centroid_track": centroid_track, "snapshots": snapshots,
        "final_area_95_km2": final_area}


def compute_5min_validation(env, records, object_type="fishing_boat", interval_s=300.0) -> list[dict]:
    """About every 5 minutes: compare where the drift formula said it would be with the next GPS fix."""
    cat = OBJECT_CATEGORIES.get(object_type, OBJECT_CATEGORIES["fishing_boat"])
    checkpoints, next_t = [], records[0]["t_sec"]
    for rec in records:
        if rec["t_sec"] >= next_t and rec["received"] and rec["has_gps_fix"] and not rec["rejected"]:
            checkpoints.append(rec)
            next_t = rec["t_sec"] + interval_s

    validations, cum_err = [], []
    for i in range(len(checkpoints) - 1):
        a, b = checkpoints[i], checkpoints[i + 1]
        dt = max(1.0, b["t_sec"] - a["t_sec"])
        if dt > 2 * interval_s:
            continue                                      # a GPS blackout lies between: not a 5-minute check
        wu, wv = env.wind_at(a["gps_lat"], a["gps_lon"], a["t_sec"])
        cu, cv = env.current_at(a["gps_lat"], a["gps_lon"], a["t_sec"])
        w_spd = math.hypot(wu, wv) + 1e-6
        ld = cat["a_d"] * w_spd + cat["b_d"]
        pred_dx = (cu + ld * (wu / w_spd)) * dt
        pred_dy = (cv + ld * (wv / w_spd)) * dt
        mlon = meters_per_deg_lon(a["gps_lat"])
        act_dx = (b["gps_lon"] - a["gps_lon"]) * mlon
        act_dy = (b["gps_lat"] - a["gps_lat"]) * METERS_PER_DEG_LAT
        err_m = math.hypot(pred_dx - act_dx, pred_dy - act_dy)
        cum_err.append(err_m)
        pred_brg = math.degrees(math.atan2(pred_dx, pred_dy)) % 360.0
        act_brg = math.degrees(math.atan2(act_dx, act_dy)) % 360.0
        validations.append({
            "cycle": len(validations) + 1, "t_start_s": a["t_sec"], "t_end_s": b["t_sec"], "time_utc": b["time_utc"],
            "start_lat": round(a["gps_lat"], 5), "start_lon": round(a["gps_lon"], 5),
            "pred_lat": round(a["gps_lat"] + pred_dy / METERS_PER_DEG_LAT, 5),
            "pred_lon": round(a["gps_lon"] + pred_dx / mlon, 5),
            "actual_lat": round(b["gps_lat"], 5), "actual_lon": round(b["gps_lon"], 5),
            "pred_disp_m": round(math.hypot(pred_dx, pred_dy), 1), "actual_disp_m": round(math.hypot(act_dx, act_dy), 1),
            "pred_bearing_deg": round(pred_brg, 1), "actual_bearing_deg": round(act_brg, 1),
            "bearing_err_deg": round(abs((pred_brg - act_brg + 180.0) % 360.0 - 180.0), 1),
            "error_m": round(err_m, 1),
            "rolling_rms_m": round(math.sqrt(sum(e * e for e in cum_err) / len(cum_err)), 1)})
    return validations


def inside_polygon(lat, lon, poly) -> bool:
    """Is a point inside an outline? (counts how often a line to the east crosses the edge)"""
    inside = False
    for (la1, lo1), (la2, lo2) in zip(poly, poly[1:] + poly[:1]):
        if (la1 > lat) != (la2 > lat) and lon < (lo2 - lo1) * (lat - la1) / (la2 - la1) + lo1:
            inside = not inside
    return inside
