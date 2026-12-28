"""Reusable schema-1 progress metadata for a CUE, not an authority token."""

from __future__ import annotations

import re

STATES = frozenset({"running", "completed", "failed", "uncertain", "cancelled"})
TERMINAL = STATES - {"running"}


def checked_progress(value):
    """Validate only producer-reported progress, never infer a percentage."""
    if (not isinstance(value, dict)
            or set(value) != {"update_id", "revision", "state", "value", "maximum"}
            or not isinstance(value["update_id"], str)
            or not re.fullmatch(r"[0-9a-f]{32}", value["update_id"])
            or type(value["revision"]) is not int
            or not 0 <= value["revision"] < 2**31
            or not isinstance(value["state"], str) or value["state"] not in STATES):
        raise ValueError("Invalid CUE progress identity or state")
    current, maximum = value["value"], value["maximum"]
    if not (current is None and maximum is None) and not (
            type(current) is int and type(maximum) is int
            and 0 <= current <= maximum < 2**31 and maximum > 0):
        raise ValueError("Invalid CUE progress measurement")
    return dict(value)


def progress_key(event):
    return event["producer"], event["kind"], event["details"]["progress"]["update_id"]
