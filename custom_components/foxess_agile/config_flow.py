"""The setup.

Three steps: the inverter, the tariff, and the house. Each one checks what
it is given against the live API before moving on, because a key that is
wrong should be found here rather than three days later when the schedule
does not appear.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    DEFAULT_ARRAY_KWP,
    DEFAULT_AZIMUTH,
    DEFAULT_DEGRADATION_P,
    DEFAULT_DRY_RUN_DAYS,
    DEFAULT_GROUP_BUDGET,
    DEFAULT_HISTORY_CONSUMPTION_COLUMN,
    DEFAULT_HISTORY_PRODUCTION_COLUMN,
    DEFAULT_HISTORY_TIME_COLUMN,
    DEFAULT_INVERTER_KW,
    DEFAULT_MAX_SOC,
    DEFAULT_PERFORMANCE_RATIO,
    DEFAULT_REGION,
    DEFAULT_RESERVE_SOC,
    DEFAULT_TILT,
    DEFAULT_TIMEZONE,
    DOMAIN,
    MODE_AUTO,
    MODE_DRY_RUN,
    MODE_SUGGEST,
    MODES,
)
from .foxess_api import FoxESS, FoxESSError
from .history import History, HistoryError
from .octopus_api import Octopus, OctopusError

_LOGGER = logging.getLogger(__name__)

EU_DOMAIN = "https://www.foxesscloud.com"
US_DOMAIN = "https://portal.foxesscloud.us"


def _foxess_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required("foxess_api_key"): str,
        vol.Optional("device_sn", default=defaults.get("device_sn", "")): str,
        vol.Optional("foxess_domain", default=EU_DOMAIN): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[EU_DOMAIN, US_DOMAIN],
                mode=selector.SelectSelectorMode.DROPDOWN,
                translation_key="foxess_domain")),
    })


def _octopus_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required("octopus_api_key"): str,
        vol.Required("account_number"): str,
        vol.Optional("region", default=defaults.get("region", DEFAULT_REGION)): str,
    })


def _house_schema(defaults: dict[str, Any],
                  include_mode: bool = True) -> vol.Schema:
    schema: dict[Any, Any] = {
        vol.Optional("array_kwp", default=defaults.get("array_kwp",
                                                        DEFAULT_ARRAY_KWP)): vol.Coerce(float),
        vol.Optional("tilt", default=defaults.get("tilt", DEFAULT_TILT)): vol.Coerce(int),
        vol.Optional("azimuth", default=defaults.get("azimuth",
                                                      DEFAULT_AZIMUTH)): vol.Coerce(int),
        vol.Optional("performance_ratio", default=defaults.get(
            "performance_ratio", DEFAULT_PERFORMANCE_RATIO)): vol.Coerce(float),
        vol.Optional("reserve_soc", default=defaults.get("reserve_soc",
                                                          DEFAULT_RESERVE_SOC)): vol.Coerce(int),
        vol.Optional("max_soc", default=defaults.get("max_soc",
                                                      DEFAULT_MAX_SOC)): vol.Coerce(int),
        vol.Optional("inverter_kw", default=defaults.get("inverter_kw",
                                                          DEFAULT_INVERTER_KW)): vol.Coerce(float),
        vol.Optional("group_budget", default=defaults.get("group_budget",
                                                          DEFAULT_GROUP_BUDGET)): vol.Coerce(int),
        vol.Optional("degradation_p", default=defaults.get("degradation_p",
                                                          DEFAULT_DEGRADATION_P)): vol.Coerce(float),
        vol.Optional("timezone", default=defaults.get("timezone",
                                                      DEFAULT_TIMEZONE)): str,
    }
    if include_mode:
        schema[vol.Optional("mode", default=defaults.get(
            "mode", MODE_DRY_RUN))] = vol.In(MODES)
    return vol.Schema(schema)


def _history_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Optional("history_url", default=defaults.get("history_url", "")): str,
        vol.Optional("history_key", default=defaults.get("history_key", "")): str,
        vol.Optional("history_table", default=defaults.get("history_table", "")): str,
        vol.Optional("history_time_column", default=defaults.get(
            "history_time_column", DEFAULT_HISTORY_TIME_COLUMN)): str,
        vol.Optional("history_production_column", default=defaults.get(
            "history_production_column", DEFAULT_HISTORY_PRODUCTION_COLUMN)): str,
        vol.Optional("history_consumption_column", default=defaults.get(
            "history_consumption_column", DEFAULT_HISTORY_CONSUMPTION_COLUMN)): str,
    })


class FoxESSAgileConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """The three-step setup."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._foxess: dict[str, Any] = {}
        self._octopus: dict[str, Any] = {}
        self._house: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        """Step one: the inverter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                client = FoxESS(
                    api_key=user_input["foxess_api_key"],
                    device_sn=user_input.get("device_sn", ""),
                    domain=user_input.get("foxess_domain", EU_DOMAIN),
                )
                plants = client.plant_list()
                devices = client.device_list()
                if not devices:
                    errors["base"] = "no_inverters"
                else:
                    serial = user_input.get("device_sn") or ""
                    if not serial:
                        serial = devices[0].get("deviceSN", "")
                    detail = client.device_detail() if serial else {}
                    self._foxess = {
                        "foxess_api_key": user_input["foxess_api_key"],
                        "device_sn": serial,
                        "foxess_domain": user_input.get("foxess_domain", EU_DOMAIN),
                        "plant_timezone": (plants[0].get("ianaTimezone")
                                           if plants else DEFAULT_TIMEZONE),
                        "device_type": detail.get("deviceType", ""),
                        "battery_capacity": float(detail.get("batteryDesignCapacity")
                                                  or 11.52),
                    }
                    return await self.async_step_octopus()
            except FoxESSError as exc:
                _LOGGER.debug("the FoxESS key was refused: %s", exc)
                errors["base"] = "cannot_connect"
            except Exception as exc:  # noqa: BLE001 - the flow must not raise
                _LOGGER.debug("the FoxESS check failed: %s", exc)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="user",
            data_schema=_foxess_schema(self._data),
            errors=errors,
            description_placeholders={
                "hint": "The API key is in the FoxESS app under "
                        "Account - API management. The serial is on the "
                        "inverter, and the app can read it for you.",
            },
        )

    async def async_step_octopus(self, user_input: dict[str, Any] | None = None) -> Any:
        """Step two: the tariff."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                client = Octopus(
                    api_key=user_input["octopus_api_key"],
                    account_number=user_input["account_number"],
                    region=user_input.get("region", DEFAULT_REGION),
                )
                codes = client.tariff_codes()
                points = client.meter_points()
                self._octopus = {
                    "octopus_api_key": user_input["octopus_api_key"],
                    "account_number": user_input["account_number"],
                    "region": codes.get("region") or user_input.get("region", DEFAULT_REGION),
                    "import_tariff": codes.get("import", ""),
                    "export_tariff": codes.get("export", ""),
                    "mpan": points.get("mpan", ""),
                    "meter_serial": points.get("meter_serial", ""),
                    "export_mpan": points.get("export_mpan", ""),
                    "export_meter_serial": points.get("export_meter_serial", ""),
                }
                return await self.async_step_house()
            except OctopusError as exc:
                _LOGGER.debug("the Octopus key was refused: %s", exc)
                errors["base"] = "cannot_connect"
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("the Octopus check failed: %s", exc)
                errors["base"] = "unknown"

        return self.async_show_form(
            step_id="octopus",
            data_schema=_octopus_schema(self._data),
            errors=errors,
            description_placeholders={
                "hint": "The API key is on the Octopus dashboard. The account "
                        "number is the A-XXXXXXXXX on the same page.",
            },
        )

    async def async_step_house(self, user_input: dict[str, Any] | None = None) -> Any:
        """Step three: the house, and how much autonomy it gets."""
        if user_input is not None:
            self._house = dict(user_input)
            return await self.async_step_history()

        return self.async_show_form(
            step_id="house",
            data_schema=_house_schema(self._data),
            description_placeholders={
                "hint": "The reserve is what the battery keeps for a power "
                        "cut. The mode starts at a dry run, where the plan "
                        "is worked out but nothing is written to the inverter.",
                "tariff": self._octopus.get("import_tariff", "?"),
                "export_tariff": self._octopus.get("export_tariff", "?"),
                "model": self._foxess.get("device_type", "?"),
            },
        )

    async def async_step_history(self, user_input: dict[str, Any] | None = None) -> Any:
        """Step four: the house's own history, if there is any.

        This step is optional.  Left blank, the integration learns the
        house's level from the inverter's own register and behaves exactly as
        it would have.  Filled in, two years of the house's own production
        and consumption seed the learned model with a seasonal load level,
        and give the solar forecast a per-month calibration to work to.
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            history = {
                "history_url": user_input.get("history_url", ""),
                "history_key": user_input.get("history_key", ""),
                "history_table": user_input.get("history_table", ""),
                "history_time_column": user_input.get(
                    "history_time_column", DEFAULT_HISTORY_TIME_COLUMN),
                "history_production_column": user_input.get(
                    "history_production_column", DEFAULT_HISTORY_PRODUCTION_COLUMN),
                "history_consumption_column": user_input.get(
                    "history_consumption_column", DEFAULT_HISTORY_CONSUMPTION_COLUMN),
            }
            if any(history[key] for key in ("history_url", "history_key",
                                            "history_table")):
                # Something was given but not all of it: that is a mistake
                # worth reporting, not a reason to guess at the rest.
                if not all(history[key] for key in ("history_url", "history_key",
                                                    "history_table")):
                    errors["base"] = "incomplete_history"
                else:
                    try:
                        reader = History(
                            url=history["history_url"],
                            key=history["history_key"],
                            table=history["history_table"],
                            time_column=history["history_time_column"],
                            production_column=history["history_production_column"],
                            consumption_column=history["history_consumption_column"],
                        )
                        rows = reader.fetch(date.today() - timedelta(days=7),
                                            date.today())
                        if not rows:
                            errors["base"] = "no_history"
                        else:
                            data = {**self._foxess, **self._octopus,
                                    **self._house, **history}
                            data["mode"] = self._house.get("mode", MODE_DRY_RUN)
                            data["dry_run_started"] = None
                            await self.async_set_unique_id(
                                data.get("account_number") or "foxess-agile")
                            self._abort_if_unique_id_configured()
                            return self.async_create_entry(title="FoxESS Agile",
                                                           data=data)
                    except HistoryError as exc:
                        _LOGGER.debug("the history was refused: %s", exc)
                        errors["base"] = "cannot_connect"
                    except Exception as exc:  # noqa: BLE001 - the flow must not raise
                        _LOGGER.debug("the history check failed: %s", exc)
                        errors["base"] = "unknown"
            else:
                data = {**self._foxess, **self._octopus, **self._house, **history}
                data["mode"] = self._house.get("mode", MODE_DRY_RUN)
                data["dry_run_started"] = None
                await self.async_set_unique_id(
                    data.get("account_number") or "foxess-agile")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title="FoxESS Agile", data=data)

        return self.async_show_form(
            step_id="history",
            data_schema=_history_schema(self._data),
            errors=errors,
            description_placeholders={
                "hint": "Optional. The URL is your Supabase project's URL, "
                        "the key is the service role key, and the table "
                        "holds a timestamp with the production and the "
                        "consumption in kWh. Leave it blank to skip this "
                        "step: the integration learns the house's level "
                        "from the inverter either way.",
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> Any:
        return FoxESSAgileOptionsFlow(config_entry)


class FoxESSAgileOptionsFlow(config_entries.OptionsFlow):
    """Changing the settings afterwards."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        """The house's settings.

        The settings live in the config entry's *data*, because that is
        where the coordinator reads them from.  An options flow writes to the
        entry's *options*, so the entry is changed here as well - otherwise
        changing a setting on this form would appear to work and change
        nothing at all.

        The mode is not offered here: it is the integration's own state, and
        the switch on the card is what changes it.
        """
        if user_input is not None:
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data,
                      **user_input})
            return self.async_create_entry(title="", data={})
        defaults = dict(self.config_entry.data)
        return self.async_show_form(step_id="init",
                                    data_schema=_house_schema(defaults,
                                                              include_mode=False))


__all__ = ["FoxESSAgileConfigFlow", "FoxESSAgileOptionsFlow", "MODE_AUTO",
           "MODE_DRY_RUN", "MODE_SUGGEST"]
