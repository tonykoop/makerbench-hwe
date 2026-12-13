"""Bounded thermal board. Only observations and tap footprints enter the policy."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

CELLS = range(64)
ORDERS = ("row", "reverse", "cheap", "flag")
FEATURES = ("a", "b", "sum", "flag", "field", "known", "hits")


@dataclass(frozen=True)
class Board:
    name: str
    active: tuple[int, ...]
    reserve: tuple[int, ...]
    flags: tuple[int, ...]
    field: tuple[int, ...]
    pulse: int


def offset(i, dr, dc):
    row, col = divmod(i, 8)
    if 0 <= row + dr < 8 and 0 <= col + dc < 8:
        return i + 8 * dr + dc
    return None


NEIGHBORS = tuple(
    tuple(
        j
        for j in (offset(i, *delta) for delta in ((0, 1), (0, -1), (1, 0), (-1, 0)))
        if j is not None
    )
    for i in CELLS
)


def boards(spec: dict[str, Any], seed: int):
    """Rank finite coordinate sets. Twins share everything except two core profiles."""
    for layout, pulse in spec["layouts"].items():

        def draw(label, i):
            key = f"fire_below/{seed}/{layout}/{label}/{i}"
            return int.from_bytes(sha256(key.encode("ascii")).digest(), "big")

        def rank(label, values):
            return sorted(values, key=lambda i: (draw(label, i), i))

        tiles = rank("tiles", [0, 4, 32, 36])
        expensive = draw("field", 0) % 4
        field = tuple(1 + int(2 * (i // 32) + (i % 8 // 4) == expensive) for i in CELLS)
        sites = []
        for base in tiles:
            block = [base + 8 * y + x for y in range(4) for x in range(4)]
            pairs = [
                (i, j)
                for i in block
                for j in block
                if (layout == "paired" and j in NEIGHBORS[i])
                or (layout == "spread" and abs(i // 8 - j // 8) + abs(i % 8 - j % 8) >= 4)
            ]
            east, west = pairs[draw("pair", base) % len(pairs)]
            core = rank("core", [i for i in block if i not in (east, west)])[0]
            sites.extend([core, east, west])
        marks = rank("true", sites)[:10] + rank("false", [i for i in CELLS if i not in sites])[:2]
        flags = tuple(int(i in marks) for i in CELLS)
        for twin, swap in enumerate((("ridge", "well"), ("well", "ridge"))):
            a, b = ([value] * 64 for value in spec["background"])
            for q, profile in enumerate((*swap, "crest", "pool")):
                for pos, kind in enumerate((profile, "east", "west")):
                    i = sites[3 * q + pos]
                    for layer, (lo, hi), label in zip((a, b), spec["profiles"][kind], ("a", "b")):
                        layer[i] = lo + draw(label, i) % (hi - lo + 1)
            yield Board(f"{layout}-{twin}", tuple(a), tuple(b), flags, field, pulse)


def proposals(plan, obs):
    for n, stage in enumerate(plan["stages"]):
        choices = []
        for i in CELLS:
            taps = []
            for dr, dc, da, db in plan["heads"][stage["head"]]:
                j = offset(i, dr, dc)
                if j is None:
                    break
                taps.append((j, da, db))
            else:
                cost = (4 * sum((da + db) * obs[j]["field"] for j, da, db in taps) + 99) // 100
                key = {"row": i, "reverse": -i, "flag": -obs[i]["flag"], "cheap": cost}
                choices.append((key[stage["order"]], i, cost, taps))
        choices.sort()
        for sweep in range(stage["passes"]):
            for _, i, cost, taps in choices:
                for dr, dc, feature, lo, hi in stage["when"]:
                    j = offset(i, dr, dc)
                    if j is None or not lo <= obs[j][feature] <= hi:
                        break
                else:
                    yield n, sweep, i, cost, taps


def act(spec, board, plan):
    a, b = list(board.active), list(board.reserve)
    obs = [
        dict(flag=board.flags[i], field=board.field[i], known=0, hits=0, a=-1, b=-1, sum=-1)
        for i in CELLS
    ]
    budget = spec["budget"]
    log = []
    energy = transfers = 0

    def result(reason):
        return dict(
            stop=reason,
            actions=log,
            stop_a=a,
            stop_b=b,
            energy=energy,
            transfers=transfers,
            turns=len(log),
        )

    for scan in plan["scans"]:
        row, col, kind = scan[:3]
        cells = [(row + y) * 8 + col + x for y in range(4) for x in range(4)]
        if len(scan) == 4:
            if not any(all(lo <= obs[i][key] <= hi for key, lo, hi in scan[3]) for i in cells):
                continue
        wa, wb, cost = spec["scan_bins_and_cost"][kind]
        if energy + cost > budget["energy"] or len(log) >= budget["turns"]:
            return result("budget")
        energy += cost
        readings = []
        for i in cells:
            u, v = (a[i] + wa - 1) // wa * wa, (b[i] + wb - 1) // wb * wb
            readings.append([i, u, v])
            o = obs[i]
            if o["known"]:
                u, v = min(u, o["a"]), min(v, o["b"])
            o.update(a=u, b=v, sum=u + v, known=1)
        log.append(dict(scan=scan[:3], readings=readings, cost=cost))

    for n, sweep, i, cost, taps in proposals(plan, obs):
        if (
            energy + cost > budget["energy"]
            or transfers >= budget["transfers"]
            or len(log) >= budget["turns"]
        ):
            return result("budget")
        energy += cost
        transfers += 1
        for j, da, db in taps:
            a[j], b[j] = max(0, a[j] - da), max(0, b[j] - db)
            o = obs[j]
            o["hits"] += 1
            if o["known"]:
                u, v = max(0, o["a"] - da), max(0, o["b"] - db)
                o.update(a=u, b=v, sum=u + v)
        log.append(dict(stage=n, sweep=sweep, anchor=i, cost=cost, taps=taps))
    return result("complete")


def step(a, b, k, d, den):
    """One simultaneous step, with a new common denominator larger by den."""
    x = [(den - k) * u + k * v for u, v in zip(a, b)]
    y = [
        (den - k - len(nb) * d) * b[i] + k * a[i] + d * sum(b[j] for j in nb)
        for i, nb in enumerate(NEIGHBORS)
    ]
    return x, y


def audit(params, pulse, a, b):
    first = {}
    scale = 1
    peak = peak_tick = peak_cell = 0
    den = params["denominator"]
    for t in range(params["ticks"] + 1):
        if t:
            k = 0 if t < pulse else params["return"] if t == pulse else params["relax"]
            a, b = step(a, b, k, params["lateral"], den)
            scale *= den
            peak *= den
        for i, value in enumerate(a):
            if value >= params["limit"] * scale:
                first.setdefault(i, t)
            if value > peak:
                peak, peak_tick, peak_cell = value, t, i
    return dict(
        clear=not first,
        first_hot=sorted(first.items()),
        peak_tick=peak_tick,
        peak_cell=peak_cell,
        peak_a=peak / scale,
    )


def simulate(spec, board, plan):
    run = act(spec, board, plan)
    run.update(audit(spec["audit"], board.pulse, run["stop_a"], run["stop_b"]))
    return run
