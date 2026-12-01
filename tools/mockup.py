#!/usr/bin/env python3
"""Draw what the Lovelace card will look like inside Home Assistant.

The picture is not drawn by hand.  The integration's own coordinator is run
against the live inverter and the live Octopus account, in dry-run mode, so
the plan, the prices and the forecast are the real ones; the coordinator's
data is then put through the integration's own sensors, exactly as Home
Assistant does it, to make the entity states the card reads; and the card's
own JavaScript is loaded into a page that looks like Home Assistant and
drawn with a headless browser.

Nothing is written to the inverter: dry-run mode works the plan out and
stops there.  The only calls made are reads.

    python3 tools/mockup.py --out docs/mockups
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
HERE = pathlib.Path(__file__).resolve().parent

#: The stub of Home Assistant stands in for the real thing, so the integration
#: can be loaded without it installed.
sys.path.insert(0, str(ROOT / "tests" / "ha_stub"))
sys.path.insert(0, str(ROOT))

from custom_components.foxess_agile import sensor as sensor_module  # noqa: E402
from custom_components.foxess_agile.const import MODE_DRY_RUN  # noqa: E402
from custom_components.foxess_agile.coordinator import (  # noqa: E402
    FoxESSAgileCoordinator,
)

#: The card's own JavaScript, which is what the picture is drawn with.
CARD = ROOT / "lovelace" / "foxess-agile-card.js"

#: Where the credentials are kept.  They are read, never written, and never
#: printed.
DEFAULT_CONFIG = pathlib.Path.home() / "GitHub" / "foxess" / \
    "foxess-dashboard" / "config.json"

#: The settings the house runs with.
HOUSE_SETTINGS = {
    "reserve_soc": 30,
    "max_soc": 95,
    "inverter_kw": 5.0,
    "degradation_p": 1.0,
    "array_kwp": 5.53,
    "tilt": 35,
    "azimuth": 45,
    "latitude": 50.799,
    "longitude": -1.0913,
    "region": "H",
    "timezone": "Europe/London",
}


class FakeConfigEntries:
    """The part of Home Assistant's config entry manager the coordinator uses."""

    def __init__(self) -> None:
        self.updates: list[dict] = []

    def async_update_entry(self, entry, *, data=None, **kwargs):
        """Take note of a change to the config entry, but make none."""
        self.updates.append(dict(data or {}))
        return True


class FakeHass:
    """Just enough of Home Assistant for the coordinator to run.

    The coordinator asks Home Assistant for two things: a thread to run the
    blocking calls in, and a way to write the config entry back.  The second
    one is a no-op here, because the mockup is not allowed to change anything.
    """

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.config_entries = FakeConfigEntries()

    async def async_add_executor_job(self, func, *args):
        """Run a blocking call off the event loop."""
        return await asyncio.get_running_loop().run_in_executor(
            None, lambda: func(*args))


class FakeEntry:
    """The config entry, without Home Assistant's machinery around it."""

    def __init__(self, data: dict) -> None:
        self.entry_id = "mockup"
        self.title = "FoxESS Agile"
        self.data = dict(data)
        self.options: dict = {}


class TariffOverride:
    """The Octopus client, with the tariffs swapped for another set.

    The house is on Flux, which is banded: three or four prices a day.  Agile
    is half-hourly, and the card draws that differently, so the mockup has to
    show both.  The prices are the real ones - they are read from Octopus
    exactly as they would be if the account were on that tariff.
    """

    def __init__(self, client, codes: dict) -> None:
        self._client = client
        self._codes = dict(codes)

    def __getattr__(self, name):
        """Everything else is the real client."""
        return getattr(self._client, name)

    def tariff_codes(self) -> dict:
        """The tariffs to use instead of the account's own."""
        return dict(self._codes)

    def active_rates(self, start, end) -> dict:
        """The rates on the tariffs to use instead."""
        out: dict[str, list] = {}
        for kind in ("import", "export"):
            out[kind] = self._client.rate_series(
                self._codes[f"{kind}_product"], self._codes[kind], start, end)
        return out


#: The tariffs the mockup can be drawn against.  The first is the one the
#: account is on; the second is the half-hourly one, for comparison.
TARIFFS = {
    "flux": {
        "import": "E-1R-FLUX-IMPORT-23-02-14-H",
        "export": "E-1R-FLUX-EXPORT-23-02-14-H",
        "import_product": "FLUX-IMPORT-23-02-14",
        "export_product": "FLUX-EXPORT-23-02-14",
        "region": "H",
    },
    "agile": {
        "import": "E-1R-AGILE-24-10-01-H",
        "export": "E-1R-AGILE-OUTGOING-19-05-13-H",
        "import_product": "AGILE-24-10-01",
        "export_product": "AGILE-OUTGOING-19-05-13",
        "region": "H",
    },
}


def read_config(path: pathlib.Path) -> dict:
    """The keys the integration needs, from the dashboard's own config.

    The dashboard's settings file is read by the other tools as well, so the
    same reader is used here: one place that knows where the credentials
    live, and one place that never prints them.
    """
    spec = importlib.util.spec_from_file_location(
        "backtest_run_tool", str(HERE / "backtest_run.py"))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    credentials = tool.read_config(str(path))
    missing = [name for name, value in credentials.items() if not value]
    if missing:
        raise SystemExit("The config at " + str(path) + " is missing: "
                         + ", ".join(sorted(missing)) + ".")
    return {
        "foxess_api_key": credentials["foxess_api_key"],
        "device_sn": credentials["foxess_sn"],
        "octopus_api_key": credentials["octopus_api_key"],
        "account_number": credentials["octopus_account"],
    }


class MemoryStore:
    """A store that keeps the model in memory.

    Home Assistant's own store writes the model to disk and reads it back at
    the start of every cycle.  The stub of Home Assistant that the mockup
    runs against does not, so the model would be forgotten between cycles
    and the saving's history would start again every time.
    """

    def __init__(self) -> None:
        self.data: Any = None

    async def async_load(self) -> Any:
        """The model, as it was last saved."""
        return self.data

    async def async_save(self, data: Any) -> None:
        """Keep the model."""
        self.data = json.loads(json.dumps(data, default=str))


async def run_coordinator(entry_data: dict, tariffs: dict | None = None,
                          cycles: int = 1) -> dict:
    """Run a real cycle of the coordinator, and return its data.

    The cycle is run twice: the second one is the one that used to fail,
    because a name the coordinator needed was only reached on the second
    pass.  If that name is ever missing again, the mockup says so.

    More than one cycle settles more of the saving's history: the first
    cycle settles a few days, and the next ones settle the rest, which is
    what an installation does over its first hour.
    """
    hass = FakeHass()
    entry = FakeEntry(entry_data)
    coordinator = FoxESSAgileCoordinator(hass, entry)
    coordinator.learning_store = MemoryStore()
    if tariffs:
        coordinator.octopus = TariffOverride(coordinator.octopus, tariffs)
    data = await coordinator._async_update_data()
    for _ in range(max(0, cycles - 1)):
        data = await coordinator._async_update_data()
        if data.get("state") == "error":
            raise SystemExit("A cycle failed: " + str(data.get("last_error")))
    return data


def meter_details(credentials: dict) -> dict:
    """The meter points on the account, for the day's readings."""
    spec = importlib.util.spec_from_file_location(
        "octopus_api_module", str(ROOT / "custom_components" / "foxess_agile"
                                  / "octopus_api.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    client = module.Octopus(api_key=credentials["octopus_api_key"],
                             account_number=credentials["account_number"],
                             region="H")
    points = client.meter_points()
    return {
        "mpan": points.get("mpan", ""),
        "meter_serial": points.get("meter_serial", ""),
        "export_mpan": points.get("export_mpan", ""),
        "export_meter_serial": points.get("export_meter_serial", ""),
    }


def build_states(data: dict) -> dict:
    """The entity states Home Assistant would hold, from the coordinator.

    This is the integration's own sensors doing the work: each sensor says
    what its state is and what its attributes are, and the card reads those.
    """
    states: dict[str, Any] = {}
    for description in sensor_module.SENSORS:
        entity_id = f"sensor.foxess_agile_{description.key}"
        value = description.value_fn(data)
        attributes = description.attributes_fn(data) if description.attributes_fn \
            else {}
        states[entity_id] = {
            "entity_id": entity_id,
            "state": "unknown" if value is None else str(value),
            "attributes": json.loads(json.dumps(attributes, default=str)),
        }
    return states


# -- the page ---------------------------------------------------------------

#: Home Assistant's own look, in its dark and light themes.  These are the
#: variables the card reads.
THEMES = {
    "dark": {
        "page": "#111111",
        "card_background": "#1c1c1c",
        "text": "#e1e1e1",
        "muted": "#9b9b9b",
        "divider": "#3a3a3a",
        "primary": "#03a9f4",
        "bar": "#1c1c1c",
    },
    "light": {
        "page": "#fafafa",
        "card_background": "#ffffff",
        "text": "#212121",
        "muted": "#727272",
        "divider": "#e0e0e0",
        "primary": "#03a9f4",
        "bar": "#ffffff",
    },
}

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  :root {{
    --primary-text-color: {text};
    --secondary-text-color: {muted};
    --divider-color: {divider};
    --card-background-color: {card_background};
    --primary-color: {primary};
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: {page};
    font-family: Roboto, "Helvetica Neue", Arial, sans-serif;
    color: var(--primary-text-color);
    -webkit-font-smoothing: antialiased;
  }}
  /* Home Assistant's top bar. */
  .ha-top-bar {{
    height: 56px;
    display: flex;
    align-items: center;
    gap: 16px;
    padding: 0 16px;
    background: {bar};
    border-bottom: 1px solid {divider};
  }}
  .ha-menu {{
    width: 24px; height: 24px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .ha-menu i {{ display: block; height: 2px; background: var(--primary-text-color); border-radius: 1px; }}
  .ha-top-title {{ font-size: 1.25rem; font-weight: 400; }}
  .ha-search {{
    margin-left: auto;
    width: 220px; height: 36px;
    border-radius: 18px;
    background: {page};
    border: 1px solid {divider};
    display: flex; align-items: center; padding: 0 14px;
    color: var(--secondary-text-color); font-size: 0.85rem;
  }}
  /* The dashboard. */
  .ha-view {{
    max-width: 560px;
    margin: 0 auto;
    padding: 20px 16px 40px;
  }}
  .ha-view-title {{ font-size: 1.5rem; font-weight: 400; margin: 4px 0 16px; }}
  /* Home Assistant's card. */
  ha-card {{
    display: block;
    background: var(--card-background-color);
    border-radius: 12px;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.15);
    overflow: hidden;
  }}
  .ha-caption {{
    margin-top: 14px;
    font-size: 0.75rem;
    color: var(--secondary-text-color);
    line-height: 1.5;
  }}
</style>
</head>
<body>
  <div class="ha-top-bar">
    <div class="ha-menu"><i></i><i></i><i></i></div>
    <div class="ha-top-title">Home</div>
    <div class="ha-search">Search</div>
  </div>
  <div class="ha-view">
    <div class="ha-view-title">{title}</div>
    <foxess-agile-card id="card"></foxess-agile-card>
    <div class="ha-caption">{caption}</div>
  </div>
<script>
{card}
</script>
<script>
  const states = {states};
  const card = document.getElementById("card");
  card.setConfig({{ type: "custom:foxess-agile-card", title: {card_title} }});
  card.hass = {{
    states: states,
    themes: {{ darkMode: {dark} }},
    config: {{ time_zone: "Europe/London" }},
    locale: {{ language: "en" }},
    callService: (domain, name, data, target) => {{
      console.log("service called", domain, name, JSON.stringify(data));
      return Promise.resolve();
    }},
    connection: {{ subscribeEvents: () => () => {{}} }},
  }};
</script>
</body>
</html>
"""


def write_page(path: pathlib.Path, states: dict, theme: str, title: str,
               caption: str, card_title: str) -> None:
    """Write the page the browser will draw."""
    colours = THEMES[theme]
    page = PAGE.format(
        card=CARD.read_text(encoding="utf-8"),
        states=json.dumps(states, indent=2),
        dark="true" if theme == "dark" else "false",
        title=title,
        caption=caption,
        card_title=json.dumps(card_title),
        **colours,
    )
    path.write_text(page, encoding="utf-8")


def screenshot(page: pathlib.Path, out: pathlib.Path, width: int,
               height: int) -> bool:
    """Draw the page with a headless browser."""
    chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not os.path.exists(chrome):
        print("Chrome is not at " + chrome + " - no picture was taken.")
        return False
    command = [
        chrome,
        "--headless",
        "--disable-gpu",
        "--hide-scrollbars",
        "--force-device-scale-factor=2",
        f"--screenshot={out}",
        f"--window-size={width},{height}",
        f"file://{page}",
    ]
    import subprocess
    result = subprocess.run(command, capture_output=True, text=True,
                            timeout=120)
    if not out.exists():
        print(result.stderr[-2000:])
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(DEFAULT_CONFIG),
                        help="where the credentials are")
    parser.add_argument("--out", default=str(ROOT / "docs" / "mockups"),
                        help="where the pictures are put")
    parser.add_argument("--states", default="",
                        help="use states from this file instead of going live")
    args = parser.parse_args()

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    states_by_tariff: dict[str, dict] = {}
    if args.states:
        given = pathlib.Path(args.states)
        files = (sorted(given.glob("states-*.json")) if given.is_dir()
                 else [given])
        for path in files:
            name = path.stem.replace("states-", "")
            states_by_tariff[name] = json.loads(
                path.read_text(encoding="utf-8"))
            print("Using the states in " + str(path) + ".")
        if not states_by_tariff:
            raise SystemExit("No states were found in " + str(given) + ".")
    else:
        credentials = read_config(pathlib.Path(args.config))
        entry_data = {**credentials, **meter_details(credentials),
                      **HOUSE_SETTINGS, "mode": MODE_DRY_RUN}
        for name, tariffs in TARIFFS.items():
            print(f"Running the coordinator against the live inverter and "
                  f"account, on the {name} prices (dry run: nothing is "
                  f"written) ...")
            data = asyncio.run(run_coordinator(entry_data, tariffs, cycles=12))
            print("  the plan has "
                  + str(len((data.get("plan") or {}).get("slots") or []))
                  + " slots; the state is: " + str(data.get("state")))
            print("  the saving has settled for "
                  + str(data.get("saving_days")) + " days, worth "
                  + str(data.get("total_saving_p")) + "p")
            states = build_states(data)
            states_by_tariff[name] = states
            (out / f"states-{name}.json").write_text(
                json.dumps(states, indent=2), encoding="utf-8")

    flux = states_by_tariff.get("flux") or next(iter(states_by_tariff.values()))

    # The card with a plan on it, in both themes.
    write_page(out / "card-dark.html", flux, "dark",
               "FoxESS Agile",
               "The card as Home Assistant draws it, with the plan the "
               "integration has worked out for today and tomorrow.",
               "FoxESS Agile")
    write_page(out / "card-light.html", flux, "light",
               "FoxESS Agile",
               "The same card in Home Assistant's light theme.",
               "FoxESS Agile")

    # The card before the first plan has been made.
    empty = dict(flux)
    plan = empty.get("sensor.foxess_agile_plan_state")
    if plan:
        plan = dict(plan)
        plan["attributes"] = dict(plan.get("attributes") or {})
        plan["attributes"]["slots"] = []
        empty["sensor.foxess_agile_plan_state"] = plan
    write_page(out / "card-empty.html", empty, "dark",
               "FoxESS Agile",
               "The card on a fresh install: the plan is worked out on the "
               "first poll, and until then the card says so.",
               "FoxESS Agile")

    # The same card on half-hourly prices, which it draws differently.
    pages = ["card-dark", "card-light", "card-empty"]
    agile = states_by_tariff.get("agile")
    if agile:
        write_page(out / "card-agile.html", agile, "dark",
                   "FoxESS Agile",
                   "The same card on a half-hourly tariff: every half hour "
                   "has its own price, so the day is drawn a half hour at a "
                   "time instead of in a few bands.",
                   "FoxESS Agile")
        pages.append("card-agile")

    for name in pages:
        page = out / f"{name}.html"
        picture = out / f"{name}.png"
        if screenshot(page, picture, 560, 1100):
            print("Wrote " + str(picture.relative_to(ROOT)) + ".")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
