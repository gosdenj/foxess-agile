"""The writer: a plan in, a schedule on the inverter, and proof it took.

The FoxESS Mode Scheduler takes a list of time windows, each with a work mode
and some limits, and **replaces** the whole schedule with them. There is no
patch and no merge, so a write is a read-modify-write and a mistake loses
whatever was there.

The work here is therefore in three parts:

* turning a plan of half hours into the fewest windows that express it,
* checking those windows against the limits the device itself declares,
* and proving afterwards that the schedule on the inverter is the one that
  was asked for.

The last part matters more than it looks. A write can answer ``errno: 0`` and
change nothing, and the only way to know is to read it back.
"""

from __future__ import annotations

from typing import Any

from .const import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_HOLD,
    ACTION_HOLD_NO_EXPORT,
    ACTION_HOLD_NO_IMPORT,
)
from .foxess_api import FoxESSError, normalise_groups

#: The work modes that hold the battery rather than force it either way.
HOLD_MODES = (ACTION_HOLD, ACTION_HOLD_NO_EXPORT, ACTION_HOLD_NO_IMPORT)

#: The device will not accept a charge or discharge target below this.
MIN_FD_SOC = 10


class WriteError(Exception):
    """Raised when the schedule could not be written, or did not take."""


def _clamp(value: float, low: float, high: float, fallback: float) -> float:
    """A value inside the range the device declared."""
    if value < low:
        return low
    if value > high:
        return high
    return value


def _declared(properties: dict[str, Any], name: str,
              fallback_low: float, fallback_high: float) -> tuple[float, float]:
    """The range the device declares for a field."""
    entry = (properties or {}).get(name) or {}
    span = entry.get("range") or {}
    low = span.get("min")
    high = span.get("max")
    try:
        low = float(low)
    except (TypeError, ValueError):
        low = fallback_low
    try:
        high = float(high)
    except (TypeError, ValueError):
        high = fallback_high
    if high < low:
        low, high = fallback_low, fallback_high
    return low, high


def _minutes(slot: dict[str, Any]) -> tuple[int, int]:
    """The start of a slot as hours and minutes."""
    start = slot.get("start")
    if not start:
        return 0, 0
    return int(start.hour), int(start.minute)


def _end_of(slot: dict[str, Any]) -> tuple[int, int]:
    """The end of a slot, as the clock reads it."""
    end = slot.get("end")
    if not end:
        return 23, 59
    hour, minute = int(end.hour), int(end.minute)
    if minute == 0 and hour == 0:
        # The end of the day is the end of the day, not the start of it.
        return 23, 59
    if minute == 0:
        return (hour - 1) if hour > 0 else 23, 59
    return hour, minute - 1


def _start_minutes(window: dict[str, Any]) -> int:
    """Where a window begins, in minutes after midnight."""
    return int(window["start_hour"]) * 60 + int(window["start_minute"])


def _end_minutes(window: dict[str, Any]) -> int:
    """Where a window ends, in minutes after midnight."""
    return int(window["end_hour"]) * 60 + int(window["end_minute"])


def _touching(previous: dict[str, Any], following: dict[str, Any]) -> bool:
    """True when one window ends the minute before the next one begins.

    The comparison is in minutes, not in the hour and minute fields, because
    a window ending at 09:59 is followed by one starting at 10:00 even though
    the minute field goes from 59 to 0. Getting that wrong stops two
    neighbouring windows from ever joining, which is how a plan ends up with
    more windows than the inverter will take.
    """
    return _end_minutes(previous) + 1 == _start_minutes(following)


def groups_from_plan(plan_slots: list[dict], settings: dict[str, Any],
                     budget: int = 0) -> list[dict]:
    """The fewest windows that express the plan.

    Half hours that do the same thing with the same limits become one window.
    If that is still more windows than the inverter will take, the windows
    that matter least are folded into plain holds - the ones where being
    right about the time of day would gain the least - until it fits.

    *budget* is how many windows the inverter will take.  Zero means "as
    many as it will take", which is what the device reports and what the
    coordinator passes: a budget set too low would fold away windows that
    the inverter had room for, and every folded window is money left on the
    table.

    The windows are returned in the shape ``scheduler/enable`` wants, with
    ``extraParam`` already filled in.
    """
    if not plan_slots:
        return []

    inverter_kw = float(settings.get("inverter_kw", 5.0))
    reserve_soc = int(settings.get("reserve_soc", 30))
    max_soc = int(settings.get("max_soc", 95))
    pv_limit = int(float(settings.get("array_kwp", 5.53)) * 1000)
    properties = settings.get("properties") or {}
    fd_low, fd_high = _declared(properties, "fdsoc", 10, 100)
    pwr_low, pwr_high = _declared(properties, "fdpwr", 1, 10500)
    soc_low, soc_high = _declared(properties, "minsocongrid", 10, 100)
    max_low, max_high = _declared(properties, "maxsoc", 10, 100)
    pv_low, pv_high = _declared(properties, "pvlimit", 0, 20000)
    import_low, import_high = _declared(properties, "importlimit", 0, 100000)
    export_low, export_high = _declared(properties, "exportlimit", 0, 100000)

    # 1. Windows of exactly the same thing.
    windows: list[dict[str, Any]] = []
    for slot in plan_slots:
        mode = slot.get("mode", ACTION_HOLD)
        start_hour, start_minute = _minutes(slot)
        end_hour, end_minute = _end_of(slot)
        key = (mode, slot.get("import_limit_w"), slot.get("export_limit_w"))
        if windows and windows[-1]["key"] == key and \
                _end_minutes(windows[-1]) + 1 == start_hour * 60 + start_minute:
            window = windows[-1]
            window["end_hour"] = end_hour
            window["end_minute"] = end_minute
            window["kw"] = max(window["kw"], slot.get("kw", 0.0))
            window["fd_soc"] = slot.get("fd_soc", window["fd_soc"])
            window["gain_p"] = window.get("gain_p", 0.0) + slot.get("gain_p", 0.0)
            window["slots"] += 1
            continue
        windows.append({
            "key": key,
            "mode": mode,
            "start_hour": start_hour,
            "start_minute": start_minute,
            "end_hour": end_hour,
            "end_minute": end_minute,
            "kw": slot.get("kw", 0.0),
            "fd_soc": slot.get("fd_soc", max_soc),
            "import_limit_w": slot.get("import_limit_w", int(inverter_kw * 1000)),
            "export_limit_w": slot.get("export_limit_w", int(inverter_kw * 1000)),
            "gain_p": slot.get("gain_p", 0.0),
            "slots": 1,
        })

    # 2. Too many for the inverter: fold the least valuable away.
    #
    # The plan is coarsened by keeping the windows with the largest economic
    # effect and filling the rest with a safe hold, so the windows are folded
    # one at a time, least valuable first, until the plan fits. Only when
    # there is nothing left to fold - every window is already a hold and they
    # still do not all match - are two neighbours joined to make room.
    if budget > 0:
        budget = max(1, int(budget))
    else:
        # As many as it will take: nothing is folded away.
        budget = max(1, len(windows))
    while len(windows) > budget:
        before = len(windows)

        # The window that gains the least from being itself.
        candidates = [index for index, window in enumerate(windows)
                      if window["mode"] != ACTION_HOLD]
        if candidates:
            victim = min(candidates, key=lambda index: windows[index]["gain_p"])
            window = windows[victim]
            window["mode"] = ACTION_HOLD
            window["kw"] = 0.0
            window["import_limit_w"] = int(inverter_kw * 1000)
            window["export_limit_w"] = int(inverter_kw * 1000)
            window["fd_soc"] = max_soc
            # Its value has been given up, so it must not be picked again.
            window["gain_p"] = 0.0
            window["key"] = (ACTION_HOLD, window["import_limit_w"],
                             window["export_limit_w"])
            windows = _merge_neighbours(windows)
            # Folding one window does not always make room on its own, but
            # there is usually another window worth folding, so the loop goes
            # round again rather than giving up here.
            continue

        # Everything is already a hold. Join two neighbours, which always
        # makes room.
        windows = _merge_pair(windows)
        if len(windows) >= before:
            # Nothing left to join. Stop rather than spin.
            break

    # 3. Into the shape the API wants.
    groups: list[dict[str, Any]] = []
    for window in windows:
        mode = window["mode"]
        if mode == ACTION_CHARGE:
            work = "ForceCharge"
        elif mode == ACTION_DISCHARGE:
            work = "ForceDischarge"
        else:
            work = "SelfUse"

        fd_pwr = int(round(_clamp(window["kw"] * 1000, pwr_low, pwr_high,
                                  inverter_kw * 1000)))
        if fd_pwr <= 0:
            fd_pwr = int(max(1, min(pwr_high, inverter_kw * 1000)))
        fd_soc = int(round(_clamp(window["fd_soc"], fd_low, fd_high, max_soc)))
        # The reserve is the user's setting, and it is not negotiable: it is
        # what the battery keeps back for a power cut.  The device's declared
        # range may raise it, but it may not lower it - a reserve that is
        # quietly smaller than the one asked for is not a reserve, and the
        # plan is made against the reserve the user gave.
        reserve = int(max(reserve_soc, soc_low))
        if reserve > fd_soc:
            fd_soc = reserve
        ceiling = int(round(_clamp(max_soc, max_low, max_high, max_soc)))
        if ceiling < fd_soc:
            ceiling = fd_soc

        groups.append({
            "startHour": window["start_hour"],
            "startMinute": window["start_minute"],
            "endHour": window["end_hour"],
            "endMinute": window["end_minute"],
            "workMode": work,
            "enable": 1,
            "extraParam": {
                "fdPwr": fd_pwr,
                "fdSoc": fd_soc,
                "maxSoc": ceiling,
                "minSocOnGrid": reserve,
                "importLimit": int(round(_clamp(window["import_limit_w"],
                                               import_low, import_high,
                                               inverter_kw * 1000))),
                "exportLimit": int(round(_clamp(window["export_limit_w"],
                                                export_low, export_high,
                                                inverter_kw * 1000))),
                "pvLimit": int(round(_clamp(pv_limit, pv_low, pv_high, 20000))),
                "reactivePower": 0,
                "secondWorkMode": "SelfUse",
            },
        })
    return groups


def _merge_neighbours(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join windows that have become identical and touch."""
    out: list[dict[str, Any]] = []
    for window in windows:
        if out and out[-1]["key"] == window["key"] and _touching(out[-1], window):
            previous = out[-1]
            previous["end_hour"] = window["end_hour"]
            previous["end_minute"] = window["end_minute"]
            previous["kw"] = max(previous["kw"], window["kw"])
            previous["fd_soc"] = window["fd_soc"]
            previous["gain_p"] = previous.get("gain_p", 0.0) + window.get("gain_p", 0.0)
            previous["slots"] = previous.get("slots", 1) + window.get("slots", 1)
            continue
        out.append(window)
    return out


def _merge_pair(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Join the two neighbouring windows that cost least to join.

    Joining two windows means one of the two actions is given up, so the
    cheaper pair is the one where the less valuable action is the one that
    goes. The survivor's action covers the whole of the joined window, which
    is safe on the inverter: a forced charge stops at its target and a forced
    discharge stops at its target too.
    """
    if len(windows) < 2:
        return windows
    best = 0
    best_cost = float("inf")
    for index in range(len(windows) - 1):
        cost = min(windows[index].get("gain_p", 0.0),
                   windows[index + 1].get("gain_p", 0.0))
        if cost < best_cost:
            best_cost = cost
            best = index
    left = windows[best]
    right = windows[best + 1]
    survivor, discarded = (left, right) \
        if left.get("gain_p", 0.0) >= right.get("gain_p", 0.0) else (right, left)
    merged = dict(survivor)
    merged["start_hour"] = left["start_hour"]
    merged["start_minute"] = left["start_minute"]
    merged["end_hour"] = right["end_hour"]
    merged["end_minute"] = right["end_minute"]
    merged["kw"] = max(left.get("kw", 0.0), right.get("kw", 0.0))
    if survivor["mode"] == discarded["mode"]:
        merged["fd_soc"] = max(left.get("fd_soc", 0), right.get("fd_soc", 0))
    merged["gain_p"] = survivor.get("gain_p", 0.0)
    merged["slots"] = left.get("slots", 1) + right.get("slots", 1)
    merged["key"] = (merged["mode"], merged["import_limit_w"],
                     merged["export_limit_w"])
    return windows[:best] + [merged] + windows[best + 2:]


def validate(groups: list[dict], allow_overlaps: bool = False) -> list[str]:
    """The problems that would make the inverter refuse the schedule.

    Every one of these has been seen to come back as ``errno 40257`` with no
    useful message, so they are checked here first.

    Overlapping windows are a problem for a *plan*, because a plan is meant to
    say what the inverter does at every moment and two windows saying
    different things is a contradiction. They are not a problem for a
    *restore*: the schedule being restored is the one the device was already
    running, and FoxESS's own app writes overlapping windows - the
    full-day ``SelfUse`` group over three narrower ones is what the app
    leaves on the inverter. Refusing to put back what was there would take
    away the safety net exactly when it is needed, so the caller says
    ``allow_overlaps`` when it is restoring.
    """
    problems: list[str] = []
    if not groups:
        return ["the plan is empty"]
    for group in groups:
        start = group["startHour"] * 60 + group["startMinute"]
        end = group["endHour"] * 60 + group["endMinute"]
        label = f"{group['startHour']:02d}:{group['startMinute']:02d}-" \
                f"{group['endHour']:02d}:{group['endMinute']:02d}"
        if end <= start:
            problems.append(f"{label}: the window ends before it starts")
        params = group.get("extraParam") or {}
        fd_soc = params.get("fdSoc", 0)
        reserve = params.get("minSocOnGrid", 0)
        if fd_soc < MIN_FD_SOC:
            problems.append(f"{label}: the charge target {fd_soc}% is below "
                            f"the {MIN_FD_SOC}% the inverter accepts")
        if reserve > fd_soc:
            problems.append(f"{label}: the reserve {reserve}% is above the "
                            f"target {fd_soc}%")
        if params.get("fdPwr", 0) <= 0:
            problems.append(f"{label}: the power must not be zero")
    if allow_overlaps:
        return problems
    for index, group in enumerate(groups):
        start = group["startHour"] * 60 + group["startMinute"]
        end = group["endHour"] * 60 + group["endMinute"]
        for other in groups[index + 1:]:
            other_start = other["startHour"] * 60 + other["startMinute"]
            other_end = other["endHour"] * 60 + other["endMinute"]
            if start < other_end and other_start < end:
                problems.append(
                    f"{group['startHour']:02d}:{group['startMinute']:02d}-"
                    f"{group['endHour']:02d}:{group['endMinute']:02d} overlaps "
                    f"{other['startHour']:02d}:{other['startMinute']:02d}-"
                    f"{other['endHour']:02d}:{other['endMinute']:02d}")
    return problems


def _comparable(groups: list[dict]) -> list[tuple]:
    """Groups reduced to what matters when comparing two schedules."""
    out = []
    for group in groups:
        params = group.get("extraParam") or {}
        out.append((
            group.get("startHour"), group.get("startMinute"),
            group.get("endHour"), group.get("endMinute"),
            group.get("workMode"),
            params.get("fdPwr"), params.get("fdSoc"),
            params.get("minSocOnGrid"), params.get("maxSoc"),
            params.get("importLimit"), params.get("exportLimit"),
        ))
    return sorted(out)


def write(foxess: Any, groups: list[dict],
          allow_overlaps: bool = False) -> dict[str, Any]:
    """Write the schedule and prove it took.

    Returns a report. Raises WriteError when the write is refused or when the
    read-back does not match, because a schedule that was not applied is not
    a schedule.

    ``allow_overlaps`` is for putting back a schedule that was already on the
    inverter: the device's own app writes overlapping windows, and a restore
    that refused them would not be a restore.
    """
    # What goes on the wire. The device's own placeholder groups are dropped
    # here, and the checks below are made against what will actually be
    # written rather than against what was handed in.
    payload = normalise_groups(groups)
    problems = validate(payload, allow_overlaps=allow_overlaps)
    if problems:
        raise WriteError("; ".join(problems))
    try:
        foxess.scheduler_set(payload)
    except FoxESSError as exc:
        raise WriteError(f"the inverter refused the schedule: {exc}") from exc

    try:
        back = foxess.scheduler_get()
    except FoxESSError as exc:
        raise WriteError(f"the schedule was written but could not be read "
                         f"back: {exc}") from exc

    # The read-back is put through the same normalising as what was sent:
    # the device may answer with the parameters nested, with them as a JSON
    # string, or with them inlined at the top of the group, and it may hold
    # placeholder groups of its own.  Comparing the two shapes as they came
    # off the wire would either crash or report a write that took as a
    # write that did not.
    written = _comparable(payload)
    read_back = _comparable(normalise_groups(back.get("groups") or []))
    if written != read_back:
        raise WriteError(
            "the inverter accepted the schedule but the schedule on the "
            f"inverter is not the one that was sent ({len(written)} windows "
            f"sent, {len(read_back)} read back)")
    return {"written": len(payload), "verified": True}
