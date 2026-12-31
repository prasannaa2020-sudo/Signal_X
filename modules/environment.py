"""
environment.py - synthetic wind and surface current for the Bay of Bengal.

    wind_at(lat, lon, t_sec)    -> (u_east, v_north) in m/s
    current_at(lat, lon, t_sec) -> (u_east, v_north) in m/s

MaritimeEnvironment is the FORECAST the rescue software is given.
HiddenSea is what the sea REALLY does in the simulation: the forecast plus an error the software
never sees. Without that error the drift forecast would look better than any real one could.

In December the Bay of Bengal wind blows from the north-east and the coastal current runs south,
so all scenarios drift roughly south-west.

Weather reports say where wind comes FROM; ocean charts say where water goes TO.
Both conventions are handled in the small helper functions below.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Assumed size of the forecast error per axis (1 sigma). Replace with a real forecast comparison.
WIND_ERROR_MS = 1.5
CURRENT_ERROR_MS = 0.06


def from_bearing_to_uv(speed_ms: float, dir_from_deg: float) -> tuple[float, float]:
    """Wind given by the bearing it blows FROM -> (east, north) velocity."""
    rad = math.radians(dir_from_deg)
    return -speed_ms * math.sin(rad), -speed_ms * math.cos(rad)


def to_bearing_to_uv(speed_ms: float, dir_to_deg: float) -> tuple[float, float]:
    """Current given by the bearing it flows TO -> (east, north) velocity."""
    rad = math.radians(dir_to_deg)
    return speed_ms * math.sin(rad), speed_ms * math.cos(rad)


def uv_to_speed_to_bearing(u: float, v: float) -> tuple[float, float]:
    """Return (speed, bearing it moves TO)."""
    return math.hypot(u, v), math.degrees(math.atan2(u, v)) % 360.0


def uv_to_speed_from_bearing(u: float, v: float) -> tuple[float, float]:
    """Return (speed, bearing it comes FROM)."""
    speed, to_deg = uv_to_speed_to_bearing(u, v)
    return speed, (to_deg + 180.0) % 360.0


@dataclass
class EnvironmentConfig:
    """Synthetic wind and current profile (Bay of Bengal off Chennai)."""
    name: str = "Bay of Bengal (NE Monsoon Drift)"
    base_wind_speed_ms: float = 8.5
    base_wind_from_deg: float = 45.0
    wind_gust_amp_ms: float = 1.4
    wind_gust_period_s: float = 5400.0
    wind_veer_deg: float = 10.0

    base_current_speed_ms: float = 0.55
    base_current_to_deg: float = 205.0
    tide_amp_ms: float = 0.18
    tide_period_s: float = 44714.0        # M2 tide, 12.42 hours
    tide_axis_deg: float = 110.0

    spatial_shear_scale: float = 0.08
    ref_lat: float = 13.08
    ref_lon: float = 80.72
    source: str = "Synthetic forecast"


SCENARIO_ENVS: dict[str, EnvironmentConfig] = {
    "bay_of_bengal_full": EnvironmentConfig(
        name="Bay of Bengal — North-East Monsoon",
        base_wind_speed_ms=8.5, base_wind_from_deg=45.0, wind_gust_amp_ms=1.4,
        base_current_speed_ms=0.55, base_current_to_deg=205.0, tide_amp_ms=0.18),
    "gps_dropout_doppler": EnvironmentConfig(
        name="Bay of Bengal — Calm Shelf Drift",
        base_wind_speed_ms=5.8, base_wind_from_deg=35.0, wind_gust_amp_ms=0.9,
        base_current_speed_ms=0.42, base_current_to_deg=195.0, tide_amp_ms=0.14),
    "low_battery_storm": EnvironmentConfig(
        name="Bay of Bengal — Squall / Heavy Leeway",
        base_wind_speed_ms=15.5, base_wind_from_deg=50.0, wind_gust_amp_ms=3.2,
        wind_gust_period_s=2700.0, wind_veer_deg=18.0,
        base_current_speed_ms=0.88, base_current_to_deg=212.0, tide_amp_ms=0.26),
}


class MaritimeEnvironment:
    """Wind and current at any (lat, lon, time)."""

    def __init__(self, config: EnvironmentConfig | None = None):
        self.cfg = config or EnvironmentConfig()

    def wind_at(self, lat: float, lon: float, t_sec: float) -> tuple[float, float]:
        c = self.cfg
        dlat, dlon = lat - c.ref_lat, lon - c.ref_lon
        phase = 2.0 * math.pi * t_sec / c.wind_gust_period_s
        speed = (c.base_wind_speed_ms + c.wind_gust_amp_ms * math.sin(phase)
                 + 0.4 * c.spatial_shear_scale * math.sin(dlon * 15.0 + dlat * 10.0) * c.base_wind_speed_ms)
        speed = max(0.5, speed)
        dir_from = c.base_wind_from_deg + c.wind_veer_deg * math.sin(phase * 0.65 + 0.4)
        return from_bearing_to_uv(speed, dir_from)

    def current_at(self, lat: float, lon: float, t_sec: float) -> tuple[float, float]:
        c = self.cfg
        dlat, dlon = lat - c.ref_lat, lon - c.ref_lon
        ub, vb = to_bearing_to_uv(c.base_current_speed_ms, c.base_current_to_deg)
        tide_phase = 2.0 * math.pi * t_sec / c.tide_period_s + 0.8
        ut, vt = to_bearing_to_uv(c.tide_amp_ms * math.sin(tide_phase), c.tide_axis_deg)
        eddy_u = c.spatial_shear_scale * 0.25 * math.cos(dlat * 18.0) - 0.04 * math.sin(dlon * 22.0)
        eddy_v = c.spatial_shear_scale * 0.25 * math.sin(dlon * 18.0) + 0.04 * math.cos(dlat * 22.0)
        return ub + ut + eddy_u, vb + vt + eddy_v

    def vector_field_grid(self, lat_min, lat_max, lon_min, lon_max, t_sec, nx: int = 7, ny: int = 6) -> list[dict]:
        """Wind and current arrows for the map."""
        pts = []
        for iy in range(ny):
            lat = lat_min + (lat_max - lat_min) * (iy + 0.5) / ny
            for ix in range(nx):
                lon = lon_min + (lon_max - lon_min) * (ix + 0.5) / nx
                wu, wv = self.wind_at(lat, lon, t_sec)
                cu, cv = self.current_at(lat, lon, t_sec)
                w_spd, w_from = uv_to_speed_from_bearing(wu, wv)
                _, w_to = uv_to_speed_to_bearing(wu, wv)
                c_spd, c_to = uv_to_speed_to_bearing(cu, cv)
                pts.append({
                    "lat": round(lat, 5), "lon": round(lon, 5),
                    "wind_u": round(wu, 3), "wind_v": round(wv, 3), "wind_speed_ms": round(w_spd, 2),
                    "wind_from_deg": round(w_from, 1), "wind_to_deg": round(w_to, 1),
                    "curr_u": round(cu, 3), "curr_v": round(cv, 3), "curr_speed_ms": round(c_spd, 3),
                    "curr_to_deg": round(c_to, 1)})
        return pts

    def summary_at(self, lat: float, lon: float, t_sec: float) -> dict:
        wu, wv = self.wind_at(lat, lon, t_sec)
        cu, cv = self.current_at(lat, lon, t_sec)
        w_spd, w_from = uv_to_speed_from_bearing(wu, wv)
        _, w_to = uv_to_speed_to_bearing(wu, wv)
        c_spd, c_to = uv_to_speed_to_bearing(cu, cv)
        return {
            "source": self.cfg.source, "name": self.cfg.name,
            "wind_u_ms": round(wu, 3), "wind_v_ms": round(wv, 3),
            "wind_speed_ms": round(w_spd, 2), "wind_speed_kt": round(w_spd * 1.94384, 2),
            "wind_from_deg": round(w_from, 1), "wind_to_deg": round(w_to, 1),
            "current_u_ms": round(cu, 3), "current_v_ms": round(cv, 3),
            "current_speed_ms": round(c_spd, 3), "current_speed_kt": round(c_spd * 1.94384, 2),
            "current_to_deg": round(c_to, 1),
            "tide_phase_deg": round(360.0 * t_sec / self.cfg.tide_period_s % 360.0, 1)}


class HiddenSea(MaritimeEnvironment):
    """The true sea: the forecast plus a constant error that only the simulation knows."""

    def __init__(self, forecast: MaritimeEnvironment, rng):
        super().__init__(forecast.cfg)
        self.wind_err = rng.normal(0.0, WIND_ERROR_MS, 2)
        self.curr_err = rng.normal(0.0, CURRENT_ERROR_MS, 2)

    def wind_at(self, lat, lon, t_sec):
        u, v = super().wind_at(lat, lon, t_sec)
        return u + float(self.wind_err[0]), v + float(self.wind_err[1])

    def current_at(self, lat, lon, t_sec):
        u, v = super().current_at(lat, lon, t_sec)
        return u + float(self.curr_err[0]), v + float(self.curr_err[1])
