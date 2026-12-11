"""Finite, simultaneous 2v2 arena. Distances in metres, time in seconds."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from math import dist, hypot
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DT = 0.25
STEPS = 240
CLOCK = 24
GAP = 0.10
PAIRS = tuple(combinations(range(4), 2))
GOALS = ((-5.5, 0.0), (5.5, 0.0))
RIVALS = ("pursuit", "guard", "rotation")
Point = tuple[float, float]


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    when: Literal[
        "always",
        "carrying",
        "partner",
        "theirs",
        "loose",
        "nearer",
        "priority",
        "low",
        "late",
        "behind",
        "blocked",
    ]
    target: Literal["beacon", "spawn", "next", "pad", "home", "partner", "stay", "center"]
    dx: float = Field(default=0, ge=-6, le=6)
    dy: float = Field(default=0, ge=-4, le=4)
    throttle: float = Field(default=1, ge=0, le=1)


@dataclass(frozen=True)
class Robot:
    radius: float
    reach: float
    speed: float
    energy: float
    burn: float
    rules: tuple[Rule, ...] = ()


def opposition(rival: str) -> tuple[Robot, ...]:
    """League-owned pace vehicles. Differentiate coverage, pursuit and substitutions."""
    speeds = {"pursuit": (1.59, 1.62), "guard": (1.54, 1.7), "rotation": (1.68, 1.5)}
    return tuple(Robot(0.225, 0.495, v, 138, 1.52) for v in speeds[rival])


def start(case):
    return [(x, y) for x in (-5.5, 5.5) for y in (-case["start_y"], case["start_y"])]


def spawn(case, restart):
    sequence = case["restarts_y"]
    return (0.0, sequence[restart % len(sequence)])


def pad_at(case, phase, tick):
    return (0.0, case["pad_y"][(phase + tick // 60) % 4])


@dataclass(frozen=True)
class Snapshot:
    """Observation shared by every controller before the simultaneous move."""

    tick: int
    pos: list[Point]
    owner: int | None
    priority: int
    score: list[float]
    pad: Point
    mark: Point
    following: Point


def steer(
    i: int, bot: Robot, rival: str, state: Snapshot, energy: float, blocked: bool
) -> tuple[Point, float]:
    pos, owner, pad = state.pos, state.owner, state.pad
    beacon = state.mark if owner is None else pos[owner]
    side, slot = divmod(i, 2)
    if not bot.rules:
        if owner == i:
            return GOALS[side], 1
        if rival == "guard" and slot == 1:
            return ((2 * side - 1) * 0.4, pad[1]), 0.95
        if rival == "rotation" and slot == (state.tick // 48) % 2:
            return pad, 1
        aim = state.following if owner is not None else state.mark
        lane = (2 * slot - 1) * 0.30 if rival == "pursuit" else 0
        return (0, aim[1] + lane), 1

    partner = pos[i ^ 1]
    conditions = {
        "always": True,
        "carrying": owner == i,
        "partner": owner == (i ^ 1),
        "theirs": owner is not None and owner // 2 != side,
        "loose": owner is None,
        "nearer": dist(pos[i], beacon) <= dist(partner, beacon),
        "priority": state.priority == side,
        "low": energy < bot.energy / 4,
        "late": state.tick >= STEPS * 0.75,
        "behind": state.score[side] < state.score[1 - side],
        "blocked": blocked,
    }
    rule = next(r for r in bot.rules if conditions[r.when])
    x, y = {
        "beacon": beacon,
        "spawn": state.mark,
        "next": state.following,
        "pad": pad,
        "home": GOALS[side],
        "partner": partner,
        "stay": pos[i],
        "center": (0, 0),
    }[rule.target]
    return (x + (1 - 2 * side) * rule.dx, y + rule.dy), rule.throttle


def advance(robots, pos, orders, energy):
    """Reserve separation along each initial centre line even if a third robot stops one."""
    moves = []
    for bot, (x, y), ((tx, ty), throttle), remaining in zip(
        robots, pos, orders, energy, strict=True
    ):
        dx = max(bot.radius - 6, min(6 - bot.radius, tx)) - x
        dy = max(bot.radius - 4, min(4 - bot.radius, ty)) - y
        scale = min(
            1.0, min(bot.speed * DT * throttle, remaining / bot.burn) / max(1e-12, hypot(dx, dy))
        )
        moves.append((dx * scale, dy * scale))
    fractions = [1.0] * 4
    for i, j in PAIRS:
        x, y = pos[j][0] - pos[i][0], pos[j][1] - pos[i][1]
        length = hypot(x, y)
        gap = length - (robots[i].radius + robots[j].radius) - GAP
        a = max(0.0, x * moves[i][0] + y * moves[i][1])
        b = max(0.0, -x * moves[j][0] - y * moves[j][1])
        if a + b > max(0.0, gap) * length:
            limit = max(0.0, gap) * length / (a + b)
            if a:
                fractions[i] = min(fractions[i], limit)
            if b:
                fractions[j] = min(fractions[j], limit)
    return (
        [(x + f * dx, y + f * dy) for (x, y), (dx, dy), f in zip(pos, moves, fractions)],
        [f < 0.5 for f in fractions],
    )


def play(case, robots, rival, phase, opener):
    pos = start(case)
    energy = [r.energy for r in robots]
    blocked = [False] * 4
    score = [0.0, 0.0]
    priority = opener
    owner = excluded = None
    restart = held = 0
    frames = []
    for tick in range(STEPS):
        pad = pad_at(case, phase, tick)
        mark = spawn(case, restart)
        state = Snapshot(tick, pos, owner, priority, score, pad, mark, spawn(case, restart + 1))
        orders = [
            steer(i, robot, rival, state, energy[i], blocked[i]) for i, robot in enumerate(robots)
        ]
        old = pos
        pos, blocked = advance(robots, pos, orders, energy)
        for i, robot in enumerate(robots):
            energy[i] = max(0.0, energy[i] - robot.burn * dist(old[i], pos[i]))

        if owner is None:
            eligible = [
                i for i, r in enumerate(robots) if i != excluded and dist(pos[i], mark) <= r.reach
            ]
            excluded = None
            if len({i // 2 for i in eligible}) == 2:
                eligible = [i for i in eligible if i // 2 == priority]
                priority ^= 1
            owner = min(eligible, key=lambda i: (dist(pos[i], mark), i), default=None)
        else:
            held += 1
            goal = dist(pos[owner], GOALS[owner // 2]) <= 0.5
            if goal or held == CLOCK:
                if goal:
                    score[owner // 2] += 7
                else:
                    excluded = owner
                owner, held = None, 0
                restart += 1
        teams = {i // 2 for i in range(4) if dist(pos[i], pad) <= 0.9}
        if len(teams) == 1:
            score[teams.pop()] += DT
        frames.append(
            dict(pos=pos, owner=owner, priority=priority, score=score.copy(), energy=energy.copy())
        )
    return frames


def swept_distance(a, b, end_a, end_b):
    """Minimise relative squared distance over the whole tick, independently of clipping."""
    x, y = a[0] - b[0], a[1] - b[1]
    dx, dy = end_a[0] - end_b[0] - x, end_a[1] - end_b[1] - y
    norm = dx * dx + dy * dy
    t = min(1.0, max(0.0, -(x * dx + y * dy) / norm)) if norm else 0.0
    return hypot(x + t * dx, y + t * dy)


def audit(case, robots, phase, opener, frames):
    """Reconstruct possession, scores, energy and safety from positions alone."""
    if len(frames) != STEPS:
        raise ValueError("incomplete replay")
    before = start(case)
    energy = [r.energy for r in robots]
    priority = opener
    owner = banned = first = None
    restart = disputes = expiries = drought = longest = idle = max_idle = 0
    without_delivery = longest_gap = 0
    deadline = None
    deliveries, pad_ticks = [0, 0], [0, 0]
    min_gap = 12.0
    for tick, frame in enumerate(frames):
        pos = frame["pos"]
        if len(pos) != 4:
            raise ValueError("missing robot")
        for i, r in enumerate(robots):
            x, y = pos[i]
            travel = dist(before[i], pos[i])
            energy[i] -= travel * r.burn
            if not (
                abs(x) <= 6 - r.radius + 1e-9
                and abs(y) <= 4 - r.radius + 1e-9
                and travel <= DT * r.speed + 1e-9
                and energy[i] >= -1e-8
                and abs(energy[i] - frame["energy"][i]) < 1e-8
            ):
                raise ValueError(f"wall, speed or energy violation at tick {tick}")
        for i, j in PAIRS:
            separation = swept_distance(before[i], before[j], pos[i], pos[j])
            min_gap = min(min_gap, separation - robots[i].radius - robots[j].radius)
        if min_gap < GAP - 1e-9:
            raise ValueError(f"swept contact at tick {tick}")
        before = pos

        scored = False
        loose = owner is None
        if loose:
            mark = spawn(case, restart)
            best = []
            for side in (0, 1):
                claims = [
                    (dist(pos[i], mark), i)
                    for i in (2 * side, 2 * side + 1)
                    if i != banned and dist(pos[i], mark) <= robots[i].reach
                ]
                if claims:
                    best.append(min(claims)[1])
            banned = None
            if best:
                owner = best[priority] if len(best) == 2 else best[0]
                if first is None:
                    first = owner // 2
                if len(best) == 2:
                    disputes += 1
                    priority = 1 - priority
                deadline = tick + CLOCK
        else:
            side = owner // 2
            scored = dist(pos[owner], GOALS[side]) <= 0.5
            if scored:
                deliveries[side] += 1
            elif tick == deadline:
                banned = owner
                expiries += 1
            if scored or banned is not None:
                restart += 1
                owner = None

        without_delivery = 0 if scored else without_delivery + 1
        longest_gap = max(longest_gap, without_delivery)
        pad = pad_at(case, phase, tick)
        on = [any(dist(p, pad) <= 0.9 for p in team) for team in (pos[:2], pos[2:])]
        if on[0] != on[1]:
            pad_ticks[int(on[1])] += 1
            scored = True
        expected = [7 * d + z * DT for d, z in zip(deliveries, pad_ticks)]
        if frame["score"] != expected or frame["owner"] != owner or frame["priority"] != priority:
            raise ValueError(f"incorrect score or possession at tick {tick}")
        drought = 0 if scored else drought + 1
        idle = idle + 1 if loose and owner is None and not scored else 0
        longest, max_idle = max(longest, drought), max(max_idle, idle)
    return dict(
        score=expected,
        deliveries=deliveries,
        pad_s=[t * DT for t in pad_ticks],
        first_possessor=first,
        disputes=disputes,
        expiries=expiries,
        longest_scoreless_s=longest * DT,
        longest_idle_s=max_idle * DT,
        longest_no_delivery_s=longest_gap * DT,
        min_gap_m=min_gap,
        reserve=energy,
    )


def check_reflection(forward, reverse):
    for tick, (a, b) in enumerate(zip(forward, reverse, strict=True)):
        if (
            a["score"] != b["score"][::-1]
            or a["priority"] != 1 - b["priority"]
            or b["owner"] != (None if a["owner"] is None else a["owner"] ^ 2)
        ):
            raise ValueError(f"asymmetric scoring at tick {tick}")
        for i, (x, y) in enumerate(a["pos"]):
            if tuple(b["pos"][i ^ 2]) != (-x, y) or a["energy"][i] != b["energy"][i ^ 2]:
                raise ValueError(f"asymmetric trajectory at tick {tick}")
