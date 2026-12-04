"""The coordinator: poll, plan, and - when it is allowed to - write.

This is where the pieces meet. The coordinator polls the inverter, the tariff
and the sky; hands the prices, the forecast and the battery to the planner;
puts the planner's plan through the gate; and, if the mode allows it, writes
the result to the inverter and checks that it took.

It is also where the learning model is kept and updated, because the settled
readings arrive days after the half hour they describe.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import learning
from . import savings
from .const import (
    DEFAULT_ARRAY_KWP,
    DEFAULT_AZIMUTH,
    DEFAULT_DEGRADATION_P,
    DEFAULT_DRY_RUN_DAYS,
    DEFAULT_GROUP_BUDGET,
    DEFAULT_HISTORY_CONSUMPTION_COLUMN,
    DEFAULT_HISTORY_PRODUCTION_COLUMN,
    DEFAULT_HISTORY_TIME_COLUMN,
    HISTORY_DAYS,
    HISTORY_REFRESH_DAYS,
    DEFAULT_INVERTER_KW,
    DEFAULT_MAX_SOC,
    DEFAULT_PERFORMANCE_RATIO,
    DEFAULT_RESERVE_SOC,
    DEFAULT_TILT,
    DOMAIN,
    MODE_AUTO,
    MODE_DRY_RUN,
    MODE_SUGGEST,
    POLL_FOXESS,
    PV_REPORT_INTERVAL,
    STORAGE_KEY,
)
from .foxess_api import (
    FoxESS,
    FoxESSError,
    GRID_VARIABLE,
    LOADS_VARIABLE,
    PV_TOTAL_VARIABLE,
)
from .history import History, HistoryError, factor_for_month, monthly_factors
from .octopus_api import Octopus, OctopusError, band_rate
from .planner import apply_gate, evaluate_dump, next_action, plan
from .solar import Solar, SolarError
from .tariffs import build_slots, peak_band, priced, summarise
from .writer import WriteError, groups_from_plan, write

_LOGGER = logging.getLogger(__name__)

#: How many half hours ahead the plan reaches.
PLAN_HORIZON = 48

#: Where the learned model and the schedule backup are kept.
LEARNING_STORE = f"{DOMAIN}.{STORAGE_KEY}"
BACKUP_STORE = f"{DOMAIN}.backup"

#: How much a plan has to change before it is worth another write.
WRITE_INTERVAL = timedelta(minutes=10)

#: Where the shape of a day comes from.  The profile used to be learned
#: from the meter's import readings, which measure the grid rather than the
#: house, so a model from before that has to learn its shape again.
PROFILE_SOURCE = "inverter"

#: How many days of the inverter's hourly detail to fold in when the shape
#: is learned afresh.  The device keeps about five weeks; a fortnight is
#: enough for the shape to have settled, and the rest is learned day by
#: day after that.
PROFILE_BACKFILL_DAYS = 14


#: How many days of the inverter's hourly record are settled on the first
#: run, so the running totals start with a history rather than with nothing.
SAVINGS_BACKFILL_DAYS = 28

#: How far the meter's readings and the inverter's own register may differ
#: before the day is left alone.  They are two measurements of the same
#: thing, so they should be close.
SAVINGS_AGREEMENT = 0.25

#: How many hours of a day have to be measurable before the day can be
#: settled.  A day with a reading missing from every hour is a day whose
#: readings have not arrived.
SAVINGS_MINIMUM_HOURS = 20

#: How many days are settled in one cycle.  A cycle has to be quick - the
#: poll runs every five minutes and Home Assistant does not wait for ever -
#: so the history is settled a few days at a time.
SAVINGS_PER_CYCLE = 3


class FoxESSAgileCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls, plans, and writes when it is allowed to."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN,
                         update_interval=timedelta(seconds=POLL_FOXESS))
        self.entry = entry
        self.data = dict(entry.data)
        self.foxess = FoxESS(
            api_key=entry.data.get("foxess_api_key", ""),
            device_sn=entry.data.get("device_sn", ""),
            domain=entry.data.get("foxess_domain")
            or "https://www.foxesscloud.com",
        )
        self.octopus = Octopus(
            api_key=entry.data.get("octopus_api_key", ""),
            account_number=entry.data.get("account_number", ""),
            region=entry.data.get("region", "H"),
            timezone_name=entry.data.get("timezone", "Europe/London"),
        )
        self.solar = Solar(
            latitude=float(entry.data.get("latitude") or 50.799),
            longitude=float(entry.data.get("longitude") or -1.0913),
            tilt=int(entry.data.get("tilt", DEFAULT_TILT)),
            azimuth=int(entry.data.get("azimuth", DEFAULT_AZIMUTH)),
            array_kwp=float(entry.data.get("array_kwp", DEFAULT_ARRAY_KWP)),
            performance_ratio=float(entry.data.get("performance_ratio",
                                                   DEFAULT_PERFORMANCE_RATIO)),
            timezone_name=entry.data.get("timezone", "Europe/London"),
        )
        self.history = History(
            url=entry.data.get("history_url", ""),
            key=entry.data.get("history_key", ""),
            table=entry.data.get("history_table", ""),
            time_column=entry.data.get("history_time_column",
                                       DEFAULT_HISTORY_TIME_COLUMN),
            production_column=entry.data.get("history_production_column",
                                             DEFAULT_HISTORY_PRODUCTION_COLUMN),
            consumption_column=entry.data.get("history_consumption_column",
                                              DEFAULT_HISTORY_CONSUMPTION_COLUMN),
            timezone_name=entry.data.get("timezone", "Europe/London"),
        )
        self.learning_store = Store(hass, 1, LEARNING_STORE)
        self.backup_store = Store(hass, 1, BACKUP_STORE)
        self.model: dict[str, Any] = learning.new_state()
        self.backup: list[dict] = []
        self._last_write: datetime | None = None
        self._last_groups: list[dict] = []
        self._pv_report_at: datetime | None = None
        self._history_factor_at: date | None = None
        self._history_factor: float | None = None
        self._history_factors: dict[str, float] = {}
        self._history_seeded_at: datetime | None = None
        self._scheduler: dict[str, Any] = {}
        self._registers_month: str = ""
        self._registers: dict[str, Any] = {}

    # -- helpers ------------------------------------------------------------

    @property
    def mode(self) -> str:
        """The mode the integration is in."""
        return self.data.get("mode", MODE_DRY_RUN)

    @property
    def tz(self) -> Any:
        return self.octopus.tz

    @property
    def capacity(self) -> float:
        """The usable capacity of the battery, in kWh."""
        return float(self.data.get("battery_capacity") or 11.52)

    def _settings(self) -> dict[str, Any]:
        return {
            "reserve_soc": int(self.data.get("reserve_soc", DEFAULT_RESERVE_SOC)),
            "max_soc": int(self.data.get("max_soc", DEFAULT_MAX_SOC)),
            "inverter_kw": float(self.data.get("inverter_kw", DEFAULT_INVERTER_KW)),
            "degradation_p": float(self.data.get("degradation_p",
                                                DEFAULT_DEGRADATION_P)),
            "array_kwp": float(self.data.get("array_kwp", DEFAULT_ARRAY_KWP)),
            "group_budget": int(self.data.get("group_budget",
                                               DEFAULT_GROUP_BUDGET)),
            "properties": self.data.get("properties") or {},
        }

    # -- the poll -------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        """One cycle: read everything, plan, and write if allowed."""
        data = dict(self.data)
        data.setdefault("state", "ok")
        data.setdefault("last_error", "")
        data.setdefault("plan", None)
        data.setdefault("dump", None)
        data.setdefault("peak", {})
        data.setdefault("groups", [])
        data.setdefault("mode", self.entry.data.get("mode", MODE_DRY_RUN))
        data.setdefault("dry_run_started", None)
        data.setdefault("dry_run_days", DEFAULT_DRY_RUN_DAYS)
        data.setdefault("confidence", learning.confidence(self.model))

        try:
            await self._async_load_model()
            await self._async_seed_from_history()
            await self._async_poll_inverter(data)
            await self._async_poll_tariff(data)
            await self._async_poll_sky(data)
            await self._async_record_forecast()
            await self._async_learn_from_readings()
            await self._async_judge_the_dump(
                (datetime.now(self.tz).date() - timedelta(days=1)).isoformat())
            await self._async_settle_savings(data)
            await self._async_read_device(data)
            await self._async_make_plan(data)
            await self._async_maybe_write(data)
        except Exception as exc:  # noqa: BLE001 - a poll must not crash the app
            _LOGGER.warning("the FoxESS Agile cycle failed: %s", exc)
            data["state"] = "error"
            data["last_error"] = str(exc)

        self.data = data
        return data

    async def _async_load_model(self) -> None:
        """Read the learned model back from storage."""
        stored = await self.learning_store.async_load()
        self.model = learning.load_state(stored)

    async def _async_save_model(self) -> None:
        """Keep the learned model."""
        await self.learning_store.async_save(self.model)

    async def _async_seed_from_history(self) -> None:
        """Seed the learned model from the house's own history.

        Two years of the house's own consumption is what makes the load
        profile *seasonal*: without it the model only knows the house as it
        was this month.  The history is read at the start, and every so
        often after that, so the pattern does not go stale - a month at a
        time is enough, because the pattern is a season and not a day.

        A history that cannot be read is not a reason to stop: the model
        learns the house's level from the inverter's own register instead,
        which is the same measurement.
        """
        if not self.history.configured:
            return
        now = datetime.now(self.tz)
        if self._history_seeded_at and \
                now - self._history_seeded_at < timedelta(
                    days=HISTORY_REFRESH_DAYS):
            return
        today = now.date()
        try:
            rows = await self.hass.async_add_executor_job(
                self.history.fetch_all, today - timedelta(days=HISTORY_DAYS),
                today)
        except HistoryError as exc:
            _LOGGER.warning("the house's history could not be read: %s", exc)
            return
        if not rows:
            _LOGGER.info("the house's history had no rows to seed the model with")
            return
        try:
            self.model = await self.hass.async_add_executor_job(
                self.history.seed, self.model, rows, self.tz)
        except (HistoryError, ValueError) as exc:
            _LOGGER.warning("the house's history could not be folded in: %s", exc)
            return
        self._history_seeded_at = now
        await self._async_save_model()
        _LOGGER.info("the learned model was seeded from %s days of history",
                     self.model.get("days"))

    async def _async_history_factor(self, poa: dict[str, float]) -> float | None:
        """The array's collection factor for this month, from the history.

        One factor across the year is a compromise across a seasonal swing
        of about eight to one - a December factor is not a June factor.  The
        history has the array's own production for two years, so the factor
        can be fitted for each month in turn.
        """
        if not self.history.configured or not poa:
            return None
        today = datetime.now(self.tz).date()
        # The factor is fitted once a day, not once a poll: it changes with
        # the month, not with the minute, and the history is two years of it.
        if self._history_factor_at and \
                self._history_factor_at >= today:
            return self._history_factor
        self._history_factor_at = today
        try:
            rows = await self.hass.async_add_executor_job(
                self.history.fetch, today - timedelta(days=HISTORY_DAYS),
                today)
        except HistoryError:
            return self._history_factor
        if not rows:
            return self._history_factor
        production = await self.hass.async_add_executor_job(
            self.history.daily, rows, self.history.production_column, self.tz)
        factors = await self.hass.async_add_executor_job(
            monthly_factors, production, poa)
        if not factors:
            return self._history_factor
        self._history_factors = factors
        self._history_factor = await self.hass.async_add_executor_job(
            factor_for_month, factors, today)
        return self._history_factor

    async def _async_poll_inverter(self, data: dict[str, Any]) -> None:
        """The inverter's own numbers."""
        values = await self.hass.async_add_executor_job(
            self.foxess.real_time,
            ["SoC", "pvPower", "loadsPower", "feedinPower",
             "gridConsumptionPower", "batChargePower", "batDischargePower"],
        )
        readings = values.get("values") or {}
        data["soc"] = float(readings.get("SoC") or 0.0)
        data["battery_kwh"] = round(self.capacity * data["soc"] / 100.0, 2)
        data["pv_power"] = float(readings.get("pvPower") or 0.0)
        data["load_power"] = float(readings.get("loadsPower") or 0.0)
        data["feedin_power"] = float(readings.get("feedinPower") or 0.0)
        data["grid_power"] = float(readings.get("gridConsumptionPower") or 0.0)
        data["charge_power"] = float(readings.get("batChargePower") or 0.0)
        data["discharge_power"] = float(readings.get("batDischargePower") or 0.0)
        data["inverter_time"] = values.get("time")

    async def _async_poll_tariff(self, data: dict[str, Any]) -> None:
        """The prices, and which tariffs they belong to."""
        now = datetime.now(self.tz)
        codes = await self.hass.async_add_executor_job(self.octopus.tariff_codes)
        data["tariffs"] = codes
        window = now - timedelta(hours=6)
        series = await self.hass.async_add_executor_job(
            self.octopus.active_rates, window, now + timedelta(days=2))
        data["rates"] = {
            "import": summarise(series.get("import") or []),
            "export": summarise(series.get("export") or []),
        }
        self._series = series

    async def _async_poll_sky(self, data: dict[str, Any]) -> None:
        """The forecast, and what has been learned about it.

        The forecast is calibrated against what the array actually made: the
        ratio of the two is the measurement that turns a guess about the
        array's size into a number.  The production report is per month and
        barely changes, so it is not fetched on every cycle.
        """
        now = datetime.now(self.tz)
        if self._pv_report_at is None or \
                now - self._pv_report_at > timedelta(seconds=PV_REPORT_INTERVAL):
            self._pv_report_at = now
            try:
                pv_daily = await self.hass.async_add_executor_job(
                    self.foxess.pv_history, 2, now.date())
                if pv_daily:
                    calibration = await self.hass.async_add_executor_job(
                        self.solar.calibrate, pv_daily)
                    data["pv_calibration"] = {
                        "factor": calibration.get("factor"),
                        "kwp": calibration.get("kwp"),
                        "days": calibration.get("days"),
                        "note": calibration.get("note", ""),
                    }
            except (FoxESSError, SolarError) as exc:
                _LOGGER.debug("the solar calibration could not be fitted: %s", exc)

        forecast = await self.hass.async_add_executor_job(self.solar.forecast)
        # The month's own factor, fitted against the house's own record of
        # what the array made.  It overrides the single fitted factor for
        # this call, because a December factor is not a June factor.
        factor = await self._async_history_factor(
            forecast.get("poa_kwh_m2") or {})
        scaled = await self.hass.async_add_executor_job(
            self.solar.scale_forecast, forecast, factor)
        data["pv_today_kwh"] = round(self._pv_for(scaled, 0), 2)
        data["pv_tomorrow_kwh"] = round(self._pv_for(scaled, 1), 2)
        data["pv_note"] = scaled.get("note", "")
        data["pv_calibrated"] = scaled.get("calibrated", False)
        data["pv_factor_source"] = ("the house's history" if factor
                                     else "the inverter's own register")
        self._forecast = scaled

    def _pv_for(self, forecast: dict[str, Any], days_ahead: int) -> float:
        """The forecast sunlight for the day *days_ahead* days from today."""
        half = forecast.get("half_hourly_kwh") or {}
        today = datetime.now(self.tz).date()
        try:
            target = (today + timedelta(days=days_ahead)).isoformat()
        except (OverflowError, ValueError):
            return 0.0
        return sum(half.get(target) or [])

    # -- the plan -------------------------------------------------------------

    async def _async_make_plan(self, data: dict[str, Any]) -> None:
        """Work out the plan and put it through the gate."""
        series = getattr(self, "_series", {}) or {}
        now = datetime.now(self.tz)
        slots = build_slots(series.get("import") or [], series.get("export") or [],
                             now, PLAN_HORIZON, self.tz)
        priced_slots = priced(slots)
        if not priced_slots:
            # Either the prices have not been published yet, or the tariff
            # the account is on does not publish them. Either way there is
            # nothing to plan, and saying "ok" would hide it.
            data["plan"] = None
            data["state"] = "no prices"
            data["last_error"] = (
                "no prices are published for this tariff, so there is "
                "nothing to plan")
            return

        load = learning.load_forecast(self.model, priced_slots, self.tz)
        raw_pv = self._pv_series(priced_slots)
        pv = learning.pv_forecast(self.model, raw_pv, priced_slots, self.tz)

        soc_kwh = float(data.get("battery_kwh") or 0.0)

        # The most expensive period of the day.  The band is found from the
        # prices rather than written down, so it follows the tariff: on Flux
        # it is 16:00 to 19:00 at 37.20p, and on a half-hourly tariff it is
        # the three hours around the dearest half hour.  The plan is not
        # allowed to take anything from the grid in those half hours, and
        # will buy ahead of them instead.
        band = peak_band(priced_slots)
        result = await self.hass.async_add_executor_job(
            plan, priced_slots, load, pv, soc_kwh, self.capacity,
            self._settings(), set(band))

        # The surplus is the surplus at the hours the plan wants to dump, not
        # over the whole day. A sunny morning does not make a cloudy export
        # window safe, and a day with no export window at all has no surplus
        # to speak of.
        dump_slots = [index for index, slot in enumerate(result.get("slots") or [])
                      if slot.get("to_grid_kwh", 0.0) > 0.01]
        surplus = sum(max(0.0, pv[index] - load[index])
                      for index in dump_slots
                      if index < len(pv) and index < len(load))
        trust = learning.slot_trust(self.model, dump_slots, priced_slots,
                                    raw_pv, self.tz)
        confidence = learning.confidence(self.model)
        dump = evaluate_dump(result, confidence, surplus, trust)
        # How the forecast has been doing at those hours, for the card.
        dump["slot_trust"] = round(float(trust.get("ratio", 0.0)), 3)

        # A veto falls back to the plan that would have been made if the
        # forecast had promised no sun: it sells what does not rest on the
        # weather and keeps the rest.  It is only worked out when the gate
        # actually fires, which on a dark day is every cycle and on a bright
        # one almost never.
        fallback = None
        if dump.get("veto"):
            fallback = await self.hass.async_add_executor_job(
                plan, priced_slots, load, [0.0] * len(priced_slots),
                soc_kwh, self.capacity, self._settings(), set(band))
        result = apply_gate(result, dump, self._settings()["inverter_kw"],
                            fallback)

        # What actually goes to the grid now, and why - the card reads both.
        if dump.get("veto"):
            exported = sum(slot.get("to_grid_kwh", 0.0)
                           for slot in result.get("slots") or [])
            dump["dump_kwh"] = round(exported, 2)
            if result.get("gate_fallback"):
                dump["reason"] = (
                    f"{dump['reason']}; the plan was made without the sun, "
                    f"and {exported:.1f} kWh still goes to the grid")
            else:
                dump["reason"] = f"{dump['reason']}; the dump was held"

        # What the plan is worth against doing nothing.  The baseline is the
        # same house without a battery, measured with the forecast, so the
        # number moves with the plan instead of standing still.  It is worked
        # out after the gate, so it describes the plan that will be written
        # rather than the one the gate has just replaced.
        data["estimated_saving_p"] = round(savings.projected_saving(
            [float(slot.get("import_p") or 0.0) for slot in priced_slots],
            [float(slot.get("export_p") or 0.0) for slot in priced_slots],
            load, pv, float(result.get("cost_p") or 0.0)), 1)

        data["plan"] = result
        data["dump"] = dump
        data["confidence"] = confidence
        data["peak"] = describe_peak(priced_slots, result, band)

        self._remember_dump(result, dump)

        upcoming = next_action(result.get("slots") or [], now)
        data["next_action"] = describe_slot(upcoming) if upcoming else ""
        data["next_action_at"] = (upcoming.get("start").isoformat()
                                  if upcoming and upcoming.get("start") else "")
        current = [slot for slot in result.get("slots") or []
                   if slot.get("start") and slot["start"] <= now < slot.get("end", now)]
        data["import_price"] = (current[0].get("import_p") if current else None)
        data["export_price"] = (current[0].get("export_p") if current else None)

        groups = groups_from_plan(result.get("slots") or [], self._settings(),
                                  self._group_budget(data))
        data["groups"] = groups

    def _group_budget(self, data: dict[str, Any]) -> int:
        """How many schedule windows the plan may use.

        The inverter says how many it will take, and that is the number to
        use: a budget set lower than the device's own limit folds windows
        away that the inverter had room for, and every folded window is money
        left on the table.  The configured budget is only a fallback for the
        case where the device has not been asked yet.
        """
        limit = int(data.get("max_group_count") or 0)
        if limit > 0:
            return limit
        return int(self._settings().get("group_budget", 0))

    def _pv_series(self, slots: list[dict]) -> list[float]:
        """The forecast sunlight for each slot, in order.

        The forecast gives each day as a list of half hours starting at local
        midnight, so a slot is matched to the forecast by how far into the
        day it is - **not** by its position in the plan.  The plan starts at
        the half hour that is running now, so its positions are shifted by
        however many half hours have gone since midnight: a plan made at two
        in the afternoon would be given the forecast for two in the morning,
        and the planner would think the sun had already set.

        The count is in real time rather than on the clock, so a day the
        clocks go forward on - with 46 half hours - and a day they go back
        on - with 50 - are both right.
        """
        half = (getattr(self, "_forecast", {}) or {}).get("half_hourly_kwh") or {}
        out: list[float] = []
        for slot in slots:
            start = slot.get("start")
            if not start:
                out.append(0.0)
                continue
            local = start.astimezone(self.tz)
            day = local.date()
            day_list = half.get(day.isoformat()) or []
            if not day_list:
                out.append(0.0)
                continue
            midnight = datetime(day.year, day.month, day.day, tzinfo=self.tz)
            index = int(round(
                (start.astimezone(timezone.utc)
                 - midnight.astimezone(timezone.utc)).total_seconds()
                / (30 * 60)))
            out.append(float(day_list[index])
                       if 0 <= index < len(day_list) else 0.0)
        return out

    # -- writing --------------------------------------------------------------

    async def _async_read_device(self, data: dict[str, Any]) -> None:
        """What the inverter will take, and what is on it now.

        The device says how many schedule windows it will accept - 96 on this
        one - and that is what the plan is allowed to use.  It is read once
        per cycle, before the plan is made, and the write reuses it.
        """
        try:
            current = await self.hass.async_add_executor_job(
                self.foxess.scheduler_get)
        except FoxESSError as exc:
            _LOGGER.debug("the inverter's schedule could not be read: %s", exc)
            return
        self._scheduler = current
        data["properties"] = current.get("properties") or {}
        data["max_group_count"] = int(current.get("maxGroupCount") or 0)

    async def _async_current_schedule(self) -> dict[str, Any]:
        """The schedule on the inverter now, read this cycle if need be."""
        if not self._scheduler:
            self._scheduler = await self.hass.async_add_executor_job(
                self.foxess.scheduler_get)
        return self._scheduler

    async def _async_maybe_write(self, data: dict[str, Any]) -> None:
        """Write the plan, if the mode allows it and it is worth it."""
        groups = data.get("groups") or []
        if not groups:
            return
        mode = data.get("mode", MODE_DRY_RUN)

        if mode == MODE_SUGGEST:
            data["state"] = "suggest"
            return

        current = await self._async_current_schedule()
        data["properties"] = current.get("properties") or {}
        data["max_group_count"] = current.get("maxGroupCount", 0)

        if mode == MODE_DRY_RUN:
            data["state"] = "dry-run"
            data["would_write"] = groups
            self._note_dry_run(data, groups, current)
            await self._async_promote_if_ready(data)
            return

        if mode != MODE_AUTO:
            return

        # The state is set before the checks below, because a cycle that
        # decides not to write is still a cycle in automatic mode: leaving
        # the state alone would make it read "ok" on every other cycle.
        data["state"] = "auto"
        if self._last_write and datetime.now(self.tz) - self._last_write < WRITE_INTERVAL:
            return
        if groups == self._last_groups:
            return

        await self._async_backup(current)
        try:
            report = await self.hass.async_add_executor_job(
                write, self.foxess, groups)
            data["state"] = "auto"
            data["last_write"] = datetime.now(self.tz).isoformat()
            data["last_write_ok"] = True
            self._last_write = datetime.now(self.tz)
            self._last_groups = groups
            _LOGGER.info("wrote %s windows to the inverter", report.get("written"))
        except WriteError as exc:
            data["state"] = "error"
            data["last_write_ok"] = False
            data["last_error"] = str(exc)
            _LOGGER.warning("the schedule was not written: %s", exc)

    def _note_dry_run(self, data: dict[str, Any], groups: list[dict],
                      current: dict[str, Any]) -> None:
        """Say what a dry run would have done.

        The note goes into the data of the cycle that is running, not into
        the data of the last one: the cycle builds a fresh dictionary and
        replaces the old one at the end, so a note written anywhere else is
        thrown away before anybody sees it.
        """
        on_inverter = len(current.get("groups") or [])
        data["would_write"] = groups
        data["dry_run_note"] = (
            f"would write {len(groups)} windows; the inverter has "
            f"{on_inverter} now")

    async def _async_promote_if_ready(self, data: dict[str, Any]) -> None:
        """Move from a dry run to automatic, if the dry run has been clean."""
        days = int(data.get("dry_run_days", DEFAULT_DRY_RUN_DAYS))
        started = data.get("dry_run_started")
        if not started:
            started = datetime.now(self.tz).isoformat()
            data["dry_run_started"] = started
            # The start of the dry run is kept in the config entry, so that
            # it survives a restart of Home Assistant.  A clock that starts
            # again every time the system is rebooted would never reach the
            # seven days.
            self.hass.config_entries.async_update_entry(
                self.entry,
                data={**self.entry.data, "dry_run_started": started})
            return
        try:
            began = datetime.fromisoformat(started)
        except (TypeError, ValueError):
            began = datetime.now(self.tz)
        if datetime.now(self.tz) - began < timedelta(days=days):
            return
        if data.get("last_write_ok") is False:
            return
        confidence = data.get("confidence") or {}
        if confidence.get("samples", 0) < 3:
            return
        data["mode"] = MODE_AUTO
        self.hass.config_entries.async_update_entry(
            self.entry, data={**self.entry.data, "mode": MODE_AUTO})

    async def _async_backup(self, current: dict[str, Any]) -> None:
        """Keep the schedule that is on the inverter, before replacing it."""
        self.backup = current.get("groups") or []
        await self.backup_store.async_save(
            {"groups": self.backup,
             "at": datetime.now(self.tz).isoformat()})

    # -- the actions ----------------------------------------------------------

    async def async_plan_now(self) -> dict[str, Any]:
        """Work out a plan without writing it."""
        await self.async_refresh()
        return self.data.get("plan") or {}

    async def async_apply(self) -> dict[str, Any]:
        """Write the plan that is on screen.

        Only when the integration is allowed to write.  The dry run is a
        promise that nothing is written for seven days, and a button that
        says "Apply" must not break it.
        """
        await self.async_refresh()
        mode = self.data.get("mode", MODE_DRY_RUN)
        if mode != MODE_AUTO:
            raise WriteError(
                "the integration is in a dry run, so nothing is written to "
                "the inverter; turn on automatic mode to write the plan")
        groups = self.data.get("groups") or []
        if not groups:
            raise WriteError("there is no plan to apply")
        await self._async_backup(await self.hass.async_add_executor_job(
            self.foxess.scheduler_get))
        report = await self.hass.async_add_executor_job(write, self.foxess, groups)
        self._last_write = datetime.now(self.tz)
        self._last_groups = groups
        return report

    async def async_restore(self) -> bool:
        """Put the schedule back as it was.

        The schedule being restored is the one the device was already
        running, which may well have overlapping windows - FoxESS's own app
        writes them - so the restore does not refuse them.
        """
        stored = await self.backup_store.async_load()
        groups = (stored or {}).get("groups") or []
        if not groups:
            return False
        await self.hass.async_add_executor_job(
            write, self.foxess, groups, True)
        # What is on the inverter now is not the plan, so the next cycle
        # must write the plan again rather than decide that nothing has
        # changed and leave the restored schedule where it is.
        self._last_groups = []
        self._last_write = None
        return True

    async def async_set_mode(self, mode: str) -> None:
        """Change the mode, and remember it.

        Switching to a dry run starts the week again.  A pause has to hold:
        if the clock kept running, the integration would promote itself back
        to automatic within a minute, and the kill switch would be nothing
        but a pause.
        """
        data = {**self.entry.data, "mode": mode}
        if mode == MODE_DRY_RUN:
            data["dry_run_started"] = datetime.now(self.tz).isoformat()
        self.hass.config_entries.async_update_entry(self.entry, data=data)
        self.data = {**self.data, "mode": mode,
                     "dry_run_started": data.get("dry_run_started")}

    # -- the learning ---------------------------------------------------------

    def _remember_dump(self, result: dict[str, Any],
                       dump: dict[str, Any]) -> None:
        """Remember what the dump was meant to be, to judge it tomorrow.

        The dump score is about whether the dump delivered what it promised.
        The plan says how much was going to go into the grid and at what
        price; tomorrow the meter's export readings say how much actually
        did.
        """
        if dump.get("decision") != "dump":
            return
        slots = []
        planned_kwh = 0.0
        for slot in result.get("slots") or []:
            if slot.get("to_grid_kwh", 0.0) <= 0.01:
                continue
            start = slot.get("start")
            end = slot.get("end")
            if not start or not end:
                continue
            slots.append({
                "start": start.isoformat(),
                "end": end.isoformat(),
                "price": float(slot.get("export_p") or 0.0),
            })
            planned_kwh += float(slot.get("to_grid_kwh", 0.0))
        if not slots or planned_kwh <= 0:
            return
        self.model["dump_pending"] = {
            "day": datetime.now(self.tz).date().isoformat(),
            "kwh": planned_kwh,
            "slots": slots,
        }

    async def _async_daily_registers(self, when: date) -> dict[str, Any]:
        """The inverter's own daily registers for the month ``when`` is in.

        The register is the device's own measurement of what the house used,
        what the sun made and what the battery did.  It is kept for the
        whole of the device's history, so it is the one record that does not
        go stale: the hourly detail is only kept for a few weeks.

        One call a month, because the report covers the whole month at once.
        """
        key = f"{when.year:04d}-{when.month:02d}"
        if key != self._registers_month:
            try:
                report = await self.hass.async_add_executor_job(
                    self.foxess.daily_report, when, [LOADS_VARIABLE])
            except FoxESSError as exc:
                _LOGGER.debug("the inverter's daily register could not be "
                              "read: %s", exc)
                return self._registers
            self._registers = report
            self._registers_month = key
        return self._registers

    async def _async_day_consumption(self, day: date) -> float:
        """What the house used on a day, in kWh, from the inverter's register.

        The daily register is the better total: the hourly report rounds
        each hour to a tenth of a kilowatt hour and adds up to about 1.5
        kilowatt hours a day below it.
        """
        report = await self._async_daily_registers(day)
        values = report.get(LOADS_VARIABLE) or {}
        try:
            return float(values.get(day.day, 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _monthly_level(self, when: date) -> float:
        """The house's typical use for a day of that month, in kWh."""
        try:
            return float((self.model.get("monthly") or {}).get(
                when.strftime("%m"), 0.0))
        except (TypeError, ValueError):
            return 0.0

    async def _async_fill_monthly_level(self, when: date) -> None:
        """Fill in a month the history has not told the model about.

        The inverter's own daily register knows how much the house used on
        each day of this month.  That is the same measurement the history
        holds for two years, so it is used for the months the history does
        not cover - which means the level is known even without a history.
        """
        if when.strftime("%m") in (self.model.get("monthly") or {}):
            return
        report = await self._async_daily_registers(when)
        values = report.get(LOADS_VARIABLE) or {}
        days = [float(value) for day, value in values.items()
                if day <= when.day and value > 0]
        if not days:
            return
        learning.update_monthly(self.model,
                                {when.strftime("%m"): sum(days) / len(days)})

    async def _async_seed_profile(self) -> None:
        """Start the shape of a day again, from the inverter's own register.

        The profile used to be learned from the meter's import readings,
        which measure the grid rather than the house.  A model that learned
        its shape that way is not a model of this house, so it starts again
        - and it starts again *filled in*, because the inverter still keeps
        a month of hourly detail and there is no reason to spend a fortnight
        learning what can be read.

        The days are folded in oldest first, so that the profile ends up
        weighted towards the recent, which is what the online update would
        have produced anyway.
        """
        if self.model.get("profile_source") == PROFILE_SOURCE:
            return
        learning.reset_profile(self.model)
        self.model["profile_source"] = PROFILE_SOURCE
        yesterday = datetime.now(self.tz).date() - timedelta(days=1)
        # The days before yesterday: yesterday itself is learned the usual
        # way, by the loop that runs every day.
        days = [yesterday - timedelta(days=back)
                for back in range(PROFILE_BACKFILL_DAYS, 0, -1)]
        learned = 0
        for day in days:
            try:
                report = await self.hass.async_add_executor_job(
                    self.foxess.hourly_report, day, [LOADS_VARIABLE])
            except FoxESSError as exc:
                _LOGGER.debug("the inverter's hourly report could not be read "
                              "for %s: %s", day, exc)
                break
            loads = report.get(LOADS_VARIABLE) or {}
            if not loads:
                # The datalogger has forgotten this day, and it has
                # forgotten every day before it.
                break
            learning.update_load(self.model, [
                observation
                for hour, value in loads.items()
                for observation in (
                    {"slot": hour * 2, "kwh": float(value) / 2.0},
                    {"slot": hour * 2 + 1, "kwh": float(value) / 2.0},
                )])
            learned += 1
        _LOGGER.info("the shape of the house was learned again from %s days "
                     "of the inverter's own register", learned)

    async def _async_learn_from_readings(self) -> None:
        """Fold yesterday into the learned model.

        The house's own consumption is measured by the inverter, not by the
        meter.  Its hourly register says how much the house used in each
        hour of the day; the meter's import series says what came off the
        grid, and when the battery is charging from the grid that is mostly
        the battery and not the house at all.  The model is taught from the
        inverter's register, and the meter's readings are left out of it.

        Without this the model never learns anything: the confidence score
        would stay at zero and the dump gate would hold every dump back for
        ever.
        """
        now = datetime.now(self.tz)
        yesterday = now.date() - timedelta(days=1)
        key = yesterday.isoformat()
        if self.model.get("learned") == key:
            return

        # A model that learned its shape from the meter's import readings
        # starts again, from the inverter's own register.
        await self._async_seed_profile()

        try:
            report = await self.hass.async_add_executor_job(
                self.foxess.hourly_report, yesterday,
                [LOADS_VARIABLE, PV_TOTAL_VARIABLE])
        except FoxESSError as exc:
            _LOGGER.debug("the inverter's hourly report could not be read: %s",
                          exc)
            return
        loads = report.get(LOADS_VARIABLE) or {}
        actual = report.get(PV_TOTAL_VARIABLE) or {}
        if not loads:
            # The datalogger keeps about a month of hourly detail.  A day it
            # has forgotten cannot be taught, and the model goes without it.
            _LOGGER.debug("the inverter has no hourly detail for %s", key)
            return

        observations = []
        for hour, value in loads.items():
            try:
                half = float(value) / 2.0
            except (TypeError, ValueError):
                continue
            observations.append({"slot": hour * 2, "kwh": half})
            observations.append({"slot": hour * 2 + 1, "kwh": half})
        learning.update_load(self.model, observations)

        # Any month the history has not told the model about, the inverter's
        # own register can.
        await self._async_fill_monthly_level(yesterday)

        # How much the house used that day, against what it should have
        # used: the month's level when the model knows it, and the profile's
        # own total when it does not.
        day_total = await self._async_day_consumption(yesterday)
        if day_total <= 0:
            day_total = sum(observation["kwh"] for observation in observations)
        expected = self._monthly_level(yesterday) or learning.profile_total(
            self.model)
        learning.update_scale(self.model, day_total, expected)

        # What the sun actually did, against what was forecast for it.
        forecast = (self.model.get("pv_forecast") or {}).get(key) or {}
        if forecast and actual:
            # The report gives the sun by the hour; the model wants the half
            # hour, so the hour's energy is shared between its two halves.
            by_slot: dict[int, float] = {}
            for hour, value in actual.items():
                by_slot[hour * 2] = value / 2.0
                by_slot[hour * 2 + 1] = value / 2.0
            learning.update_pv(self.model, forecast, by_slot)

        self.model["learned"] = key
        await self._async_save_model()

    async def _async_judge_the_dump(self, day: str) -> None:
        """Judge the dump that was promised yesterday against what happened.

        The plan said how much was going into the grid; the meter's export
        readings say how much actually did.  What is missing is a loss, and
        a dump that lost is what makes the next one harder to justify.

        The house's own surplus solar also comes through the export meter,
        so this is an upper bound on what the battery sent.  In winter that
        is close to nil; in summer it is generous, and a generous reading
        makes the next dump easier rather than harder, which is the safe way
        to be wrong.
        """
        pending = self.model.get("dump_pending")
        if not pending or pending.get("day") != day:
            return
        export_mpan = str(self.data.get("export_mpan") or "")
        export_serial = str(self.data.get("export_meter_serial") or "")
        slots = pending.get("slots") or []
        if not export_mpan or not export_serial or not slots:
            self.model["dump_pending"] = None
            return

        start = datetime.fromisoformat(slots[0]["start"])
        end = datetime.fromisoformat(slots[-1]["end"])
        try:
            readings = await self.hass.async_add_executor_job(
                self.octopus.consumption, export_mpan, export_serial,
                start, end, "export")
        except OctopusError as exc:
            _LOGGER.debug("the export readings could not be read: %s", exc)
            return

        actual_kwh = 0.0
        realised_p = 0.0
        for reading in readings:
            for slot in slots:
                if not (datetime.fromisoformat(slot["start"])
                        <= reading["start"]
                        < datetime.fromisoformat(slot["end"])):
                    continue
                actual_kwh += reading["kwh"]
                realised_p += reading["kwh"] * float(slot.get("price") or 0.0)
                break

        planned_kwh = float(pending.get("kwh") or 0.0)
        expected_p = sum(
            float(slot.get("price") or 0.0)
            * planned_kwh / max(1, len(slots))
            for slot in slots)
        # What was promised, less what was delivered, at the price it was
        # promised at.
        paid = realised_p - expected_p
        learning.update_dump(self.model, paid, planned_kwh)
        self.model["dump_pending"] = None
        await self._async_save_model()

    # -- the savings -----------------------------------------------------------

    async def _async_settle_savings(self, data: dict[str, Any]) -> None:
        """Settle the days the meter has readings for, and keep the totals.

        The meter's readings arrive a day or two late, so a day is settled
        after the fact.  What is settled is kept, and the running totals are
        worked out from what has been kept.

        The routine only does work when there is something to do: a day
        that has settled is never settled again, and a day that cannot be
        settled is left alone for a while rather than tried every five
        minutes.  On the first run the whole of the inverter's hourly record
        is settled, a few days at a time, so the running totals start with a
        history rather than with nothing.
        """
        today = datetime.now(self.tz).date()
        now = datetime.now(self.tz)
        record = self.model.setdefault("savings", {})
        days = record.setdefault("days", {})
        attempted = record.setdefault("attempted", {})
        candidates = self._candidate_days(days, attempted, today, now)
        changed = False
        for day in candidates[:SAVINGS_PER_CYCLE]:
            attempted[day.isoformat()] = now.isoformat()
            changed = True
            try:
                figure = await self._async_settle_day(
                    day, data.get("tariffs") or {})
            except (FoxESSError, OctopusError) as exc:
                _LOGGER.debug("the saving for %s could not be settled: %s",
                               day.isoformat(), exc)
                continue
            if figure is None:
                continue
            days[day.isoformat()] = figure
            attempted.pop(day.isoformat(), None)
            changed = True
            _LOGGER.info("the saving for %s settled at %.1fp", day, figure)
        if changed:
            self._forget_old_attempts(attempted, now)
            await self._async_save_model()
        self._publish_savings(data, days, today)

    def _candidate_days(self, days: dict[str, float],
                        attempted: dict[str, str], today: date,
                        now: datetime) -> list[date]:
        """The days that might be ready to be settled, most recent first.

        The whole of the inverter's hourly record is looked at, so the
        running totals can start with a history rather than with nothing.
        The days that have already settled are left out, and a day that has
        been tried and failed is left alone for an hour rather than tried
        every five minutes.
        """
        out = []
        for back in range(SAVINGS_BACKFILL_DAYS, 0, -1):
            day = today - timedelta(days=back)
            if day.isoformat() in days:
                continue
            if self._tried_recently(attempted, day, now):
                continue
            out.append(day)
        out.reverse()
        return out

    def _tried_recently(self, attempted: dict[str, str], day: date,
                         now: datetime) -> bool:
        """Whether a day has been tried and failed within the last hour."""
        stamp = attempted.get(day.isoformat())
        if not stamp:
            return False
        try:
            when = datetime.fromisoformat(stamp)
        except (TypeError, ValueError):
            return False
        return now - when < timedelta(hours=1)

    def _forget_old_attempts(self, attempted: dict[str, str],
                              now: datetime) -> None:
        """Keep the record of attempts small."""
        for day, stamp in list(attempted.items()):
            try:
                when = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                attempted.pop(day, None)
                continue
            if now - when > timedelta(days=7):
                attempted.pop(day, None)

    async def _async_settle_day(self, day: date,
                                 tariffs: dict[str, Any]) -> float | None:
        """The saving of one day, measured, or None when it cannot be.

        The day is measured over hours: what the house used and what the sun
        made come from the inverter, what came off the grid and what went
        back to it come from the meter, and the prices come from Octopus.

        Only the hours that can be measured are used - an hour with no price,
        or with no reading from the meter, is left out of both sides of the
        comparison rather than counted as a zero.
        """
        report = await self.hass.async_add_executor_job(
            self.foxess.hourly_report, day,
            [LOADS_VARIABLE, PV_TOTAL_VARIABLE])
        loads = report.get(LOADS_VARIABLE) or {}
        pv = report.get(PV_TOTAL_VARIABLE) or {}
        if not loads:
            # The datalogger has forgotten this day.
            return None
        daily = await self.hass.async_add_executor_job(
            self.foxess.daily_report, day, [GRID_VARIABLE, LOADS_VARIABLE])
        if not self._agrees(daily, LOADS_VARIABLE, sum(loads.values()), day):
            return None
        import_series, export_series = await self._async_day_prices(day, tariffs)
        if not import_series:
            return None

        metered = await self._async_day_readings(day, "import")
        exported = await self._async_day_readings(day, "export")
        if not metered:
            return None
        if not self._agrees(daily, GRID_VARIABLE, sum(metered.values()), day):
            # The meter and the inverter do not agree about the grid.  One of
            # them is wrong, and a saving worked out from the wrong one is
            # worse than no saving at all.
            _LOGGER.debug("the meter and the inverter disagree about %s",
                           day.isoformat())
            return None

        hours = []
        for hour in range(24):
            if hour not in metered:
                continue
            # The hour on the local clock, which is the clock the prices
            # are settled on.
            start = datetime(day.year, day.month, day.day, hour, tzinfo=self.tz)
            price_in = band_rate(import_series, start)
            price_out = band_rate(export_series, start)
            if price_in is None or price_out is None:
                continue
            hours.append({
                "import_p": price_in,
                "export_p": price_out,
                "load": float(loads.get(hour) or 0.0),
                "pv": float(pv.get(hour) or 0.0),
                "imported": float(metered.get(hour) or 0.0),
                "exported": float(exported.get(hour) or 0.0),
            })
        if len(hours) < SAVINGS_MINIMUM_HOURS:
            _LOGGER.debug("only %s of the hours of %s could be measured",
                           len(hours), day.isoformat())
            return None
        return savings.settled_saving(hours)

    async def _async_day_readings(self, day: date,
                                   direction: str) -> dict[int, float]:
        """The meter's readings for one day, by the hour of the local clock."""
        start = self._day_start(day)
        end = datetime.combine(day + timedelta(days=1), time(0, 0),
                                tzinfo=self.tz)
        if direction == "export":
            mpan = str(self.data.get("export_mpan") or "")
            serial = str(self.data.get("export_meter_serial") or "")
        else:
            mpan = str(self.data.get("mpan") or "")
            serial = str(self.data.get("meter_serial") or "")
        readings = await self.hass.async_add_executor_job(
            self.octopus.consumption, mpan, serial, start, end, direction)
        return _by_hour(readings, self.tz)

    def _agrees(self, daily: dict[str, Any], variable: str, measured: float,
                day: date) -> bool:
        """Whether two measurements of the same thing are close enough.

        The inverter's own daily register and its hourly report are two
        measurements of the same day, and the meter is a third.  When they
        disagree the day is left alone: a saving worked out from figures
        that do not agree is worse than no saving at all.
        """
        values = daily.get(variable) or {}
        try:
            expected = float(values.get(day.day) or 0.0)
        except (TypeError, ValueError):
            expected = 0.0
        if expected <= 0.0:
            # Nothing to compare with, so nothing to disagree about.
            return True
        return abs(measured - expected) <= SAVINGS_AGREEMENT * expected

    async def _async_day_prices(self, day: date,
                                tariffs: dict[str, Any]) -> tuple[list[dict], list[dict]]:
        """The import and export prices for a day, as they were published."""
        start = self._day_start(day)
        end = datetime.combine(day + timedelta(days=1), time(0, 0),
                                tzinfo=self.tz)
        out: list[list[dict]] = []
        for kind in ("import", "export"):
            product = tariffs.get(f"{kind}_product")
            tariff = tariffs.get(kind)
            series: list[dict] = []
            if product and tariff:
                series = await self.hass.async_add_executor_job(
                    self.octopus.rate_series, product, tariff, start, end)
            out.append(series)
        return out[0], out[1]

    def _day_start(self, day: date) -> datetime:
        """The moment a local day begins.

        The local clock is the clock the prices are settled on, so the day's
        hours are the local hours.  On a clock-change day there are 23 or 25
        of them, and the day's end is the next local midnight rather than
        twenty-four hours later.
        """
        return datetime(day.year, day.month, day.day, tzinfo=self.tz)

    def _publish_savings(self, data: dict[str, Any], days: dict[str, float],
                         today: date) -> None:
        """Put the running totals into the data."""
        totals = savings.period_totals(days, today)
        data["saving_day_p"] = round(totals["day"], 1)
        data["saving_week_p"] = round(totals["week"], 1)
        data["saving_month_p"] = round(totals["month"], 1)
        data["saving_year_p"] = round(totals["year"], 1)
        data["total_saving_p"] = round(totals["total"], 1)
        data["saving_days"] = len(days)
        data["saving_last_day"] = max(days) if days else None

    async def _async_record_forecast(self) -> None:
        """Keep the forecast, so tomorrow it can be judged against reality.

        The forecast is judged against what the sky actually did, so it has
        to be remembered rather than fetched again - the forecast that comes
        back tomorrow is a different forecast.

        A day is recorded once and then left alone.  The forecast carries
        three weeks of history with it, and Open-Meteo's answer for a day
        that has already happened is its re-analysis of that day, not the
        forecast that was issued for it.  Recording that would be comparing
        the sky with itself: the forecast would always look perfect, the
        confidence would sit at its maximum, and the gate that stops the
        integration selling on a bad forecast would never fire.
        """
        forecast = getattr(self, "_forecast", {}) or {}
        half = forecast.get("half_hourly_kwh") or {}
        kept = self.model.setdefault("pv_forecast", {})
        today = datetime.now(self.tz).date().isoformat()
        for day, values in half.items():
            if day < today or day in kept:
                continue
            kept[day] = {str(index): value for index, value in enumerate(values)}
        # A fortnight is plenty: only yesterday is ever needed.
        if len(kept) > 14:
            for day in sorted(kept)[:-14]:
                kept.pop(day, None)

    async def async_learn(self, observations: list[dict[str, Any]],
                          pv_forecast: dict[int, float],
                          pv_actual: dict[int, float]) -> None:
        """Fold a day's observations into the model."""
        learning.update_load(self.model, observations)
        learning.update_pv(self.model, pv_forecast, pv_actual)
        await self._async_save_model()


def describe_slot(slot: dict[str, Any]) -> str:
    """A slot's action in words."""
    from .planner import describe
    return describe(slot)


def describe_peak(slots: list[dict], result: dict[str, Any],
                  band: list[int]) -> dict[str, Any]:
    """What the peak is, and whether the plan kept the grid out of it.

    The band is the most expensive period of the day.  ``kept_clear`` says
    whether the plan bought the house's peak from the battery rather than
    from the grid; ``protected`` says whether the planner was even allowed
    to import in those half hours - it is not, unless the battery could not
    possibly cover them, in which case the house comes first.
    """
    if not band:
        return {"protected": False, "kept_clear": True, "band": [],
                "reason": "there is no peak in today's prices"}
    planned = result.get("slots") or []
    peak_slots = [planned[index] for index in band if index < len(planned)]
    imported = sum(float(slot.get("import_kwh") or 0.0) for slot in peak_slots)
    first = slots[band[0]] if band[0] < len(slots) else {}
    last = slots[band[-1]] if band[-1] < len(slots) else {}
    start = first.get("start")
    end = last.get("end")
    return {
        "protected": bool(result.get("peak_protected")),
        "kept_clear": imported <= 1e-6,
        "band": list(band),
        "start": start.isoformat() if start else "",
        "end": end.isoformat() if end else "",
        "price_p": round(float(first.get("import_p") or 0.0), 2),
        "import_kwh": round(imported, 3),
        "reason": ("the grid is not used in the peak"
                   if imported <= 1e-6 else
                   "the battery could not cover the peak"),
    }


def _by_hour(readings: list[dict], tz: Any) -> dict[int, float]:
    """The meter's readings, bucketed by the hour of the local clock.

    The inverter's report is by the hour, so the meter's half hours are put
    into the same buckets.  The prices are settled on the local clock too,
    so the hour is the local one.
    """
    out: dict[int, float] = {}
    for reading in readings or []:
        start = reading.get("start")
        if not start:
            continue
        try:
            hour = start.astimezone(tz).hour
        except (AttributeError, ValueError):
            continue
        out[hour] = out.get(hour, 0.0) + float(reading.get("kwh") or 0.0)
    return out


__all__ = ["FoxESSAgileCoordinator", "PLAN_HORIZON"]
