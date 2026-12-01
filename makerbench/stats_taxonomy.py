"""Deterministic bootstrap confidence intervals, seed-count policy, and failure taxonomy (#1186).

Stdlib-only by design so both the core ``makerbench`` package and ``site/build_data.py``
can share the exact same single source of truth without pulling in third-party packages.

Core guarantees:
- **Bootstrap confidence intervals** use a fixed deterministic RNG seed so repeated builds
  produce bit-identical JSON outputs.
- **Seed-count policy**: fewer than ``MIN_SEEDS_NON_EXPLORATORY`` (5) independent seeds
  are explicitly tagged ``exploratory`` (``comparison_claim: "exploratory_only"``) so small
  samples are never over-claimed as rankings.
- **Automatic failure taxonomy** maps failed objective checks, graded level checks, and
  runner error messages into a small, stable vocabulary of engineering failure modes.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from typing import Any, Mapping, Sequence

# Minimum number of independent seeds before a comparison may be described as
# anything other than exploratory (#1186).
MIN_SEEDS_NON_EXPLORATORY = 5
MIN_SEEDS_CONFIRMATORY = 10

DEFAULT_BOOTSTRAP_CONFIDENCE = 0.95
DEFAULT_BOOTSTRAP_RESAMPLES = 2000
DEFAULT_BOOTSTRAP_SEED = 1186

# Canonical automatic failure taxonomy categories (stable display order).
FAILURE_TAXONOMY_CATEGORIES: tuple[str, ...] = (
    "non_compiling",
    "tool_or_api_misuse",
    "topology",
    "unit_or_scale",
    "spatial_reasoning",
    "tolerance_miss",
    "manufacturability",
    "infra_error",
    "other",
)

FAILURE_TAXONOMY_DESCRIPTIONS: dict[str, str] = {
    "non_compiling": "Source failed to compile, render, export geometry, or timed out before producing a mesh.",
    "tool_or_api_misuse": "Generated code raised a language/CAD-kernel API exception, recursion error, or malformed output.",
    "topology": "Mesh failed watertightness, manifoldness, connected body count, or topological invariants.",
    "unit_or_scale": "Extreme dimensional or volumetric mismatch consistent with unit/scale confusion (>=5x or <=0.2x).",
    "spatial_reasoning": "Envelope, clearance, alignment, keep-out, or multi-part interface placement failure.",
    "tolerance_miss": "Dimensional, volumetric, acoustic, structural, or aerodynamic target missed tolerance.",
    "manufacturability": "DFM / printability / wall-thickness / overhang / PCB DRC / budget / banned-material failure.",
    "infra_error": "Runner, provider, or sandbox infrastructure failure outside the model's CAD output.",
    "other": "Unclassified failure not matching a specific taxonomy rule.",
}


def seed_count_tier(n_seeds: int) -> str:
    """Return the statistical claim tier for ``n_seeds`` independent seeds."""
    n = max(0, int(n_seeds))
    if n < MIN_SEEDS_NON_EXPLORATORY:
        return "exploratory"
    if n < MIN_SEEDS_CONFIRMATORY:
        return "provisional"
    return "confirmatory"


def seed_count_policy_metadata(n_seeds: int) -> dict[str, Any]:
    """Return structured seed-count policy metadata for a scoreline row or site summary."""
    n = max(0, int(n_seeds))
    tier = seed_count_tier(n)
    exploratory = n < MIN_SEEDS_NON_EXPLORATORY
    return {
        "n_seeds": n,
        "min_seeds_non_exploratory": MIN_SEEDS_NON_EXPLORATORY,
        "tier": tier,
        "exploratory": exploratory,
        "comparison_claim": "exploratory_only" if exploratory else "comparable",
    }


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile on an already-sorted non-empty sequence."""
    n = len(sorted_values)
    if n == 1:
        return float(sorted_values[0])
    pos = max(0.0, min(1.0, q)) * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo]))


def bootstrap_mean_ci(
    values: Sequence[float],
    *,
    confidence: float = DEFAULT_BOOTSTRAP_CONFIDENCE,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    bounds: tuple[float, float] | None = (0.0, 1.0),
    decimals: int = 6,
) -> dict[str, Any] | None:
    """Compute a deterministic percentile bootstrap confidence interval for the sample mean.

    - Returns ``None`` when ``values`` is empty.
    - For ``n == 1``, returns ``status: "insufficient_samples"`` with ``low=None, high=None``
      rather than reporting a misleading zero-width interval.
    - For ``n >= 2``, draws ``n_resamples`` bootstrap resamples with replacement using
      ``random.Random(seed)`` and returns the percentile interval clamped to ``bounds``.
    """
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must lie strictly in (0, 1)")
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1")
    clean = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))]
    n = len(clean)
    if n == 0:
        return None
    mean_val = sum(clean) / n
    if n == 1:
        return {
            "method": "bootstrap_percentile",
            "confidence": round(confidence, 4),
            "n_samples": 1,
            "n_resamples": 0,
            "rng_seed": int(seed),
            "mean": round(mean_val, decimals),
            "low": None,
            "high": None,
            "status": "insufficient_samples",
        }

    # Short-circuit identical samples deterministically (exact zero-variance percentile CI).
    if min(clean) == max(clean):
        val = mean_val
        if bounds is not None:
            val = max(bounds[0], min(bounds[1], val))
        rounded = round(val, decimals)
        return {
            "method": "bootstrap_percentile",
            "confidence": round(confidence, 4),
            "n_samples": n,
            "n_resamples": int(n_resamples),
            "rng_seed": int(seed),
            "mean": round(mean_val, decimals),
            "low": rounded,
            "high": rounded,
            "status": "estimated",
        }

    rng = random.Random(int(seed))
    inv_n = 1.0 / n
    means: list[float] = []
    for _ in range(n_resamples):
        total = 0.0
        for _ in range(n):
            total += clean[rng.randrange(n)]
        means.append(total * inv_n)
    means.sort()

    alpha = 0.5 * (1.0 - confidence)
    lo = _percentile(means, alpha)
    hi = _percentile(means, 1.0 - alpha)
    if bounds is not None:
        lo = max(bounds[0], min(bounds[1], lo))
        hi = max(bounds[0], min(bounds[1], hi))
    if lo > hi:
        lo, hi = hi, lo
    return {
        "method": "bootstrap_percentile",
        "confidence": round(confidence, 4),
        "n_samples": n,
        "n_resamples": int(n_resamples),
        "rng_seed": int(seed),
        "mean": round(mean_val, decimals),
        "low": round(lo, decimals),
        "high": round(hi, decimals),
        "status": "estimated",
    }


def _numeric_ratio(measured: object, threshold: object) -> float | None:
    if (
        isinstance(measured, (int, float))
        and not isinstance(measured, bool)
        and isinstance(threshold, (int, float))
        and not isinstance(threshold, bool)
    ):
        m = float(measured)
        t = float(threshold)
        if math.isfinite(m) and math.isfinite(t) and m > 0.0 and t > 0.0:
            return m / t
    return None


def classify_runner_error(error_text: str | None, *, stage: str | None = None) -> str:
    """Classify a runner/compiler error string and optional stage into a taxonomy category."""
    combined = f"{stage or ''} {error_text or ''}".strip().lower()
    if not combined:
        return "other"

    # 1. Infrastructure failures (distinct from model capability).
    for token in (
        "agent_error",
        "infra",
        "rate limit",
        "429",
        "session limit",
        "app-server",
        "authentication",
        "network unreachable",
        "connection refused",
        "could not resolve host",
        "docker daemon",
        "sandbox setup",
    ):
        if token in combined:
            return "infra_error"

    # 2. Tool / language / CAD-kernel API misuse.
    for token in (
        "runtimeerror",
        "attributeerror",
        "typeerror",
        "nameerror",
        "importerror",
        "modulenotfounderror",
        "valueerror",
        "keyerror",
        "indexerror",
        "syntaxerror",
        "indentationerror",
        "traceback",
        "recursion detected",
        "offset operation raised",
        "unknown module",
        "no ```python",
        "no ```json",
        "invalid json",
        "jsondecodeerror",
        "parse_error",
        "api misuse",
    ):
        if token in combined:
            return "tool_or_api_misuse"

    # 3. Non-compiling / timeout / render failure.
    for token in (
        "timeout",
        "timed out",
        "exited nonzero",
        "nonzero exit",
        "openscad_render",
        "render_failed",
        "compile",
        "failed to render",
        "no renderable",
        "no .stl",
        "no .step",
        "mesh_empty",
        "empty mesh",
        "failed to export",
        "build_error",
        "non_compiling",
    ):
        if token in combined:
            return "non_compiling"

    # 4. Geometric / physical categories from error text.
    if any(tok in combined for tok in ("unit", "scale mismatch", "meters", "inches")):
        return "unit_or_scale"
    if any(tok in combined for tok in ("watertight", "manifold", "non-manifold", "self-intersect", "body_count", "topology", "disconnected")):
        return "topology"
    if any(tok in combined for tok in ("envelope", "clearance", "collision", "interference", "keepout", "keep-out", "alignment", "interface")):
        return "spatial_reasoning"
    if any(tok in combined for tok in ("wall", "overhang", "undercut", "draft", "drc", "silkscreen", "banned material", "budget", "printable", "dfm")):
        return "manufacturability"
    if any(tok in combined for tok in ("tolerance", "cents", "pitch", "frequency", "drag", "stress", "safety factor", "dimension", "bbox")):
        return "tolerance_miss"

    return "other"


def classify_failed_check(check_record: Mapping[str, Any]) -> str:
    """Assign a canonical failure taxonomy category to a single failed objective check."""
    check = str(check_record.get("check") or "").strip().lower()
    detail = str(check_record.get("detail") or "").strip().lower()
    measured = check_record.get("measured")
    threshold = check_record.get("threshold")

    if check in ("renders", "render", "compiles", "compile", "mesh_exists"):
        err_cat = classify_runner_error(detail)
        if err_cat in ("tool_or_api_misuse", "infra_error"):
            return err_cat
        return "non_compiling"

    if check in ("watertight", "manifold", "body_count", "topology", "euler", "genus"):
        return "topology"

    if check == "nonzero_volume":
        if measured == 0 or measured == 0.0:
            return "topology"
        ratio = _numeric_ratio(measured, threshold)
        if ratio is not None and (ratio <= 0.2 or ratio >= 5.0):
            return "unit_or_scale"
        return "tolerance_miss"

    if check in ("fits_envelope", "envelope", "bounding_box", "bbox"):
        ratio = _numeric_ratio(measured, threshold)
        if ratio is not None and (ratio <= 0.2 or ratio >= 5.0):
            return "unit_or_scale"
        return "spatial_reasoning"

    if check in ("interfaces", "interface", "assembly_fit", "interference", "clearance", "keepout", "alignment"):
        return "spatial_reasoning"

    if any(tok in check for tok in ("wall", "overhang", "undercut", "draft", "printable", "drc", "dfm", "budget", "material", "silkscreen")):
        return "manufacturability"

    if any(tok in check for tok in ("tolerance", "dim", "hole", "pitch", "acoustic", "cents", "freq", "stress", "drag", "lift", "mass", "volume")):
        ratio = _numeric_ratio(measured, threshold)
        if ratio is not None and (ratio <= 0.2 or ratio >= 5.0):
            return "unit_or_scale"
        return "tolerance_miss"

    # Fall back to detail text classification.
    if detail:
        return classify_runner_error(detail)
    return "other"


def classify_grade_levels(grade: Mapping[str, Any]) -> list[str]:
    """Classify failures from a ``results/**/*.json`` ``grade`` object into taxonomy categories.

    Returns one or more category strings for failed graded rows, or an empty list when
    the row passed all levels.
    """
    if not isinstance(grade, Mapping):
        return []
    notes = str(grade.get("notes") or "").strip().lower()
    if notes == "agent_error":
        return ["infra_error"]

    levels = grade.get("levels")
    if not isinstance(levels, list):
        return []

    categories: list[str] = []
    for level in levels:
        if not isinstance(level, Mapping):
            continue
        if level.get("passed", True):
            continue
        lvl_num = level.get("level")
        detail = str(level.get("detail") or "")
        checks = level.get("checks")
        if isinstance(checks, Mapping) and checks.get("agent_ok") is False:
            categories.append("infra_error")
            continue
        if detail.lower().startswith("agent raised"):
            categories.append("infra_error")
            continue

        matched_check = False
        if isinstance(checks, Mapping):
            for cname, cval in checks.items():
                if cval is False:
                    matched_check = True
                    categories.append(classify_failed_check({"check": cname, "detail": detail}))

        if not matched_check:
            err_cat = classify_runner_error(detail)
            if err_cat != "other":
                categories.append(err_cat)
            elif lvl_num == 1:
                categories.append("non_compiling")
            elif lvl_num == 2:
                categories.append("topology")
            elif lvl_num == 3:
                categories.append("tolerance_miss")
            elif lvl_num == 4:
                categories.append("manufacturability")
            else:
                categories.append("other")

    return categories


def build_failure_profile(
    categories: Sequence[str],
    *,
    n_trials: int,
) -> dict[str, Any]:
    """Aggregate taxonomy categories into a deterministic per-model failure profile."""
    valid = set(FAILURE_TAXONOMY_CATEGORIES)
    counter: Counter[str] = Counter()
    for raw in categories:
        cat = str(raw) if str(raw) in valid else "other"
        counter[cat] += 1

    n_trials_clean = max(0, int(n_trials))
    n_failures = sum(counter.values())
    counts = {k: counter[k] for k in sorted(counter) if counter[k] > 0}
    if n_trials_clean > 0:
        rates = {k: round(counts[k] / n_trials_clean, 6) for k in counts}
    else:
        rates = {}

    dominant: str | None = None
    if counts:
        dominant = min(counts.keys(), key=lambda k: (-counts[k], k))

    return {
        "n_trials": n_trials_clean,
        "n_failures": n_failures,
        "counts": counts,
        "rates": rates,
        "dominant_category": dominant,
    }
