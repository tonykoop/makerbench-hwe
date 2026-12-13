"""Lightweight checks before selecting a runner or starting a script container."""

from __future__ import annotations


def is_shore(name: str, spec: dict) -> bool:
    return (
        name == "moving_shore"
        or spec.get("challenge_id") == "moving_shore"
        or spec.get("domain") == "moving-shore"
    )
