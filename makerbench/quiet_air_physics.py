"""QUIET AIR. Two-dimensional vent network, SI units internally."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from scipy import sparse

PITCH_MM = 20
BANDS = (63, 125, 250, 500, 1000, 2000)
CD = 0.62
INTERNAL_K = 0.06
RETURN_M2 = 0.05
RHO = 1.2
ROOM_M2 = 12
# Relative octave powers, duration scale in seconds and moving-line energy fraction.
EVENTS = {
    "rumble": ((10, 6, 3, 1, 0.4, 0.1), 13, 0),
    "rush": ((0.2, 0.5, 2, 5, 10, 6), 6, 0),
    "sweep": ((1, 2, 5, 10, 5, 1), 9, 0.6),
}
TIME = np.arange(-30, 31)
LINE_HZ = 500 - 110 * np.tanh(TIME / 5)


@dataclass
class Network:
    """Each row of incidence takes a pressure difference across an internal face."""

    incidence: sparse.csr_matrix
    inlet: np.ndarray
    outlet: np.ndarray
    walls: np.ndarray
    face_m2: float

    @classmethod
    def from_air(cls, air, width_mm):
        from scipy import ndimage, sparse

        # Only components touching BOTH reservoirs can carry power or net flow.
        labels, _ = ndimage.label(air)
        live = set(labels[0]).intersection(labels[-1]) - {0}
        mask = np.isin(labels, list(live))
        x, z = np.nonzero(mask)
        n = len(x)
        index = np.full_like(labels, -1)
        index[x, z] = np.arange(n)
        pairs = []
        for grid in (index, index.T):
            a, b = grid[:-1], grid[1:]
            both = (a >= 0) & (b >= 0)
            pairs.append(np.column_stack((a[both], b[both])))
        edges = np.vstack(pairs)
        rows = np.repeat(np.arange(len(edges)), 2)
        incidence = sparse.csr_matrix(
            (np.tile([1.0, -1.0], len(edges)), (rows, edges.ravel())), shape=(len(edges), n)
        )
        inlet, outlet = x == 0, x == air.shape[0] - 1
        walls = 4 - np.bincount(edges.ravel(), minlength=n) - inlet - outlet
        return cls(incidence, inlet, outlet, walls, PITCH_MM * width_mm * 1e-6)

    def effective_area(self):
        """Solve for normalized pressures with quadratic losses. Unit upstream head."""
        from scipy import sparse
        from scipy.sparse.linalg import spsolve

        if not self.inlet.any():
            return 0.0
        ports = self.inlet | self.outlet
        matrix = sparse.vstack((self.incidence, sparse.eye(len(ports), format="csr")[ports]), format="csr")
        upstream = np.r_[np.zeros(self.incidence.shape[0]), self.inlet[ports]]
        resistance = np.where(np.arange(len(upstream)) < self.incidence.shape[0], INTERNAL_K, 0.5 / CD**2)
        # Damped Newton on continuity. Smooth the square root near stagnant faces.
        pressure = np.full(len(ports), 0.5)
        for _ in range(100):
            drop = matrix @ pressure - upstream
            conductance = (drop**2 + 1e-20) ** -0.25 / np.sqrt(resistance)
            flux = drop * conductance
            residual = matrix.T @ flux
            if np.linalg.norm(residual, np.inf) < 1e-8:
                into = -flux[upstream == 1].sum()
                out = flux[-ports.sum() :][self.outlet[ports]].sum()
                if not (
                    0 < into <= math.sqrt(self.inlet.sum() * self.outlet.sum()) * CD
                    and abs(into - out) < 1e-6
                ):
                    raise ArithmeticError("Unbalanced port flow")
                return float(into * self.face_m2)
            slope = conductance * (1 - 0.5 * drop**2 / (drop**2 + 1e-20))
            jacobian = matrix.T @ sparse.diags(slope) @ matrix
            pressure -= 0.6 * spsolve(jacobian, residual)
        raise ArithmeticError("Unresolved pressure balance")

    def spectrum(self, admittance, samples=24):
        """Transmitted areas from a cell-centred Helmholtz balance with matched ports."""
        from scipy import sparse
        from scipy.sparse.linalg import spsolve

        laplace = (self.incidence.T @ self.incidence).tocsc()
        ports = self.inlet | self.outlet

        def area(hz, loss):
            if not self.inlet.any():
                return 0.0
            kh = 2 * math.pi * hz * PITCH_MM / 343000
            # Exact outgoing continuation for the discrete one-dimensional stencil.
            phase = 2 * math.asin(kh / 2)
            boundary = 1 - np.exp(-1j * phase)
            diag = -(kh**2) + boundary * ports + 1j * kh * loss * self.walls
            incident = 2j * math.sin(phase) * self.inlet
            system = laplace + sparse.diags(diag, format="csc")
            p = spsolve(system, incident)
            power = float(np.sum(abs(p[self.outlet]) ** 2))
            reflected = float(np.sum(abs(p[self.inlet] - 1) ** 2))
            absorbed = float(kh * loss * (self.walls @ abs(p) ** 2) / math.sin(phase))
            if not math.isclose(power + reflected + absorbed, self.inlet.sum(), abs_tol=1e-6):
                raise ArithmeticError("Unbalanced acoustic energy")
            return power * self.face_m2

        factors = 2 ** ((np.arange(samples) + 0.5) / samples - 0.5)
        bands = [np.mean([area(f * r, y) for r in factors]) for f, y in zip(BANDS, admittance, strict=True)]
        line = [area(hz, admittance[3]) for hz in LINE_HZ]
        return np.array(bands), np.array(line)


def flow(effective_m2, seam_m2, drive_pa):
    """Parallel leakage and vent in series with a common return. Signed flow."""
    bypass = CD * seam_m2
    dp = drive_pa / (1 + ((effective_m2 + bypass) / RETURN_M2) ** 2)
    speed = math.copysign(math.sqrt(2 * abs(dp) / RHO), dp)
    return {"main_lps": 1000 * effective_m2 * speed, "leak_lps": 1000 * bypass * speed, "local_pa": dp}


def matched_opening(target_lps, seam_m2, drive_pa, frame_m2):
    """Size an unlined plain opening by bisection on delivered flow."""
    if target_lps == 0:
        return 0.0
    low, high = 0.0, frame_m2
    for _ in range(48):
        mid = (low + high) / 2
        if flow(CD * mid, seam_m2, drive_pa)["main_lps"] < target_lps:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def events(bands_m2, line_m2):
    """Single-event levels. Peak and Leq include the room floor. SEL excludes it."""
    result = {}
    floor = 10**2.5
    for name, (weights, duration, fraction) in EVENTS.items():
        broadband = np.average(bands_m2, weights=weights)
        transfer = ((1 - fraction) * broadband + fraction * line_m2) / ROOM_M2
        energy = transfer * 10**7.6 / (1 + (TIME / duration) ** 2) ** 2
        result[name] = {
            "peak_db": 10 * math.log10(floor + max(energy)),
            "leq_db": 10 * math.log10(floor + np.mean(energy)),
            "sel_db": 10 * math.log10(sum(energy)),
        }
    return result
