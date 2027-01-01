"""The shape of an agent's limit, and when it refuses a run."""

import time
from datetime import UTC, datetime

import pytest
from groundly_contracts.acp import AgentUsage, Meter, Option, Pool
from groundly_contracts.usage import reached, window_words
from pydantic import ValidationError

# 09:00 UTC is 11:00 in Bucharest, on winter time.
NOW = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)
TODAY = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)
LATER = datetime(2027, 1, 7, 12, 0, tzinfo=UTC)
OPUS = Option(id="opus", label="Opus 5")
SONNET = Option(id="sonnet", label="Sonnet 5")


@pytest.fixture(autouse=True)
def bucharest():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "Europe/Bucharest")
        time.tzset()
        yield
    time.tzset()


def meter(used=100, window="PT5H", resets_at=TODAY):
    return Meter(label="Limit", used=used, window=window, resets_at=resets_at)


def pool(*meters, paid=False, models=None, state="available", label="Plan", own=False):
    return Pool(
        label=label,
        paid=paid,
        models=models,
        own_allowance=own,
        state=state,
        meters=list(meters),
    )


def sentence(*pools, model=None, now=NOW):
    return reached(AgentUsage(pools=list(pools)), "Claude", model, now)


@pytest.mark.parametrize(
    ("window", "words"),
    [
        ("PT5H", "5-hour"),
        ("PT30M", "30-minute"),
        ("P1D", "daily"),
        ("P7D", "weekly"),
        ("P1W", "weekly"),
        ("P30D", "30-day"),
        ("P2W", "2-week"),
        ("P1M", "monthly"),
        ("P3M", "3-month"),
        (None, None),
        ("P1Y", None),
        ("soon", None),
    ],
)
def test_each_window_has_its_words(window, words):
    assert window_words(window) == words


@pytest.mark.parametrize(
    ("full", "models", "model", "expected"),
    [
        (meter(), None, None, "Claude's 5-hour limit is reached. It resets at 14:00."),
        (
            meter(window="P7D", resets_at=LATER),
            None,
            None,
            "Claude's weekly limit is reached. It resets on 7 January at 14:00.",
        ),
        (
            meter(window="P7D", resets_at=LATER),
            ["opus"],
            OPUS,
            "Claude's weekly limit for Opus 5 is reached. It resets on 7 January at 14:00.",
        ),
        (meter(resets_at=None), None, None, "Claude's 5-hour limit is reached. Try again later."),
        (meter(window=None), None, None, "Claude's usage limit is reached. It resets at 14:00."),
        (
            meter(window=None, resets_at=None),
            None,
            None,
            "Claude's usage limit is reached. Try again later.",
        ),
        # The same day in UTC, the next one here.
        (
            meter(resets_at=datetime(2027, 1, 5, 22, 30, tzinfo=UTC)),
            None,
            None,
            "Claude's 5-hour limit is reached. It resets on 6 January at 00:30.",
        ),
    ],
)
def test_the_sentence_gives_the_reset(full, models, model, expected):
    assert sentence(pool(full, models=models), model=model) == expected


def test_a_reset_after_the_change_to_summer_time_names_that_days_hour():
    weekly = meter(window="P7D", resets_at=datetime(2027, 3, 30, 11, 0, tzinfo=UTC))

    assert sentence(pool(weekly), now=datetime(2027, 3, 25, 9, 0, tzinfo=UTC)) == (
        "Claude's weekly limit is reached. It resets on 30 March at 14:00."
    )


@pytest.mark.parametrize(
    ("pools", "refused"),
    [
        ([pool(state="exhausted")], True),
        ([pool(meter())], True),
        ([pool(meter(), state="unknown")], True),
        ([pool(meter(used=99.9))], False),
        ([pool(meter(used=None), state="unknown")], False),
        ([pool(meter(), paid=True, state="exhausted")], False),
        ([pool(state="exhausted"), pool(paid=True)], True),
        ([], False),
    ],
    ids=[
        "exhausted",
        "full meter",
        "full meter in an unknown pool",
        "99.9",
        "no share",
        "paid pool exhausted",
        "paid pool available",
        "no pools",
    ],
)
def test_what_refuses_a_run(pools, refused):
    assert (sentence(*pools) is not None) is refused


def test_a_models_pool_refuses_only_that_model():
    opus = pool(
        meter(window="P7D"),
        label="Opus 5, Opus 4.6",
        models=["opus", "opus-4-6"],
        state="exhausted",
    )

    assert sentence(opus, model=OPUS) == (
        "Claude's weekly limit for Opus 5 is reached. It resets at 14:00."
    )
    assert sentence(opus, model=SONNET) is None
    assert sentence(opus) is None

    other = pool(meter(), label="Another model", models=[], state="exhausted")
    assert sentence(other, model=OPUS) is None


@pytest.mark.parametrize(
    "own",
    [
        pool(meter(used=1), models=["opus"], own=True),
        pool(meter(used=None), models=["opus"], own=True, state="unknown"),
        pool(models=["opus"], own=True, state="unknown"),
    ],
    ids=["something left", "no share", "no meter"],
)
def test_a_model_with_an_allowance_of_its_own_ignores_the_general_one(own):
    spent = pool(meter(window="P7D", resets_at=LATER), state="exhausted")
    refused = "Claude's weekly limit is reached. It resets on 7 January at 14:00."

    assert sentence(spent, own, model=OPUS) is None
    # Every other choice is still held to the general pool.
    assert sentence(spent, own, model=SONNET) == refused
    assert sentence(spent, own) == refused


def test_a_used_up_allowance_of_its_own_is_the_one_named():
    spent = pool(meter(window="P7D", resets_at=LATER), state="exhausted")
    own = pool(meter(), models=["opus"], own=True, state="exhausted")

    assert sentence(spent, own, model=OPUS) == (
        "Claude's 5-hour limit for Opus 5 is reached. It resets at 14:00."
    )


def test_a_pool_beside_the_plan_does_not_replace_it():
    """Claude's: a used-up plan refuses also a model whose own pool has something left."""
    spent = pool(meter(), state="exhausted")

    assert sentence(spent, pool(meter(used=1), models=["opus"]), model=OPUS) is not None


def test_an_unmatched_allowance_replaces_nothing():
    spent = pool(meter(), state="exhausted")
    other = pool(meter(used=1), label="Another model", models=[], own=True)

    assert sentence(spent, other, model=OPUS) is not None


def test_the_latest_reset_is_named():
    five_hours = meter()
    weekly = meter(window="P7D", resets_at=LATER)
    named = "Claude's weekly limit is reached. It resets on 7 January at 14:00."

    assert sentence(pool(five_hours, weekly)) == named
    assert sentence(pool(weekly), pool(five_hours)) == named
    assert sentence(pool(meter(window="P7D", resets_at=None), five_hours)) == (
        "Claude's 5-hour limit is reached. It resets at 14:00."
    )


def test_an_exhausted_pool_without_a_full_meter():
    short = meter(used=97)

    assert sentence(pool(short, state="exhausted")) == (
        "Claude's 5-hour limit is reached. It resets at 14:00."
    )
    assert sentence(pool(short, meter(used=40, window="P7D"), state="exhausted")) == (
        "Claude's usage limit is reached. Try again later."
    )


@pytest.mark.parametrize(
    "broken",
    [
        lambda: meter(used=101),
        lambda: meter(used=float("nan")),
        lambda: AgentUsage(pools=[pool()] * 21),
        lambda: meter(resets_at=datetime(2027, 1, 5, 12, 0)),
        lambda: meter(window="P1Y"),
        lambda: pool(*[meter()] * 11),
        lambda: pool(models=["m"] * 51),
    ],
    ids=[
        "used 101",
        "used NaN",
        "21 pools",
        "naive time",
        "unknown window",
        "11 meters",
        "51 models",
    ],
)
def test_a_usage_out_of_bounds_is_refused_by_the_contract(broken):
    with pytest.raises(ValidationError):
        broken()
