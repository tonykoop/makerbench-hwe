"""Small-signal chord audition in SI units. No target frequencies enter the dynamics."""

from __future__ import annotations

from itertools import combinations

import numpy as np

FREE = np.array([4.730040744862704, 7.853204624095838, 10.99560783800167])
FIXED = np.array([1.875104068711961, 4.694091132974175, 7.854757438237613])
COLOURS = ("mellow", "bright")


def shape(x, suspended):
    """Unit spatial mean square. Origin at the clamp or the low-coordinate free end."""
    beta = FREE if suspended else FIXED
    sign = 1 if suspended else -1
    ratio = (np.cosh(beta) - sign * np.cos(beta)) / (np.sinh(beta) - sign * np.sin(beta))
    u = beta * x
    return np.cosh(u) + sign * np.cos(u) - ratio * (np.sinh(u) + sign * np.sin(u))


class Instrument:
    def __init__(self, spans, woods, fixture):
        self.spans = spans
        self.fixture = fixture
        n = 3 * len(spans)
        self.mass = np.zeros(n)
        self.omega = np.zeros(n)
        self.drag = np.zeros((n, n))
        self.stops = np.zeros_like(self.drag)
        self.mallets = np.zeros((2, len(spans), n))
        cord = np.zeros((len(spans), n))
        for i, (span, wood) in enumerate(zip(spans, woods)):
            length, width, h = np.array([span.length_mm, span.width_mm, span.thickness_mm]) / 1000
            suspended = bool(span.saddles)
            beta = FREE if suspended else FIXED
            block = slice(3 * i, 3 * i + 3)
            mass = wood.density_kg_m3 * width * h * length
            self.mass[block] = mass
            self.omega[block] = (
                beta**2 * h / length**2 * np.sqrt(wood.young_pa / (12 * wood.density_kg_m3))
            )
            self.drag[block, block] = np.diag(2 * mass / np.array(wood.tau_s))
            for x in span.saddles:
                p = shape(x, True)
                self.drag[block, block] += fixture.saddle_ns_m * np.outer(p, p)
            pad = shape(span.felt, suspended)
            self.stops[block, block] = fixture.felt_ns_m * np.outer(pad, pad)
            cord[i, block] = shape(0.16, suspended)
            for j, x in enumerate(span.hits):
                self.mallets[j, i, block] = shape(x, suspended) / mass

        self.stiffness = np.diag(self.mass * self.omega**2)
        for a, b in combinations(cord, 2):
            self.stiffness += fixture.pair_n_m * np.outer(a - b, a - b)

    def pitch(self):
        # Participation in the mass-weighted isolated fundamental coordinates.
        scale = 1 / np.sqrt(self.mass)
        eigenvalues, modes = np.linalg.eigh(self.stiffness * np.outer(scale, scale))
        fractions = modes[::3] ** 2
        return np.sqrt(eigenvalues[fractions.argmax(axis=1)]) / (2 * np.pi), fractions.max(axis=1)

    def generator(self, shoe=None):
        damping = self.drag.copy()
        if shoe is not None:
            for i, span in enumerate(self.spans):
                if span.shoe == shoe:
                    block = slice(3 * i, 3 * i + 3)
                    damping[block, block] += self.stops[block, block]
        # State = (omega*q, q_dot). Exact propagation between 1 ms observations
        # of modal energy, not a sampled approximation to the audio waveform.
        return np.block(
            [
                [np.zeros_like(damping), np.diag(self.omega)],
                [-self.stiffness / np.outer(self.mass, self.omega), -damping / self.mass[:, None]],
            ]
        )

    def transition(self, shoe=None):
        from scipy.linalg import expm

        return expm(self.generator(shoe) * 0.001)

    def strikes(self, impulse):
        """State 2 ms after each individual strike, from rest.

        Integrate a half-sine force exactly by augmenting the generator with
        sine/cosine pairs. Unit-area pulse = (w/2) sin(wt), w = pi / duration.
        Superposition then handles the opening chord and the moving answer.
        """
        from scipy.linalg import expm

        n = len(self.spans)
        dofs = len(self.mass)
        free = self.generator()
        states = []
        for mallet, duration in zip(self.mallets, self.fixture.contact_ms):
            seconds = duration / 1000
            rate = np.pi / seconds
            aug = np.zeros((2 * dofs + 2 * n, 2 * dofs + 2 * n))
            aug[: 2 * dofs, : 2 * dofs] = free
            aug[dofs : 2 * dofs, -2 * n : -n] = mallet.T
            aug[-2 * n : -n, -n:] = rate * np.eye(n)
            aug[-n:, -2 * n : -n] = -rate * np.eye(n)
            impact = expm(aug * seconds)[: 2 * dofs, -n:] * (impulse * rate / 2)
            states.append(expm(free * (0.002 - seconds)) @ impact)
        return np.stack(states)


def _advance(state, step, duration):
    """Parallel trials in columns. Return final state and per-mode squared speeds."""
    n, trials = state.shape[0] // 2, state.shape[1]
    trace = np.empty((duration, trials, n // 3, 3))
    for t in range(duration):
        trace[t] = (state[:n] ** 2 + state[n:] ** 2).T.reshape(trials, -1, 3)
        state = step @ state
    if not np.isfinite(trace).all() or not np.isfinite(state).all():
        raise ArithmeticError("Non-finite modal response")
    return state, trace


def _rms(trace, broadband=False):
    power = trace.mean(axis=0)
    return np.sqrt(power.sum(axis=-1) if broadband else power[..., 0])


def _db(level, reference):
    return 20 * np.log10(np.maximum(level, 1e-12) / np.maximum(reference, 1e-12))


def _colour(power):
    """Rows in mellow, bright order. Compare upper content to the fundamental."""
    upper = np.stack([power[0, ..., 1:].sum(axis=-1), power[1, ..., 1]])
    return _db(np.sqrt(upper), np.sqrt(power[..., 0]))


def audition(model, case):
    """Play solo probes and full chords, branching the same chord state at the stop."""
    hz, participation = model.pitch()
    target = 440 * 2 ** ((np.array(case.midi) - 69) / 12)
    n = len(hz)
    kicks = model.strikes(case.impulse_ns)
    initial_states = np.column_stack([*kicks, kicks.sum(axis=2).T])
    step = model.transition()
    ringing, trace = _advance(initial_states, step, case.beat_ms - 2)
    early = trace[8:68]  # t=10..69 ms
    rows = np.arange(2 * n)
    voice = rows % n
    single = _rms(early)[rows, voice]
    solo_colour = _colour(early.mean(axis=0)[rows, voice].reshape(2, n, 3))
    chord_colour = _colour(early[:, -2:].mean(axis=0))
    late = _rms(trace[-60:])[rows, voice]
    spill = _db(_rms(trace, True)[rows], _rms(trace)[rows, voice, None])
    levels = single.reshape(2, n)
    chord = _rms(early[:, -2:])
    initial = _db(chord, levels)

    labels = [f"{colour}/{i + 1}" for colour in COLOURS for i in range(n)]

    def labelled(x):
        return dict(zip(labels, x.flatten().tolist()))

    metrics = {
        "tuning": {
            "hz": hz.tolist(),
            "cents": (1200 * np.log2(hz / target)).tolist(),
            "participation": participation.tolist(),
        },
        "articulation": {
            "fundamental_m_s": labelled(single),
            "spread_db": float(_db(single.max(), single.min())),
            "mellow_db": solo_colour[0].tolist(),
            "bright_db": solo_colour[1].tolist(),
            "chord_mellow_db": chord_colour[0].tolist(),
            "chord_bright_db": chord_colour[1].tolist(),
        },
        "independence": {
            "spill_db": {
                label: {str(j + 1): float(spill[k, j]) for j in range(n) if j != k % n}
                for k, label in enumerate(labels)
            }
        },
        "decay": {"late_db": labelled(_db(late, single))},
        "stop": {"broadband_db": {}, "fundamental_db": {}},
        "preservation": {"keep_db": {}},
        "response": {"opening_db": labelled(initial), "answer_db": {}, "answer_colour_db": {}},
    }
    for i, span in enumerate(model.spans):
        held, muted = _advance(ringing[:, -2:], model.transition(span.shoe), 300)
        after = muted[150:250]
        stop = _db(_rms(after, True)[:, i], _rms(early[:, -2:], True)[:, i])
        fundamental = _db(_rms(after)[:, i], chord[:, i])
        # Continue the residual motion for the first 2 ms of the answer.
        # The opposite mallet adds its forced response on top of that state.
        restart = step @ (step @ held) + kicks[::-1, :, i].T
        _, reply = _advance(restart, step, 68)
        answer = _rms(reply[8:])
        colour = _colour(reply[8:, ::-1, i].mean(axis=0))[::-1]
        keep = _db(np.minimum(_rms(after), answer), chord)
        for k, name in enumerate(COLOURS):
            label = f"{name}/{i + 1}"
            metrics["stop"]["broadband_db"][label] = float(stop[k])
            metrics["stop"]["fundamental_db"][label] = float(fundamental[k])
            metrics["preservation"]["keep_db"][label] = {
                str(j + 1): float(keep[k, j]) for j in range(n) if j != i
            }
            metrics["response"]["answer_db"][label] = float(_db(answer[k, i], levels[1 - k, i]))
            metrics["response"]["answer_colour_db"][label] = float(colour[k])
    return metrics
