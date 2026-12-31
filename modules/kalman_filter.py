"""
kalman_filter.py - 2-D Kalman filter for a drifting beacon.

Each step:  GUESS (predict)  ->  MEASURE (GPS or satellite Doppler)  ->  BLEND (update)

    sigma_axis = HDOP * sigma_UERE               GPS error per axis, metres
    R          = (inflate * sigma_axis)^2 * I    how much the filter distrusts a fix
    r_95       = 2.4477 * sigma                  radius holding 95% of a 2-D bell curve
"""
from __future__ import annotations

import math

import numpy as np

CHI2_95_2D_SQRT = math.sqrt(5.991464547107979)
CHI2_50_2D_SQRT = math.sqrt(1.3862943611198906)


def ellipse_from_cov(cov2: np.ndarray, scale: float = CHI2_95_2D_SQRT) -> dict:
    """95% ellipse of a 2x2 covariance: half-axes (m), angle (deg from east), equal-area radius."""
    cov2 = 0.5 * (cov2 + cov2.T)
    eigvals, eigvecs = np.linalg.eigh(cov2)
    eigvals = np.maximum(eigvals, 1e-6)
    idx = np.argsort(eigvals)[::-1]
    eigvals, eigvecs = eigvals[idx], eigvecs[:, idx]
    major = float(scale * math.sqrt(eigvals[0]))
    minor = float(scale * math.sqrt(eigvals[1]))
    angle_deg = float(math.degrees(math.atan2(eigvecs[1, 0], eigvecs[0, 0])))
    return {"major_m": round(major, 2), "minor_m": round(minor, 2), "angle_deg": round(angle_deg, 2),
            "radius_m": round(float(math.sqrt(major * minor)), 2)}


class MaritimeKalmanFilter:
    """
    model "cv": constant velocity, state [east, north, east speed, north speed]
    model "rw": random walk plus a supplied drift speed, state [east, north]
    Positions are metres from the mission start point.
    """

    def __init__(self, model: str = "cv", q_std: float = 0.004, uere_m: float = 5.0, inflate: float = 2.0,
                 gate_chi2: float = 13.8, max_consecutive_rejects: int = 5):
        if model not in ("cv", "rw"):
            raise ValueError(f"Unknown model {model!r}; expected 'cv' or 'rw'")
        self.model = model
        self.q_std = float(q_std)
        self.uere_m = float(uere_m)
        self.inflate = float(inflate)
        self.gate_chi2 = float(gate_chi2)
        self.max_consecutive_rejects = int(max_consecutive_rejects)
        self.initialized = False
        self.x = self.P = None
        self.consecutive_rejects = 0
        self.total_rejected = self.total_resets = 0
        self.total_gps_updates = self.total_doppler_updates = self.total_silence_steps = 0

    def reset(self, x_m, y_m, sigma_m, vx=0.0, vy=0.0) -> None:
        if self.model == "cv":
            self.x = np.array([x_m, y_m, vx, vy], dtype=float)
            self.P = np.diag([sigma_m ** 2, sigma_m ** 2, 2.25, 2.25])
        else:
            self.x = np.array([x_m, y_m], dtype=float)
            self.P = np.diag([sigma_m ** 2, sigma_m ** 2])
        self.initialized = True
        self.consecutive_rejects = 0

    def predict(self, dt, drift_vx=0.0, drift_vy=0.0) -> dict:
        """GUESS: move the estimate forward and let its uncertainty grow."""
        if not self.initialized or dt <= 0:
            return self.snapshot()
        if self.model == "cv":
            F = np.array([[1.0, 0.0, dt, 0.0], [0.0, 1.0, 0.0, dt], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]])
            qa = max(1e-6, (self.q_std * 2.5) ** 2)
            Q_1d = qa * np.array([[dt ** 3 / 3.0, dt ** 2 / 2.0], [dt ** 2 / 2.0, dt]])
            Q = np.zeros((4, 4))
            Q[np.ix_([0, 2], [0, 2])] = Q_1d
            Q[np.ix_([1, 3], [1, 3])] = Q_1d
            self.x = F @ self.x
            self.P = F @ self.P @ F.T + Q
        else:
            u = np.array([drift_vx * dt, drift_vy * dt], dtype=float)
            qp = max(1e-4, (self.q_std * 45.0) ** 2) * dt
            self.x = self.x + u
            self.P = self.P + np.eye(2) * qp
        self.P = 0.5 * (self.P + self.P.T)
        return self.snapshot()

    def _H(self) -> np.ndarray:
        if self.model == "cv":
            return np.array([[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0]])
        return np.eye(2)

    def _blend(self, z, H, R, innov, S) -> None:
        """Kalman update in the Joseph form, which keeps P symmetric and positive."""
        K = self.P @ H.T @ np.linalg.inv(S)
        I_KH = np.eye(self.P.shape[0]) - K @ H
        self.x = self.x + K @ innov
        self.P = I_KH @ self.P @ I_KH.T + K @ R @ K.T
        self.P = 0.5 * (self.P + self.P.T)

    def update_gps(self, z_x, z_y, hdop) -> dict:
        """MEASURE + BLEND with a GPS fix. Impossible jumps are rejected by the gate."""
        sigma_raw = max(0.5, hdop * self.uere_m)
        sigma_eff = sigma_raw * self.inflate
        R = np.eye(2) * sigma_eff ** 2

        def result(accepted, reset, d2):
            return {"accepted": accepted, "rejected": not accepted, "reset": reset, "mahalanobis_d2": d2,
                    "gps_sigma_raw_m": round(sigma_raw, 2),
                    "gps_r95_raw_m": round(CHI2_95_2D_SQRT * sigma_raw, 2),
                    "gps_r95_eff_m": round(CHI2_95_2D_SQRT * sigma_eff, 2)}

        if not self.initialized:
            self.reset(z_x, z_y, sigma_eff)
            self.total_gps_updates += 1
            return result(True, True, 0.0)

        H = self._H()
        z = np.array([z_x, z_y], dtype=float)
        innov = z - H @ self.x
        S = H @ self.P @ H.T + R
        d2 = float(innov.T @ np.linalg.solve(S, innov))      # squared distance, in "sigmas"

        if self.gate_chi2 > 0 and d2 > self.gate_chi2:
            self.consecutive_rejects += 1
            self.total_rejected += 1
            did_reset = False
            if self.consecutive_rejects >= self.max_consecutive_rejects:
                self.reset(z_x, z_y, sigma_eff)              # five in a row: the filter was wrong, start again
                self.total_resets += 1
                did_reset = True
            return result(did_reset, did_reset, round(d2, 2))

        self.consecutive_rejects = 0
        self._blend(z, H, R, innov, S)
        self.total_gps_updates += 1
        return result(True, False, round(d2, 2))

    def update_doppler(self, z_x, z_y, cov2) -> dict:
        """MEASURE + BLEND with a satellite Doppler position and its (long, thin) error ellipse."""
        if not self.initialized:
            self.reset(z_x, z_y, float(math.sqrt(max(np.linalg.eigvalsh(cov2)))))
            self.total_doppler_updates += 1
            return {"accepted": True, "rejected": False, "reset": True}
        H = self._H()
        z = np.array([z_x, z_y], dtype=float)
        R = 0.5 * (cov2 + cov2.T)
        innov = z - H @ self.x
        S = H @ self.P @ H.T + R
        d2 = float(innov.T @ np.linalg.solve(S, innov))
        self._blend(z, H, R, innov, S)
        self.total_doppler_updates += 1
        return {"accepted": True, "rejected": False, "reset": False, "mahalanobis_d2": round(d2, 2)}

    def snapshot(self) -> dict:
        """The estimate as plain numbers, ready for JSON."""
        if not self.initialized:
            return {"x_m": 0.0, "y_m": 0.0, "vx_ms": 0.0, "vy_ms": 0.0, "speed_ms": 0.0, "heading_deg": 0.0,
                    "cov2": [[100.0, 0.0], [0.0, 100.0]],
                    "ellipse_95": {"major_m": 24.5, "minor_m": 24.5, "angle_deg": 0.0, "radius_m": 24.5}}
        cov2 = self.P[:2, :2]
        vx, vy = (float(self.x[2]), float(self.x[3])) if self.model == "cv" else (0.0, 0.0)
        spd = math.hypot(vx, vy)
        hdg = math.degrees(math.atan2(vx, vy)) % 360.0 if spd > 1e-4 else 0.0
        return {"x_m": round(float(self.x[0]), 2), "y_m": round(float(self.x[1]), 2),
                "vx_ms": round(vx, 3), "vy_ms": round(vy, 3), "speed_ms": round(spd, 3), "heading_deg": round(hdg, 1),
                "cov2": [[float(cov2[0, 0]), float(cov2[0, 1])], [float(cov2[1, 0]), float(cov2[1, 1])]],
                "ellipse_95": ellipse_from_cov(cov2, CHI2_95_2D_SQRT)}
