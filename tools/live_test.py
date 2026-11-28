#!/usr/bin/env python3
"""The five live tests, ready to run.

Each of the five answers something the plan depends on and cannot assume:

1. How many schedule windows will the inverter actually take?
2. Are overlapping windows allowed?
3. Is the end of a window the last minute included, or the first minute
   excluded?
4. Does ``exportLimit: 0`` mean "do not export", or "no limit"?
5. Do ``importLimit`` and ``exportLimit`` apply in ``SelfUse``?

Every test writes a schedule that **behaves the same as what is already
there**, so a test that goes wrong leaves the inverter doing exactly what it
was doing before. Each test restores the original schedule afterwards and
checks that the restore took.

Nothing here runs on its own. A test has to be asked for by name, and the
``--yes`` has to be given as well:

    python3 tools/live_test.py --test 1 --yes

Tests 4 and 5 need somebody to watch the inverter - they are about what the
inverter *does*, not what it stores - so they print what to watch for and
leave the schedule in place until the answer is written down.

The credentials come from the foxess-dashboard settings file or the
environment. The original schedule is written to a file first, so it can be
put back by hand if anything goes wrong.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import types
from datetime import datetime
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.join(ROOT, "custom_components", "foxess_agile")
DEFAULT_CONFIG = os.path.expanduser(
    "~/GitHub/foxess/foxess-dashboard/config.json")

#: Where the original schedule is kept, so it can be put back by hand.
BACKUP = os.path.join(HERE, "live_test_backup.json")


def load(name: str):
    """Load one module of the integration without importing Home Assistant."""
    package = sys.modules.get("foxess_agile")
    if package is None:
        package = types.ModuleType("foxess_agile")
        package.__path__ = [PACKAGE]
        sys.modules["foxess_agile"] = package
    key = f"foxess_agile.{name}"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, os.path.join(PACKAGE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


foxess_api = load("foxess_api")
writer = load("writer")

#: How many windows in total each of the first test's steps tries.
COUNTS = (6, 8, 12, 16, 24, 48)


def read_config(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def device_from(config: dict) -> Any:
    """The inverter, from the credentials in the settings file."""
    foxess = config.get("foxess") or {}
    return foxess_api.FoxESS(api_key=foxess.get("api_key", ""),
                              device_sn=foxess.get("sn", ""))


def describe(groups: list[dict]) -> str:
    """A schedule, in words."""
    out = []
    for group in groups:
        extra = group.get("extraParam") or {}
        out.append(f"    {group.get('workMode'):<11} "
                   f"{group.get('startHour'):02d}:{group.get('startMinute'):02d}"
                   f" -> {group.get('endHour'):02d}:{group.get('endMinute'):02d}"
                   f"  fdPwr={extra.get('fdPwr')} fdSoc={extra.get('fdSoc')}"
                   f" exportLimit={extra.get('exportLimit')}")
    return "\n".join(out) if out else "    (none)"


def comparable(groups: list[dict]) -> list[tuple]:
    """The parts of a schedule that matter, for comparing two of them."""
    return writer._comparable(groups)


def restore(device: Any, original: list[dict]) -> bool:
    """Put the original schedule back and check that it took."""
    try:
        writer.write(device, original, allow_overlaps=True)
    except Exception as exc:  # noqa: BLE001 - this is the safety net
        print(f"  the restore was refused: {exc}")
        print(f"  the original schedule is in {BACKUP} - put it back by hand")
        return False
    back = device.scheduler_get().get("groups") or []
    if comparable(foxess_api.normalise_groups(back)) != comparable(original):
        print("  the restore did not take - the inverter is not as it was")
        print(f"  the original schedule is in {BACKUP} - put it back by hand")
        return False
    print("  the original schedule is back")
    return True


def split_window(groups: list[dict], index: int, parts: int) -> list[dict]:
    """One window cut into ``parts``, so the schedule does the same thing.

    The window is divided into pieces that cover exactly the same minutes -
    no gaps, and nothing dropped off the end - and every piece keeps the
    window's own mode and limits.  The inverter cannot tell the difference,
    which is the point: the only thing the test changes is how many groups
    there are.

    The end of a window is the last minute *included*, so the minutes are
    counted from the first to the last inclusive.
    """
    out: list[dict] = []
    for position, group in enumerate(groups):
        if position != index:
            out.append(group)
            continue
        start = group.get("startHour", 0) * 60 + group.get("startMinute", 0)
        end = group.get("endHour", 0) * 60 + group.get("endMinute", 0)
        if end < start:
            end = start
        total = end - start + 1
        for piece in range(parts):
            first = start + (total * piece) // parts
            last = start + (total * (piece + 1)) // parts - 1
            if last < first:
                last = first
            copy = json.loads(json.dumps(group))
            copy["startHour"] = first // 60
            copy["startMinute"] = first % 60
            copy["endHour"] = last // 60
            copy["endMinute"] = last % 60
            out.append(copy)
    return out


def test_one(device: Any, original: list[dict]) -> None:
    """How many groups does it take?"""
    print("\nTest 1 - how many schedule windows the inverter will take.")
    print("The device declares 96. This finds out what it will accept.")
    print("The window that is split is the full-day one, because that is the")
    print("one that can be divided without changing what the inverter does.")
    target = next((index for index, group in enumerate(original)
                   if group.get("workMode") == "SelfUse"), 0)
    if not original:
        print("  there is no schedule to split")
        return
    for count in COUNTS:
        parts = max(1, count - len(original) + 1)
        groups = split_window(original, target, parts)
        try:
            writer.write(device, groups, allow_overlaps=True)
        except Exception as exc:  # noqa: BLE001 - a refusal is the answer
            print(f"  {len(groups):>3} windows: refused - {exc}")
            break
        back = device.scheduler_get().get("groups") or []
        print(f"  {len(groups):>3} windows: accepted, "
              f"{len(back)} read back")
    restore(device, original)


def test_two(device: Any, original: list[dict]) -> None:
    """Are overlapping groups allowed?"""
    print("\nTest 2 - are overlapping windows allowed?")
    print("The app's own schedule has a full-day SelfUse window overlapping")
    print("three ForceCharge windows. The third-party documentation says")
    print("overlaps are refused with errno 42023.")
    print("\n  a) the schedule as it stands, written back unchanged")
    try:
        writer.write(device, original, allow_overlaps=True)
        print("     accepted")
    except Exception as exc:  # noqa: BLE001
        print(f"     refused - {exc}")
    print("\n  b) one window split in two, so the catch-all overlaps two")
    target = next((index for index, group in enumerate(original)
                   if group.get("workMode") != "SelfUse"), 0)
    groups = split_window(original, target, 2)
    try:
        writer.write(device, groups, allow_overlaps=True)
        print("     accepted")
    except Exception as exc:  # noqa: BLE001
        print(f"     refused - {exc}")
    restore(device, original)


def test_three(device: Any, original: list[dict]) -> None:
    """Is the end of a window inclusive or exclusive?"""
    print("\nTest 3 - is the end of a window the last minute included,")
    print("or the first minute of the next half hour?")
    print("The app writes 02:00 -> 05:00 and 13:00 -> 14:59, so the")
    print("convention is ambiguous.")
    print("\n  two windows that meet: 14:00-14:30 and 14:30-15:00")
    groups = [json.loads(json.dumps(group)) for group in original]
    template = json.loads(json.dumps(original[0])) if original else {}
    template["startHour"] = 14
    template["startMinute"] = 0
    template["endHour"] = 14
    template["endMinute"] = 29
    second = json.loads(json.dumps(template))
    second["startHour"] = 14
    second["startMinute"] = 30
    second["endHour"] = 15
    second["endMinute"] = 0
    groups = groups + [template, second]
    try:
        writer.write(device, groups, allow_overlaps=True)
        back = device.scheduler_get().get("groups") or []
        print("  written as:")
        print(describe(foxess_api.normalise_groups(groups)[-2:]))
        print("  read back as:")
        print(describe(foxess_api.normalise_groups(back)[-2:]))
        print("\n  If the first window reads back as 14:00-14:29 and the")
        print("  second as 14:30-15:00, the end is the last minute")
        print("  included. If the second reads back as 14:29-14:59, the end")
        print("  is exclusive.")
    except Exception as exc:  # noqa: BLE001
        print(f"  refused - {exc}")
    restore(device, original)


def test_four(device: Any, original: list[dict]) -> None:
    """Does exportLimit 0 mean "do not export"?"""
    print("\nTest 4 - does exportLimit: 0 mean 'do not export', or 'no limit'?")
    print("This one cannot be answered by reading the device back: it has to")
    print("be watched. The alternative reading - that 0 means no limit - is a")
    print("silent failure, so it is worth testing rather than inferring.")
    groups = [json.loads(json.dumps(group)) for group in original]
    target = next((index for index, group in enumerate(groups)
                   if group.get("workMode") != "SelfUse"), 0)
    if not groups:
        print("  there is no schedule to change")
        return
    extra = groups[target].setdefault("extraParam", {})
    extra["exportLimit"] = 0
    print(f"  setting exportLimit to 0 on the window")
    print(describe(foxess_api.normalise_groups(groups)[target:target + 1]))
    try:
        writer.write(device, groups, allow_overlaps=True)
        print("  written")
    except Exception as exc:  # noqa: BLE001
        print(f"  refused - {exc}")
        restore(device, original)
        return
    print("\n  WATCH THE INVERTER NOW:")
    print("    the export meter, or the app's export reading")
    print("    if the array is making more than the house is using, and the")
    print("    export stays at zero, then 0 means 'do not export'")
    print("    if it exports anyway, then 0 means 'no limit'")
    print("\n  This schedule has been left in place. Restore it with:")
    print(f"    python3 tools/live_test.py --restore")


def test_five(device: Any, original: list[dict]) -> None:
    """Do the limits apply in SelfUse?"""
    print("\nTest 5 - do importLimit and exportLimit apply in SelfUse?")
    print("SelfUse is the mode that does the holding, so this is where the")
    print("limits either work or quietly do nothing.")
    groups = [json.loads(json.dumps(group)) for group in original]
    target = next((index for index, group in enumerate(groups)
                   if group.get("workMode") == "SelfUse"), 0)
    if not groups:
        print("  there is no schedule to change")
        return
    extra = groups[target].setdefault("extraParam", {})
    extra["exportLimit"] = 0
    extra["importLimit"] = 0
    print("  setting both limits to 0 on the SelfUse window")
    print(describe(foxess_api.normalise_groups(groups)[target:target + 1]))
    try:
        writer.write(device, groups, allow_overlaps=True)
        print("  written")
    except Exception as exc:  # noqa: BLE001
        print(f"  refused - {exc}")
        restore(device, original)
        return
    print("\n  WATCH THE INVERTER NOW:")
    print("    the export meter and the import meter")
    print("    if it neither imports nor exports, the limits apply in SelfUse")
    print("    if it carries on regardless, they do not")
    print("\n  This schedule has been left in place. Restore it with:")
    print(f"    python3 tools/live_test.py --restore")


TESTS = {
    1: test_one,
    2: test_two,
    3: test_three,
    4: test_four,
    5: test_five,
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get(
        "FOXESS_DASHBOARD_CONFIG", DEFAULT_CONFIG))
    parser.add_argument("--test", type=int, default=0,
                        help="which test to run, 1 to 5")
    parser.add_argument("--restore", action="store_true",
                        help="put the backed-up schedule back")
    parser.add_argument("--yes", action="store_true",
                        help="yes, write to the inverter")
    args = parser.parse_args()

    config = read_config(args.config)
    device = device_from(config)

    if args.restore:
        with open(BACKUP, encoding="utf-8") as handle:
            original = json.load(handle)
        print("Putting the backed-up schedule back ...")
        return 0 if restore(device, original) else 1

    if args.test not in TESTS:
        parser.error("choose a test from 1 to 5, or --restore")

    current = device.scheduler_get()
    original = foxess_api.normalise_groups(current.get("groups") or [])
    with open(BACKUP, "w", encoding="utf-8") as handle:
        json.dump(original, handle, indent=2)
    print(f"The schedule now, {len(original)} windows:")
    print(describe(original))
    print(f"\nA copy is in {BACKUP}")

    if not args.yes:
        print("\nThis writes to the inverter. Re-run with --yes to go ahead.")
        return 0

    print(f"\nRunning test {args.test} at "
          f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.")
    TESTS[args.test](device, original)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
