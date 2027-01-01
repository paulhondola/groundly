"""When an agent's limit refuses a run, and the sentence that says so.

Core asks at the click and the bridge before the prompt; one function keeps them agreeing.
"""

import re
from datetime import UTC, datetime

from groundly_contracts.acp import WINDOW_PATTERN, AgentUsage, Meter, Option

_NAMED = {"P1D": "daily", "P7D": "weekly", "P1W": "weekly", "P1M": "monthly"}
_UNITS = {"D": "day", "W": "week", "M": "month", "TH": "hour", "TM": "minute"}


def window_words(window: str | None) -> str | None:
    if window is None or not re.fullmatch(WINDOW_PATTERN, window):
        return None
    if window in _NAMED:
        return _NAMED[window]
    time_part = "T" if window[1] == "T" else ""
    return f"{int(window[1 + len(time_part) : -1])}-{_UNITS[time_part + window[-1]]}"


def _last_reset(found: tuple[Meter | None, bool]) -> tuple[bool, float]:
    """A meter with a reset time comes before one without, then the latest one."""
    meter = found[0]
    if meter is None or meter.resets_at is None:
        return (False, 0)
    return (True, meter.resets_at.timestamp())


def reached(
    usage: AgentUsage, agent: str, model: Option | None, now: datetime | None = None
) -> str | None:
    """The sentence that refuses a run on `model` (None: the default), or None if it may start."""
    found: list[tuple[Meter | None, bool]] = []  # the meter to name, if its pool is one model's
    chosen = model.id if model else None
    own = any(p.own_allowance and not p.paid and chosen in (p.models or []) for p in usage.pools)
    for pool in usage.pools:
        one_model = pool.models is not None
        # A model with an allowance of its own doesn't use the general pool.
        covered = chosen in pool.models if pool.models is not None else not own
        if pool.paid or not covered:
            continue
        full = [meter for meter in pool.meters if meter.used is not None and meter.used >= 100]
        if not full and pool.state != "exhausted":
            continue
        if not full and len(pool.meters) == 1:
            full = pool.meters
        found += [(meter, one_model) for meter in full] or [(None, one_model)]
    if not found:
        return None

    meter, one_model = max(found, key=_last_reset)
    words = (meter and window_words(meter.window)) or "usage"
    of_model = f" for {model.label}" if one_model and model else ""
    sentence = f"{agent}'s {words} limit{of_model} is reached."
    if meter is None or meter.resets_at is None:
        return f"{sentence} Try again later."
    # Each moment takes this computer's offset of its own day, so summer time is right.
    reset = meter.resets_at.astimezone()
    today = (now or datetime.now(UTC)).astimezone().date()
    day = "" if reset.date() == today else f" on {reset.day} {reset:%B}"
    return f"{sentence} It resets{day} at {reset:%H:%M}."
