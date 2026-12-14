"""Offline validation of one planned measurement per independent unit."""

import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import re
import stat


class Invalid(ValueError):
    """The plan, observations or supporting files failed validation."""


def require(ok, message):
    if not ok:
        raise Invalid(message)


def fields(obj, names):
    require(
        type(obj) is dict and obj.keys() == set(names.split()),
        "expected exactly " + names,
    )


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def checked_float(token):
    value = float(token)
    require(math.isfinite(value), "nonfinite number")
    if value == 0:
        try:
            require(Decimal(token).is_zero(), "number underflows to zero")
        except InvalidOperation as exc:
            raise Invalid("invalid exponent") from exc
    return value


def read_json(path):
    try:
        return json.loads(
            Path(path).read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_float=checked_float,
            parse_constant=checked_float,
        )
    except Invalid:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise Invalid("unreadable or invalid JSON") from exc


def label(value):
    require(
        type(value) is str
        and 0 < len(value) <= 100
        and value.isprintable()
        and value == value.strip(),
        "invalid label",
    )


def identifier(value):
    require(
        type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value),
        "invalid sampling unit ID",
    )


def finite(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def bind(root, reference, cache):
    fields(reference, "file sha256")
    name, digest = reference["file"], reference["sha256"]
    require(
        type(name) is str
        and re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,126}[a-z0-9]|[a-z0-9]", name),
        "expected a local evidence basename",
    )
    require(
        type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest), "invalid SHA-256"
    )
    if name not in cache:
        path = root / name
        try:
            info = path.lstat()
            require(
                stat.S_ISREG(info.st_mode) and info.st_size > 0,
                "expected a nonempty regular evidence file",
            )
            h = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(65536), b""):
                    h.update(block)
            cache[name] = (h.hexdigest(), (info.st_dev, info.st_ino))
        except OSError as exc:
            raise Invalid("cannot read evidence") from exc
    actual, identity = cache[name]
    require(actual == digest, "evidence digest mismatch")
    return identity


def validate(plan, batch, evidence_dir):
    """Validate decoded JSON against a caller-supplied plan. Return coverage."""
    fields(plan, "schema quantity unit sampling_unit expected_ids")
    fields(batch, "schema quantity unit sampling_unit records")
    require(
        plan["schema"] == "sampling-plan/v1" and batch["schema"] == "observations/v1",
        "unsupported schema",
    )
    for key in ("quantity", "unit", "sampling_unit"):
        label(plan[key])
        require(batch[key] == plan[key], "plan mismatch for " + key)
    ids = plan["expected_ids"]
    require(type(ids) is list and ids, "expected a nonempty sampling plan")
    for item in ids:
        identifier(item)
    remaining = set(ids)
    require(len(remaining) == len(ids), "duplicate planned unit")
    require(type(batch["records"]) is list, "expected a records array")
    cache, raw_files, calibrations = {}, set(), set()
    missing = {}
    for row in batch["records"]:
        fields(row, "id state value standard_uncertainty raw calibration reason")
        item = row["id"]
        identifier(item)
        require(item in remaining, "duplicate or unplanned unit")
        remaining.remove(item)
        if row["state"] == "missing":
            label(row["reason"])
            require(
                all(
                    row[k] is None
                    for k in ("value", "standard_uncertainty", "raw", "calibration")
                ),
                "missing record must have null measurement fields",
            )
            missing[item] = row["reason"]
        else:
            require(
                row["state"] == "observed" and row["reason"] is None,
                "expected observed with null reason or missing with reason",
            )
            require(finite(row["value"]), "expected finite measurement")
            u = row["standard_uncertainty"]
            require(finite(u) and u >= 0, "expected finite nonnegative uncertainty")
            raw_files.add(bind(Path(evidence_dir), row["raw"], cache))
            calibrations.add(bind(Path(evidence_dir), row["calibration"], cache))
            require(
                raw_files.isdisjoint(calibrations), "file used in both evidence roles"
            )
    require(not remaining, "planned unit omitted")
    return {
        "expected": len(ids),
        "observed": len(ids) - len(missing),
        "missing": missing,
        "complete": not missing,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("plan", "batch", "evidence_dir"):
        parser.add_argument(arg)
    args = parser.parse_args()
    try:
        summary = validate(
            read_json(args.plan), read_json(args.batch), args.evidence_dir
        )
    except Invalid as exc:
        parser.error(str(exc))
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
