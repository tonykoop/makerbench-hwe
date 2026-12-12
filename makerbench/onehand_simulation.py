"""ONEHAND point-hand paths and incremental rigid-rail equilibrium (mm, N)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product

from pydantic import BaseModel, ConfigDict, Field


class Locked(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)


class Job(Locked):
    length: float = Field(ge=130, le=200)
    width: float = Field(ge=20, le=38)
    center_x: float = Field(ge=-15, le=15)
    home_x: float = Field(ge=-40, le=40)
    reach: float = Field(ge=120, le=200)
    post_x: float = Field(ge=-100, le=100)
    post_y: float = Field(ge=45, le=90)


class Batch(Locked):
    mark_n: float = Field(gt=0, le=10)
    ratio: float = Field(gt=0, le=2)
    friction: float = Field(gt=0, le=1)
    recoil: float = Field(gt=0, le=1)


Point = tuple[float, float]


@dataclass(frozen=True)
class Pad:
    x: float
    button: int
    area: float
    preload: float
    boost: float
    push: float


def validate_route(route, count):
    """Every action consumes one hand. Waypoints cannot interrupt the trace."""
    ops = [s for s in route if isinstance(s, str)]
    locks = [f"lock{i}" for i in range(count)]
    opens = [f"open{i}" for i in range(count)]
    if ops[:1] != ["seat"] or sorted(ops[1 : 1 + count]) != locks:
        raise ValueError("Seat first and lock every button once before tool pickup")
    work = ops[1 + count : 10 + count]
    if (
        work[:1] != ["takeM"]
        or sorted(work[1:3]) != ["markL", "markR"]
        or work[3:5] != ["parkM", "takeT"]
        or work[8:] != ["parkT"]
    ):
        raise ValueError("Pick, mark both ends once and return M before using T")
    if work[5:8] not in (["traceL", "traceC", "traceR"], ["traceR", "traceC", "traceL"]):
        raise ValueError("Trace from end through center to opposite end")
    first = route.index(work[5])
    if route[first : first + 3] != work[5:8]:
        raise ValueError("No waypoints within the seam")
    if sorted(ops[10 + count : -2]) != opens or ops[-2:] != ["lift", "home"]:
        raise ValueError("After parking T open every button once, lift and return home")
    if route[-1] != "home" or len(route) - len(ops) > 8:
        raise ValueError("Finish at home and use at most eight waypoints")


def target(op, job: Job, buttons: list[Point]) -> Point:
    if isinstance(op, list):
        return tuple(op)
    if op == "home":
        return job.home_x, 0
    if op in ("seat", "lift"):
        return job.center_x, 110
    if op.startswith(("lock", "open")):
        return buttons[int(op[-1])]
    if op in ("takeM", "parkM", "takeT", "parkT"):
        return (-70 if op[-1] == "M" else 70), 35
    offset = {"L": -1, "R": 1, "C": 0}[op[-1]]
    return job.center_x + offset * (job.length / 2 - 10), 110 + job.width / 2


def segment_distance(start: Point, end: Point, point: Point) -> float:
    dx, dy = end[0] - start[0], end[1] - start[1]
    px, py = point[0] - start[0], point[1] - start[1]
    t = (px * dx + py * dy) / (dx * dx + dy * dy or 1)
    t = max(0, min(1, t))
    return math.hypot(px - dx * t, py - dy * t)


def path_metrics(route, job, buttons):
    home = last = (job.home_x, 0)
    travel = 0.0
    reaches, clearances = [], []
    for i, op in enumerate(route):
        point = target(op, job, buttons)
        travel += math.dist(last, point)
        label = f"{i + 1} {op}"
        reaches.append((job.reach - math.dist(home, point), label))
        clearances.append((segment_distance(last, point, (job.post_x, job.post_y)), label))
        last = point
    return {
        "reach_margin_mm": min(reaches),
        "post_distance_mm": min(clearances),
        "travel_mm": (travel, "home"),
    }


def equilibrium(xs, stiffness, caps, retained, force, moment):
    """Find translation and slope by solving each affine branch of the spring law.

    At each seat the series slider resists each slip increment with 4.5 N/mm
    beyond yield. Positive tangent stiffness and distinct x give a unique pose.
    The search has at most 3**5 branches and tries all-elastic first.
    """
    hardening = 4.5
    for branch in product((0, -1, 1), repeat=len(xs)):
        a = b = c = 0.0
        f, m = force, moment
        for x, k, cap, s, sign in zip(xs, stiffness, caps, retained, branch, strict=True):
            tangent = k if not sign else k * hardening / (k + hardening)
            intercept = sign * cap * k / (k + hardening) - tangent * s
            a += tangent
            b += tangent * x
            c += tangent * x * x
            f -= intercept
            m -= x * intercept
        det = a * c - b * b
        u, slope = (c * f - b * m) / det, (a * m - b * f) / det
        updated = []
        for x, k, cap, s, sign in zip(xs, stiffness, caps, retained, branch, strict=True):
            trial = k * (u + slope * x - s)
            if sign and sign * trial < cap - 1e-10:
                break
            if not sign and abs(trial) > cap + 1e-10:
                break
            updated.append(s + ((trial - sign * cap) / (k + hardening) if sign else 0.0))
        else:
            if not all(map(math.isfinite, (u, slope, *updated))):
                raise ArithmeticError("Nonfinite rail pose")
            return u, slope, updated
    raise ArithmeticError("No consistent contact state")


def replay(ops, pads: list[Pad], job: Job, batch: Batch, sign: int):
    """Yield the deflection of both ends and accumulated seat offsets after each solve."""
    xs = [p.x - job.center_x for p in pads]
    retained = [0.0] * len(pads)
    active = set()
    for op in ops:
        if op.startswith(("lock", "open")):
            button = int(op[-1])
            closing = op.startswith("lock")
            if closing:
                active.add(button)
            else:
                active.remove(button)
            pulses = [
                (x, p.preload * (-0.04 if closing else batch.recoil))
                for x, p in zip(xs, pads)
                if p.button == button
            ]
        elif op.startswith(("mark", "trace")):
            load = sign * batch.mark_n
            if op.startswith("trace"):
                load *= -batch.ratio * (0.5 if op == "traceC" else 1)
            pulses = [(target(op, job, [])[0] - job.center_x, load)]
        else:
            continue
        stiffness = [p.area / 32 + (p.boost if p.button in active else 0) for p in pads]
        caps = [
            p.area / 250 + (p.preload * batch.friction if p.button in active else 0) for p in pads
        ]
        force = sum(q for _, q in pulses)
        moment = sum(x * q for x, q in pulses)
        for phase, f, m in (("loaded", force, moment), ("settled", 0, 0)):
            u, slope, retained = equilibrium(xs, stiffness, caps, retained, f, m)
            half_delta = job.length * slope / 2
            yield f"{op} {phase}", u - half_delta, u + half_delta, retained


def simulate(route, pads, jobs, batches):
    ops = [op for op in route if isinstance(op, str)]
    expected = [
        f"{op} {phase}"
        for op in ops
        if op.startswith(("lock", "open", "mark", "trace"))
        for phase in ("loaded", "settled")
    ]
    cases = {}
    for j, b, sign in product(range(len(jobs)), range(len(batches)), (-1, 1)):
        history = list(replay(ops, pads, jobs[j], batches[b], sign))
        if [row[0] for row in history] != expected or any(
            len(offsets) != len(pads) or not all(map(math.isfinite, (lft, rgt, *offsets)))
            for _, lft, rgt, offsets in history
        ):
            raise ArithmeticError("Incomplete or nonfinite history")
        cases[j, b, sign] = {
            "peak_mm": max((max(abs(lft), abs(rgt)), op) for op, lft, rgt, _ in history),
            "slip_mm": max((max(map(abs, offsets)), op) for op, _, _, offsets in history),
            "rest_mm": (max(map(abs, history[-1][1:3])), history[-1][0]),
        }
    return cases
