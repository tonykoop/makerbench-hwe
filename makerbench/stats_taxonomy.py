"""Deterministic bootstrap confidence intervals, seed-count policy, and failure taxonomy (#1186).

Stdlib-only by design so both the core ``makerbench`` package and ``site/build_data.py``
can share the exact same single source of truth without pulling in third-party packages.

Core guarantees:
- **Bootstrap confidence intervals** use a fixed deterministic RNG seed so repeated builds
  produce bit-identical JSON outputs; callers must specify ``bounds`` explicitly so score
  scales (e.g. 0..1 rates vs 0..4 scores) are never silently clamped to the wrong range.
- **Seed-count policy**: fewer than ``MIN_SEEDS_NON_EXPLORATORY`` (5) independent seeds
  are explicitly tagged ``exploratory`` (``comparison_claim: "exploratory_only"``) so small
  samples are never over-claimed as rankings. Multi-family track summaries use the
  per-family minimum seed count rather than summing seeds across distinct families.
- **Automatic failure taxonomy** maps failed objective checks, graded level checks, and
  runner error messages into a small, stable vocabulary of engineering failure modes.
  Per-trial deduplication ensures every category rate is the share of trials exhibiting
  that failure mode (strictly bounded in ``[0.0, 1.0]``).
"""

from __future__ import annotations

import math
import random
import re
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

# Token-bounded HTTP / provider / OS infra patterns (avoids matching line numbers like "line 429"
# or measurements like "0.4291 mm").
_HTTP_INFRA_RE = re.compile(
    r"(?:"
    r"\bhttp(?:/\d(?:\.\d)?)?\s*(?:status|error|code)?\s*[:=]?\s*(?:401|403|429|500|502|503|504)\b"
    r"|\bstatus(?:_code)?\s*[:=]\s*(?:401|403|429|500|502|503|504)\b"
    r"|\b(?:401\s+unauthorized|403\s+forbidden|429\s+too\s+many|500\s+internal\s+server|"
    r"502\s+bad\s+gateway|503\s+service\s+unavailable|504\s+gateway\s+timeout)\b"
    r")"
)
_INFRA_PHRASE_RE = re.compile(
    r"(?:"
    r"\bagent_error\b|\binfra(?:_error|\s+error|\s+fail(?:ure)?)\b"
    r"|\brate[\s_-]*limit(?:ed|ing)?\b|\btoo\s+many\s+requests\b"
    r"|\bunauthorized\s+(?:request|access|token|api|client|credentials)\b|\bauthentication\b"
    r"|\b(?:invalid|missing|expired|rejected|required)\s+api\s+key\b"
    r"|\bapi\s+key\s+(?:invalid|missing|expired|rejected|required|not\s+set)\b"
    r"|\boverloaded(?:_error)?\b|\binsufficient_quota\b|\bquota\s+exceeded\b|\bbilling\b"
    r"|\bsession\s+limit\b|\bapp-server\b"
    r"|\bnetwork\s+unreachable\b|\bconnection\s+(?:refused|reset|error|aborted)\b"
    r"|\bcould\s+not\s+resolve\s+host\b|\bdocker\s+daemon\b|\bsandbox\s+setup\b"
    r"|\bout\s+of\s+memory\b|\boom\b|\bsigkill\b|\bexit\s+code\s+137\b"
    r"|\bbad\s+gateway\b|\bservice\s+unavailable\b|\bgateway\s+timeout\b"
    r"|\b(?:claude\s+-p|codex\s+exec|agy)\s+failed\b"
    r")"
)
_HARD_INFRA_RE = re.compile(
    r"(?:"
    r"\bagent_error\b|\binfra(?:_error|\s+error|\s+fail(?:ure)?)\b"
    r"|\bapp-server\b|\b(?:claude\s+-p|codex\s+exec|agy)\s+failed\b"
    r"|\bdocker\s+daemon\b|\bsandbox\s+setup\b|\bnetwork\s+unreachable\b"
    r"|\bcould\s+not\s+resolve\s+host\b"
    r")"
)
_LANGUAGE_EXCEPTION_TOKENS: tuple[str, ...] = (
    "recursionerror",
    "maximum recursion depth",
    "recursion detected",
    "recursion error",
    "stack overflow",
    "keyerror",
    "attributeerror",
    "typeerror",
    "nameerror",
    "importerror",
    "modulenotfounderror",
    "valueerror",
    "indexerror",
    "syntaxerror",
    "indentationerror",
    "zerodivisionerror",
    "runtimeerror",
    "traceback",
    "offset operation raised",
    "unknown module",
    "no ```python",
    "no ```json",
    "invalid json",
    "jsondecodeerror",
    "parse_error",
    "api misuse",
)
_COMPILER_TIMEOUT_RE = re.compile(
    r"(?:compile|render|openscad|cadquery|build123d|freecad|blender|mesh|stl|step|export)"
    r"[^\n]{0,32}(?:timeout|timed\s*out)"
    r"|(?:timeout|timed\s*out)[^\n]{0,32}"
    r"(?:compile|render|openscad|cadquery|build123d|freecad|blender|mesh|stl|step|export)"
)
_PROVIDER_TIMEOUT_RE = re.compile(
    r"(?:provider|api|http|request|read|connect|client|claude|codex|openai|anthropic|gemini|openrouter|agy)"
    r"[^\n]{0,32}(?:timeout|timed\s*out)"
    r"|(?:timeout|timed\s*out)[^\n]{0,32}"
    r"(?:provider|api|http|request|read|connect|client|claude|codex|openai|anthropic|gemini|openrouter|agy)"
)
_GEN_STAGES = frozenset({"gen", "generate", "generation", "provider", "api", "llm", "agent"})
_COMPILE_STAGES = frozenset({"openscad_render", "compile", "render", "cad_compile", "export"})


def seed_count_tier(n_seeds: int) -> str:
    """Return the statistical claim tier for ``n_seeds`` independent seeds."""
    n = max(0, int(n_seeds))
    if n < MIN_SEEDS_NON_EXPLORATORY:
        return "exploratory"
    if n < MIN_SEEDS_CONFIRMATORY:
        return "provisional"
    return "confirmatory"


def seed_count_policy_metadata(n_seeds: int) -> dict[str, Any]:
    """Return structured seed-count policy metadata for a scoreline row or family summary."""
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


def track_seed_count_policy_metadata(per_family_seed_counts: Sequence[int]) -> dict[str, Any]:
    """Return track-level seed policy based on the minimum seed count across scored families.

    Summing seeds across distinct task families would overstate statistical confidence
    (e.g. 10 seeds spread across 6 families has <=2 seeds on some families).
    """
    counts = [max(0, int(c)) for c in per_family_seed_counts if int(c) > 0]
    min_per_family = min(counts) if counts else 0
    meta = seed_count_policy_metadata(min_per_family)
    meta["scope"] = "per_family_min"
    meta["n_seeds_total"] = sum(counts)
    meta["n_families_scored"] = len(counts)
    return meta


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
    bounds: tuple[float, float] | None,
    confidence: float = DEFAULT_BOOTSTRAP_CONFIDENCE,
    n_resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_BOOTSTRAP_SEED,
    decimals: int = 6,
) -> dict[str, Any] | None:
    """Compute a deterministic percentile bootstrap confidence interval for the sample mean.

    ``bounds`` is required (pass ``(0.0, 1.0)`` for pass rates, ``(0.0, 4.0)`` for 0-4 scores,
    or ``None`` for unbounded metrics) so callers never accidentally clamp a 0-4 score to [0, 1].
    """
    if not (0.0 < confidence < 1.0):
        raise ValueError("confidence must lie strictly in (0, 1)")
    if n_resamples < 1:
        raise ValueError("n_resamples must be >= 1")
    if bounds is not None and bounds[0] > bounds[1]:
        raise ValueError("bounds lower limit must be <= upper limit")
    clean = [
        float(v)
        for v in values
        if isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    ]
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
    stage_norm = (stage or "").strip().lower()
    text_norm = (error_text or "").strip().lower()
    combined = f"{stage_norm} {text_norm}".strip()
    if not combined:
        return "other"

    # 1. Explicit HTTP status / provider CLI / host-infra failures.
    if _HTTP_INFRA_RE.search(combined) or _HARD_INFRA_RE.search(combined):
        return "infra_error"
    if _PROVIDER_TIMEOUT_RE.search(combined) and not _COMPILER_TIMEOUT_RE.search(combined):
        return "infra_error"
    if stage_norm in _GEN_STAGES and ("timeout" in text_norm or "timed out" in text_norm):
        return "infra_error"

    # 2. Tool / language / CAD-kernel API misuse (checked before softer infra phrases so
    #    e.g. `KeyError: 'api key'` or `RecursionError` in generated code is blamed on the model).
    for token in _LANGUAGE_EXCEPTION_TOKENS:
        if token in combined:
            return "tool_or_api_misuse"

    # 3. Remaining infrastructure failures (quota, overloaded, OOM/Killed, auth).
    if _INFRA_PHRASE_RE.search(combined):
        return "infra_error"

    # 4. Non-compiling / compiler timeout / bare timeout / render failure.
    if _COMPILER_TIMEOUT_RE.search(combined) or (
        stage_norm in _COMPILE_STAGES and ("timeout" in text_norm or "timed out" in text_norm)
    ):
        return "non_compiling"
    for token in (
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
        "watchdog",
    ):
        if token in combined:
            return "non_compiling"
    if "timeout" in text_norm or "timed out" in text_norm:
        # Bare/unqualified timeout without provider/API context reflects a hung compile/render.
        return "non_compiling"

    # 4. Geometric / physical categories from error text.
    if any(tok in combined for tok in ("unit", "scale mismatch", "meters", "inches")):
        return "unit_or_scale"
    if any(
        tok in combined
        for tok in ("watertight", "manifold", "non-manifold", "self-intersect", "body_count", "topology", "disconnected")
    ):
        return "topology"
    if any(
        tok in combined
        for tok in ("envelope", "clearance", "collision", "interference", "keepout", "keep-out", "alignment", "interface")
    ):
        return "spatial_reasoning"
    if any(
        tok in combined
        for tok in ("wall", "overhang", "undercut", "draft", "drc", "silkscreen", "banned material", "unauthorized material", "budget", "printable", "dfm")
    ):
        return "manufacturability"
    if any(
        tok in combined
        for tok in ("tolerance", "cents", "pitch", "frequency", "drag", "stress", "safety factor", "dimension", "bbox")
    ):
        return "tolerance_miss"

    return "other"


def classify_failed_check(check_record: Mapping[str, Any]) -> str:
    """Assign a canonical failure taxonomy category to a single failed objective check."""
    check = str(check_record.get("check") or "").strip().lower()
    detail = str(check_record.get("detail") or "").strip().lower()
    measured = check_record.get("measured")
    threshold = check_record.get("threshold")

    if check in ("renders", "render", "compiles", "compile", "mesh_exists"):
        err_cat = classify_runner_error(detail, stage="render")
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

    if any(
        tok in check
        for tok in ("wall", "overhang", "undercut", "draft", "printable", "drc", "dfm", "budget", "material", "silkscreen")
    ):
        return "manufacturability"

    if any(
        tok in check
        for tok in ("tolerance", "dim", "hole", "pitch", "acoustic", "cents", "freq", "stress", "drag", "lift", "mass", "volume")
    ):
        ratio = _numeric_ratio(measured, threshold)
        if ratio is not None and (ratio <= 0.2 or ratio >= 5.0):
            return "unit_or_scale"
        return "tolerance_miss"

    # Fall back to detail text classification.
    if detail:
        return classify_runner_error(detail)
    return "other"


def classify_grade_levels(grade: Mapping[str, Any]) -> list[str]:
    """Classify failures from one ``results/**/*.json`` ``grade`` object into distinct categories.

    Returns deduplicated category strings for the single graded trial (at most one entry per
    category per trial), or an empty list when the trial passed all levels.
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

    # Deduplicate within this trial so one trial never inflates a category rate above 1.0.
    return sorted(set(categories))


def build_failure_profile(
    per_trial_categories: Sequence[Sequence[str] | str],
    *,
    n_trials: int,
) -> dict[str, Any]:
    """Aggregate per-trial taxonomy categories into a deterministic per-model failure profile.

    Accepts either a sequence of per-trial category iterables (e.g. ``[["topology", "topology"], []]``)
    or a flat sequence of single-category trial strings. Categories are deduplicated **within each
    trial** so ``counts[cat]`` is the number of trials exhibiting ``cat`` and ``rates[cat]`` is
    strictly the share of trials in ``[0.0, 1.0]``.
    """
    valid = set(FAILURE_TAXONOMY_CATEGORIES)
    counter: Counter[str] = Counter()
    n_failed_trials = 0

    for item in per_trial_categories:
        if isinstance(item, str):
            raw_cats = [item]
        else:
            raw_cats = list(item)
        trial_cats = {str(raw) if str(raw) in valid else "other" for raw in raw_cats if str(raw)}
        if trial_cats:
            n_failed_trials += 1
            for cat in trial_cats:
                counter[cat] += 1

    n_trials_clean = max(0, int(n_trials), n_failed_trials)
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
        "n_failed_trials": n_failed_trials,
        "n_failures": n_failures,
        "counts": counts,
        "rates": rates,
        "dominant_category": dominant,
    }
