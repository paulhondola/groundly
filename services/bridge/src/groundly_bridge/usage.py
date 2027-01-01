"""An agent's quota as the bridge passes it on: pools and meters in its own words.

What the agent writes is data. Of its text only a window of a fixed form is passed on; its IDs and
labels are compared and no more, as they can name the student's account or plan."""

import math
import re
from datetime import UTC, datetime, timedelta

from acp.experimental.v2 import schema
from groundly_contracts.acp import WINDOW_PATTERN, Meter, Option, Pool
from groundly_contracts.usage import window_words

from groundly_bridge.profiles import Talk

_POOLS = 20
_METERS = 10
_LABEL = 100
_FURTHEST = timedelta(days=400)
_NO_MODEL = "Another model"


def has_limit(greeted) -> bool:
    """Whether the answer to `initialize` announces `quota/status`."""
    return greeted.capabilities is not None and greeted.capabilities.quota is not None


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def _covered(pool: schema.QuotaPool, offered: list[Option], prefix: str) -> list[Option]:
    """The offered models a pool for one model names."""
    own = pool.label or pool.pool_id.removeprefix("limit:").removeprefix(prefix)
    name = _words(own.removesuffix(" weekly"))
    if not name:
        return []

    def names(words: list[str]) -> bool:
        return words == name or (len(name) == 1 and name[0] in words)

    return [m for m in offered if names(_words(m.id)) or names(_words(m.label))]


def _used(meter: schema.QuotaMeter) -> float | None:
    if meter.status == "exceeded":
        return 100
    used = meter.used_percent
    return min(max(used, 0), 100) if used is not None and math.isfinite(used) else None


def _reset(at: datetime | None, now: datetime) -> datetime | None:
    """Rounded up to the full minute, so that a try at the stated time works."""
    if at is None or not now < at <= now + _FURTHEST:
        return None
    whole = at.astimezone(UTC).replace(second=0, microsecond=0)
    return whole if whole == at else whole + timedelta(minutes=1)


def _meters(sent: list[schema.QuotaMeter], now: datetime) -> list[Meter]:
    meters: list[Meter] = []
    taken: set[str] = set()
    for meter in sent[:_METERS]:
        window = meter.window
        if window is not None and not re.fullmatch(WINDOW_PATTERN, window):
            window = None
        words = window_words(window)
        label = first = f"{words} limit" if words else "limit"
        number = 1
        while label in taken:
            label = f"Other {first}" if number == 1 else f"Other {first} {number}"
            number += 1
        taken.add(label)
        meters.append(
            Meter(
                label=label[0].upper() + label[1:],
                used=_used(meter),
                window=window,
                resets_at=_reset(meter.resets_at, now),
            )
        )
    return meters


def pools_of(
    answer: schema.QuotaStatusResponse, talk: Talk, offered: list[Option], now: datetime
) -> list[Pool]:
    """The pools of an answer to `quota/status`, `offered` being the session's models."""
    pools: list[Pool] = []
    for pool in answer.pools:
        # Matching a pool to the models costs time, and an answer can hold any number of them.
        if len(pools) == _POOLS:
            break
        paid = pool.pool_id == talk.paid_pool
        models, own = None, False
        if pool.pool_id == talk.general_pool:
            label = "Plan"
        elif paid:
            label = "Paid usage"
        elif pool.pool_id.startswith(talk.model_pool):
            covered = _covered(pool, offered, talk.model_pool)
            models = [model.id for model in covered]
            own = talk.own_allowance
            label = ", ".join(model.label for model in covered)[:_LABEL] or _NO_MODEL
        else:
            continue  # its label could name a plan or an organization
        state = pool.state if pool.state in ("available", "exhausted") else "unknown"
        meters = _meters(pool.meters, now)
        pools.append(
            Pool(
                label=label,
                paid=paid,
                models=models,
                own_allowance=own,
                state=state,
                meters=meters,
            )
        )
    return pools
