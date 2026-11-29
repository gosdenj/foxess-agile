"""Learning what the house does and what the sky does.

Prices are published by Octopus; load and sunlight are not. These four models
supply the second kind, and they are deliberately simple: four coefficients
and four arrays, each updated by an explicit rule, so that what the model has
learned can be read, checked and argued with.

Nothing here talks to the network. The functions take observations and return
the updated state, which is what makes them testable.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .const import (
    DUMP_ALPHA,
    LOAD_ALPHA,
    LOAD_OUTLIER_ALPHA,
    LOAD_OUTLIER_FACTOR,
    PV_BIAS_ALPHA,
    REALISATION_ALPHA,
    SCALE_ALPHA,
    STORAGE_VERSION,
    CONFIDENCE_ERROR_LIMIT,
)

#: Half hours in a day. The clock has 48 of them even on a clock-change day,
#: where two of them do not happen.
SLOTS_PER_DAY = 48


def new_state() -> dict[str, Any]:
    """A model that has learned nothing yet."""
    return {
        "version": STORAGE_VERSION,
        "load": [0.0] * SLOTS_PER_DAY,
        "load_seen": [0] * SLOTS_PER_DAY,
        "scale": 1.0,
        "scale_seen": 0,
        # The house's typical use in each calendar month, a day at a time.
        # Two winters and two summers are better than one, and the pattern
        # repeats, so a month is a month of the year and not a particular
        # year.
        "monthly": {},
        # Whether the shape of a day has been folded in from a half-hourly
        # history.  It is folded in once: doing it again would pull the
        # profile back towards the past.
        "profile_seeded": False,
        # Where the shape of a day came from.  The profile used to be
        # learned from the meter's import readings, which measure the grid
        # rather than the house, so a model that learned its shape that way
        # starts again rather than carry on with a shape that is not the
        # house's.
        "profile_source": "",
        "realisation": 1.0,
        "realisation_seen": 0,
        "realisation_spread": 0.0,
        "pv_bias": [0.0] * SLOTS_PER_DAY,
        "pv_bias_seen": [0] * SLOTS_PER_DAY,
        "dump_score": 0.0,
        "dump_seen": 0,
        "days": 0,
        # The day the model was last taught about, so it is taught once.
        "learned": None,
        # The forecasts that were made, by day and by half hour, so that
        # tomorrow they can be judged against what the sky actually did.
        "pv_forecast": {},
        # The dump that is waiting to be judged.
        "dump_pending": None,
        # The days' savings, and the record of the attempts to settle them.
        # The savings live in the model because the model is what is kept:
        # a running total that was thrown away between polls would be a
        # running total of nothing.
        "savings": {"days": {}, "attempted": {}},
    }


def load_state(stored: dict[str, Any] | None) -> dict[str, Any]:
    """A model from stored data, repaired if it is the wrong shape."""
    state = new_state()
    if not isinstance(stored, dict):
        return state
    for key in state:
        if key in stored:
            state[key] = stored[key]
    # The arrays have a fixed length whatever was stored.
    for key in ("load", "load_seen", "pv_bias", "pv_bias_seen"):
        values = list(state.get(key) or [])
        if len(values) != SLOTS_PER_DAY:
            values = (values + [0.0] * SLOTS_PER_DAY)[:SLOTS_PER_DAY]
        state[key] = values
    if not isinstance(state.get("pv_forecast"), dict):
        state["pv_forecast"] = {}
    if not isinstance(state.get("monthly"), dict):
        state["monthly"] = {}
    savings = state.get("savings")
    if not isinstance(savings, dict):
        savings = {}
    for key in ("days", "attempted"):
        if not isinstance(savings.get(key), dict):
            savings[key] = {}
    state["savings"] = savings
    return state


def clock_slot(moment: datetime, tz: Any) -> int:
    """Which half hour of the day a moment falls in, 0 for 00:00-00:30.

    Keyed by the clock rather than by the position in the day's list, so that
    a day with 46 or 50 half hours still lines up with the ones before it.
    """
    local = moment.astimezone(tz)
    return local.hour * 2 + (0 if local.minute < 30 else 1)


def _number(value: Any, default: float = 0.0) -> float:
    """A number, whatever was stored, or the default."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _numbers(values: Any) -> list[float]:
    """A list of numbers, whatever was stored."""
    return [_number(value) for value in values or []]


# --- the load profile --------------------------------------------------------


def update_load(state: dict[str, Any], observations: list[dict[str, Any]]) -> None:
    """Fold a day's worth of half-hourly consumption into the profile.

    ``observations`` is a list of ``{'slot': clock_slot, 'kwh': float}``.

    The consumption has to be the **house's own**.  The inverter's register
    of what the house used is the only place that is measured hour by hour;
    the meter's readings are what came off the grid, and when the battery is
    charging from the grid that is mostly the battery and not the house.
    """
    for observation in observations or []:
        slot = observation.get("slot")
        try:
            slot = int(slot)
            value = float(observation.get("kwh"))
        except (TypeError, ValueError):
            continue
        if not 0 <= slot < SLOTS_PER_DAY or value < 0:
            continue
        if not state["load_seen"][slot]:
            state["load"][slot] = value
        else:
            alpha = LOAD_ALPHA
            typical = state["load"][slot]
            if typical > 0 and value > typical * LOAD_OUTLIER_FACTOR:
                # An outlier. Fold it in slowly, or one bath becomes the norm.
                alpha = LOAD_OUTLIER_ALPHA
            state["load"][slot] += alpha * (value - typical)
        state["load_seen"][slot] += 1


def reset_profile(state: dict[str, Any]) -> None:
    """Forget the shape of a day.

    The profile is what the house does with its power, and it is only worth
    keeping if it was measured from the house.  A shape learned from
    anything else is thrown away rather than allowed to decay into the
    right one.
    """
    state["load"] = [0.0] * SLOTS_PER_DAY
    state["load_seen"] = [0] * SLOTS_PER_DAY


def update_scale(state: dict[str, Any], day_total: float,
                 expected: float) -> None:
    """Fold in how much the house used against what it should have used.

    ``expected`` is the reference the day is measured against: the house's
    typical use for the month when that is known, and otherwise the
    profile's own daily total.  What comes out is a multiplier on the
    seasonal level, so a house that has started using more - or less - than
    it used to is noticed and carried forward.

    Both numbers are in kilowatt hours of the house's own use.  The meter's
    import readings are not, and putting them here would compare a house
    with a fiction.
    """
    try:
        day_total = float(day_total)
        expected = float(expected)
    except (TypeError, ValueError):
        return
    if expected <= 0 or day_total < 0:
        return
    ratio = day_total / expected
    if not state["scale_seen"]:
        state["scale"] = ratio
    else:
        state["scale"] += SCALE_ALPHA * (ratio - state["scale"])
    state["scale_seen"] += 1
    state["days"] = state.get("days", 0) + 1


def update_monthly(state: dict[str, Any],
                   totals: dict[str, float]) -> None:
    """The house's typical use in each calendar month.

    ``totals`` maps a calendar month - "01" to "12" - to the typical daily
    total for that month, in kWh.

    This is what two years of history is for.  The inverter's own register
    says how much this house uses in each calendar month, and it says
    nothing about the *level* of a January against an August from a single
    recent week.  A house that uses 21 kWh a day in January and 14 in
    August needs a plan that knows the difference, and only a season of
    history knows it.
    """
    for month, value in (totals or {}).items():
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        state["monthly"][str(month)] = value


def load_forecast(state: dict[str, Any], slots: list[dict[str, Any]],
                  tz: Any, fallback_kwh: float = 0.35) -> list[float]:
    """The predicted consumption for each slot, in kWh.

    The profile says *when* the house uses energy; the month says *how
    much*.  Both are in the same units - kilowatt hours of the house's own
    use - so the day's total comes to the month's typical daily total.

    The profile comes from the inverter's own register of house consumption,
    which is the only place the house's use is measured hour by hour.  The
    meter's readings would say what came off the grid, and when the battery
    is charging that is mostly the battery.

    The scale is a multiplier on top of that: a house that has started
    using more than it used to is noticed and carried forward.
    """
    shape = profile_shape(state)
    total = profile_total(state)
    monthly = state.get("monthly") or {}
    scale = _number(state.get("scale"), 1.0)
    out: list[float] = []
    for slot in slots or []:
        index = clock_slot(slot["start"], tz)
        month = slot["start"].astimezone(tz).strftime("%m")
        level = _number(monthly.get(month), 0.0)
        value = shape[index]
        if value is None:
            # No shape for this half hour yet. The month's daily total,
            # spread evenly over the day, is the best guess there is.
            value = (level / SLOTS_PER_DAY) if level > 0 else fallback_kwh
            out.append(max(0.0, value * scale))
            continue
        if total > 0:
            # The month knows the level; the profile says how it is spread
            # across the day. The two are multiplied, and the day's total
            # comes to the month's typical daily total.
            factor = (level / total) * scale if level > 0 else scale
        else:
            factor = scale
        out.append(max(0.0, value * factor))
    return out


def profile_shape(state: dict[str, Any]) -> list[float | None]:
    """The typical consumption in each half hour of the day.

    A half hour the model has never seen is ``None``: it has no shape yet,
    and making one up would be a fiction told with a number.
    """
    values = _numbers(state.get("load"))
    seen = _numbers(state.get("load_seen"))
    out: list[float | None] = []
    for index in range(SLOTS_PER_DAY):
        if index < len(values) and index < len(seen) and seen[index] > 0:
            out.append(values[index])
        else:
            out.append(None)
    return out


def profile_total(state: dict[str, Any]) -> float:
    """What the profile says a whole day adds up to."""
    return sum(value for value in profile_shape(state) if value is not None)


# --- the forecast's accuracy -------------------------------------------------


def update_pv(state: dict[str, Any], forecast: dict[int, float],
              actual: dict[int, float]) -> None:
    """Fold a day's realised sunlight in against what was forecast.

    ``forecast`` and ``actual`` are keyed by clock slot.  The keys may be
    strings as well as numbers: a forecast that has been through storage
    comes back with string keys, because JSON has no other kind of key.
    """
    # The forecast's keys are normalised here, because a forecast that has
    # been saved and read back has string keys and the lookup below is by
    # number.  Without this the per-slot bias is never learned.
    expected_by_slot: dict[int, float] = {}
    for key, value in (forecast or {}).items():
        try:
            expected_by_slot[int(key)] = float(value)
        except (TypeError, ValueError):
            continue

    forecast_total = sum(max(0.0, v) for v in expected_by_slot.values())
    actual_total = sum(max(0.0, v) for v in (actual or {}).values())
    if forecast_total > 0.05:
        ratio = actual_total / forecast_total
        if not state["realisation_seen"]:
            state["realisation"] = ratio
        else:
            state["realisation"] += REALISATION_ALPHA * (ratio - state["realisation"])
        state["realisation_seen"] += 1
        spread = abs(ratio - 1.0)
        state["realisation_spread"] += REALISATION_ALPHA * (
            spread - state["realisation_spread"])

    for slot, value in (actual or {}).items():
        try:
            slot = int(slot)
        except (TypeError, ValueError):
            continue
        if not 0 <= slot < SLOTS_PER_DAY:
            continue
        expected = expected_by_slot.get(slot)
        if expected is None or expected <= 0.02:
            continue
        error = max(0.0, float(value)) - expected
        if not state["pv_bias_seen"][slot]:
            state["pv_bias"][slot] = error
        else:
            state["pv_bias"][slot] += PV_BIAS_ALPHA * (
                error - state["pv_bias"][slot])
        state["pv_bias_seen"][slot] += 1


def slot_trust(state: dict[str, Any], positions: list[int],
               slots: list[dict[str, Any]], forecast: list[float],
               tz: Any) -> dict[str, Any]:
    """How much the forecast can be trusted at the half hours being dumped.

    The per-slot bias is what the forecast has been getting wrong at that
    half hour, in kWh: negative when the forecast has been promising more sun
    than the sky delivers.  The ratio is that bias over the forecast itself,
    which is what makes it comparable between a bright hour and a dim one.

    ``positions`` are the slots being dumped, ``forecast`` the forecast for
    the same slots before the bias was applied.
    """
    total = 0.0
    counted = 0
    samples = 0
    for index in positions or []:
        if index >= len(slots):
            continue
        start = slots[index].get("start")
        if not start:
            continue
        clock = clock_slot(start, tz)
        seen = state["pv_bias_seen"][clock]
        if not seen:
            continue
        samples += seen
        expected = forecast[index] if index < len(forecast) else 0.0
        if expected <= 0.05:
            continue
        total += state["pv_bias"][clock] / expected
        counted += 1
    return {
        "ratio": total / counted if counted else 0.0,
        "slots": counted,
        "samples": samples,
    }


def pv_forecast(state: dict[str, Any], raw: list[float], slots: list[dict[str, Any]],
                tz: Any) -> list[float]:
    """The forecast sunlight for each slot, corrected by what has been learned.

    Only the per-slot bias is applied. The daily realisation factor is kept
    for confidence, not for correction - applying both would count the same
    error twice.
    """
    out: list[float] = []
    for index, slot in enumerate(slots or []):
        value = float(raw[index]) if index < len(raw) else 0.0
        clock = clock_slot(slot["start"], tz)
        if state["pv_bias_seen"][clock]:
            value += state["pv_bias"][clock]
        out.append(max(0.0, value))
    return out


# --- did the dump pay? -------------------------------------------------------


def update_dump(state: dict[str, Any], paid_pence: float, kwh: float) -> None:
    """Fold in what the last dump actually earned, per kWh.

    A negative score is the planner having been wrong; it makes the next dump
    harder to justify.
    """
    try:
        paid_pence = float(paid_pence)
        kwh = float(kwh)
    except (TypeError, ValueError):
        return
    if kwh <= 0.01:
        return
    per_kwh = paid_pence / kwh
    if not state["dump_seen"]:
        state["dump_score"] = per_kwh
    else:
        state["dump_score"] += DUMP_ALPHA * (per_kwh - state["dump_score"])
    state["dump_seen"] += 1


def confidence(state: dict[str, Any]) -> dict[str, Any]:
    """How much the forecast can be trusted, and how the dumps have gone.

    The score is zero until there is enough evidence, so a fresh install
    never dumps on the strength of a forecast it knows nothing about.
    """
    samples = state.get("realisation_seen", 0)
    if not samples:
        score = 0.0
    else:
        error = abs(state["realisation"] - 1.0)
        score = max(0.0, 1.0 - error / CONFIDENCE_ERROR_LIMIT)
        spread = state.get("realisation_spread", 0.0)
        score *= max(0.0, 1.0 - spread / CONFIDENCE_ERROR_LIMIT)
        score *= min(1.0, samples / 7.0)

    dump_samples = state.get("dump_seen", 0)
    if dump_samples:
        # A dump that paid makes the next one easier to justify; one that did
        # not makes it harder.
        #
        # The factor is what the confidence has to beat, so a factor above 1
        # is a higher bar and a factor below 1 is a lower one. It is neutral
        # at 1, which is where it starts: no dumps at all is not evidence
        # either way.
        dump_factor = max(0.5, min(1.5, 1.0 - state["dump_score"] / 20.0))
    else:
        dump_factor = 1.0

    return {
        "score": round(score, 3),
        "dump_factor": round(dump_factor, 3),
        "realisation": round(state.get("realisation", 1.0), 3),
        "spread": round(state.get("realisation_spread", 0.0), 3),
        "dump_score": round(state.get("dump_score", 0.0), 2),
        "samples": samples,
        "dump_samples": dump_samples,
        "days": state.get("days", 0),
        "load_samples": sum(state.get("load_seen", []) or []),
    }
