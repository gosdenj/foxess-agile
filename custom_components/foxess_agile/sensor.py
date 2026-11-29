"""The sensors: what the plan, the prices and the forecast are doing.

Every sensor takes one number out of the coordinator's data and shows it.
Where the number is not there the sensor says so: Home Assistant shows an
unknown state, which is the honest answer - a price that has not been
published is not a price of zero.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import FoxESSAgileCoordinator
from .entity import FoxESSAgileEntity

PLATFORMS = ["sensor"]

#: Prices are in pence per kilowatt hour.
PENCE_PER_KWH = "p/kWh"
#: Money is in pence.
PENCE = "p"


# --- the readings -----------------------------------------------------------


def _rates_kind(data: dict[str, Any], side: str) -> str:
    """How the prices on one side of the meter are published."""
    rates = data.get("rates") or {}
    return str((rates.get(side) or {}).get("kind") or "unknown")


def _import_rate(data: dict[str, Any]) -> Any:
    """The price of importing, right now."""
    return data.get("import_price")


def _import_rate_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Whether the price is a band or a half hour."""
    return {"rate_kind": _rates_kind(data, "import")}


def _export_rate(data: dict[str, Any]) -> Any:
    """The price of exporting, right now."""
    return data.get("export_price")


def _export_rate_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Whether the price is a band or a half hour."""
    return {"rate_kind": _rates_kind(data, "export")}


def _next_action(data: dict[str, Any]) -> Any:
    """What the plan says the inverter will do next."""
    return data.get("next_action")


def _next_action_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """When the next action starts."""
    return {"at": data.get("next_action_at")}


def _dump_decision(data: dict[str, Any]) -> Any:
    """Whether the surplus goes to the grid or stays at home."""
    return (data.get("dump") or {}).get("decision")


def _dump_decision_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Why the decision was made, and how much is involved."""
    dump = data.get("dump") or {}
    return {
        "reason": dump.get("reason"),
        "dump_kwh": dump.get("dump_kwh"),
        "surplus_kwh": dump.get("surplus_kwh"),
        "slot_trust": dump.get("slot_trust"),
    }


def _confidence(data: dict[str, Any]) -> Any:
    """How much the forecast can be trusted, as a percentage.

    The score itself is a fraction, but a sensor that carries the percentage
    unit has to carry a percentage: a reading of "0.82 %" would say the
    forecast is barely trusted at all, when it is trusted 82 % of the time.
    """
    score = (data.get("confidence") or {}).get("score")
    return None if score is None else round(float(score) * 100.0, 1)


def _confidence_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """How the forecast has compared with reality so far."""
    confidence = data.get("confidence") or {}
    return {
        "realisation": confidence.get("realisation"),
        "samples": confidence.get("samples"),
    }


def _battery_soc(data: dict[str, Any]) -> Any:
    """How full the battery is."""
    return data.get("soc")


def _battery_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """How much energy that is."""
    return {"battery_kwh": data.get("battery_kwh")}


def _pv_today(data: dict[str, Any]) -> Any:
    """The sunlight forecast for today."""
    return data.get("pv_today_kwh")


def _pv_tomorrow(data: dict[str, Any]) -> Any:
    """The sunlight forecast for tomorrow."""
    return data.get("pv_tomorrow_kwh")


def _pv_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Whether the forecast has been checked against reality.

    The measured size of the array is worth showing: it is what the
    calibration found, and it is often not what the array is believed to be.
    """
    calibration = data.get("pv_calibration") or {}
    return {
        "calibrated": data.get("pv_calibrated"),
        "measured_kwp": calibration.get("kwp"),
        "factor": calibration.get("factor"),
        "calibration_days": calibration.get("days"),
        "calibration_note": calibration.get("note"),
    }


def _plan_value(data: dict[str, Any], key: str) -> Any:
    """A number out of the plan, if there is a plan."""
    return (data.get("plan") or {}).get(key)


def _planned_import_cost(data: dict[str, Any]) -> Any:
    """What the plan costs to buy."""
    return _plan_value(data, "import_cost_p")


def _planned_import_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """How much the plan buys."""
    return {"import_kwh": _plan_value(data, "import_kwh")}


def _planned_export_revenue(data: dict[str, Any]) -> Any:
    """What the plan earns by selling."""
    return _plan_value(data, "export_revenue_p")


def _planned_export_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """How much the plan sells."""
    return {"export_kwh": _plan_value(data, "export_kwh")}


def _estimated_saving(data: dict[str, Any]) -> Any:
    """What the plan is worth against doing nothing."""
    return data.get("estimated_saving_p")


def _total_saving(data: dict[str, Any]) -> Any:
    """What the battery has earned since it started keeping count.

    This is a running total, and it goes up and down: a day the battery
    filled at the wrong price and emptied at a worse one was a loss, and a
    counter that cannot go down is a counter that is not telling the truth.
    It is a ``total`` rather than a ``total_increasing`` for that reason.
    """
    return data.get("total_saving_p")


def _total_saving_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """How much history the running total is built from."""
    return {
        "days": data.get("saving_days"),
        "last_day": data.get("saving_last_day"),
    }


def _daily_saving(data: dict[str, Any]) -> Any:
    """What the battery earned on the last day that has settled."""
    return data.get("saving_day_p")


def _saving_week(data: dict[str, Any]) -> Any:
    """What the battery has earned this week."""
    return data.get("saving_week_p")


def _saving_month(data: dict[str, Any]) -> Any:
    """What the battery has earned this month."""
    return data.get("saving_month_p")


def _saving_year(data: dict[str, Any]) -> Any:
    """What the battery has earned this year."""
    return data.get("saving_year_p")


def _plan_state(data: dict[str, Any]) -> Any:
    """What the integration is doing at the moment."""
    return data.get("state")


def _plan_state_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """The mode, the plan itself, and how the last write went.

    The plan's slots are in here because the card draws the day from them:
    one entry per half hour, with the time, the action and the prices.  The
    times are written as strings, because an attribute has to survive being
    turned into JSON.
    """
    return {
        "mode": data.get("mode"),
        "dry_run_started": data.get("dry_run_started"),
        "dry_run_note": data.get("dry_run_note"),
        "last_write": data.get("last_write"),
        "last_write_ok": data.get("last_write_ok"),
        "slots": _serialised_slots(data.get("plan") or {}),
    }


def _serialised_slots(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan's slots, in a form that can be an attribute."""
    out: list[dict[str, Any]] = []
    for slot in (plan or {}).get("slots") or []:
        start = slot.get("start")
        end = slot.get("end")
        out.append({
            "index": slot.get("index"),
            "start": start.isoformat() if hasattr(start, "isoformat") else start,
            "end": end.isoformat() if hasattr(end, "isoformat") else end,
            "mode": slot.get("mode"),
            "kw": slot.get("kw"),
            "import_p": slot.get("import_p"),
            "export_p": slot.get("export_p"),
            "soc_start": slot.get("soc_start"),
            "soc_end": slot.get("soc_end"),
            "import_kwh": slot.get("import_kwh"),
            "export_kwh": slot.get("export_kwh"),
            "to_grid_kwh": slot.get("to_grid_kwh"),
        })
    return out


def _active_tariff(data: dict[str, Any]) -> Any:
    """The tariff the house is buying on."""
    return (data.get("tariffs") or {}).get("import")


def _active_tariff_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """The tariff the house is selling on, and where it is."""
    tariffs = data.get("tariffs") or {}
    return {
        "export_tariff": tariffs.get("export"),
        "region": tariffs.get("region"),
        "import_product": tariffs.get("import_product"),
        "export_product": tariffs.get("export_product"),
    }


def _peak(data: dict[str, Any]) -> Any:
    """The most expensive period of the day, and whether it was kept clear."""
    peak = data.get("peak") or {}
    if not peak.get("start"):
        return None
    return peak.get("start")


def _peak_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """When the peak is, what it costs, and whether the grid was kept out."""
    peak = data.get("peak") or {}
    return {
        "start": peak.get("start"),
        "end": peak.get("end"),
        "price_p": peak.get("price_p"),
        "kept_clear": peak.get("kept_clear"),
        "protected": peak.get("protected"),
        "import_kwh": peak.get("import_kwh"),
        "reason": peak.get("reason"),
    }


# --- the sensors ------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class FoxESSAgileSensorDescription(SensorEntityDescription):
    """A sensor, and where its value and attributes come from."""

    value_fn: Callable[[dict[str, Any]], Any]
    attributes_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None


SENSORS: tuple[FoxESSAgileSensorDescription, ...] = (
    FoxESSAgileSensorDescription(
        key="current_import_rate",
        translation_key="current_import_rate",
        name="Import rate",
        native_unit_of_measurement=PENCE_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_import_rate,
        attributes_fn=_import_rate_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="current_export_rate",
        translation_key="current_export_rate",
        name="Export rate",
        native_unit_of_measurement=PENCE_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_export_rate,
        attributes_fn=_export_rate_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="next_action",
        translation_key="next_action",
        name="Next action",
        icon="mdi:calendar-clock",
        value_fn=_next_action,
        attributes_fn=_next_action_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="dump_decision",
        translation_key="dump_decision",
        name="Dump decision",
        icon="mdi:transmission-tower",
        value_fn=_dump_decision,
        attributes_fn=_dump_decision_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="dump_confidence",
        translation_key="dump_confidence",
        name="Forecast confidence",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=_confidence,
        attributes_fn=_confidence_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="battery_soc",
        translation_key="battery_soc",
        name="Battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_battery_soc,
        attributes_fn=_battery_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="pv_forecast_today",
        translation_key="pv_forecast_today",
        name="Solar forecast today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_pv_today,
        attributes_fn=_pv_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="pv_forecast_tomorrow",
        translation_key="pv_forecast_tomorrow",
        name="Solar forecast tomorrow",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_pv_tomorrow,
        attributes_fn=_pv_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="planned_import_cost",
        translation_key="planned_import_cost",
        name="Planned import cost",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_planned_import_cost,
        attributes_fn=_planned_import_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="planned_export_revenue",
        translation_key="planned_export_revenue",
        name="Planned export revenue",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_planned_export_revenue,
        attributes_fn=_planned_export_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="estimated_saving",
        translation_key="estimated_saving",
        name="Projected saving",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_estimated_saving,
    ),
    FoxESSAgileSensorDescription(
        key="total_saving",
        translation_key="total_saving",
        name="Total saving",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=_total_saving,
        attributes_fn=_total_saving_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="daily_saving",
        translation_key="daily_saving",
        name="Daily saving",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_daily_saving,
    ),
    FoxESSAgileSensorDescription(
        key="saving_this_week",
        translation_key="saving_this_week",
        name="Saving this week",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_saving_week,
    ),
    FoxESSAgileSensorDescription(
        key="saving_this_month",
        translation_key="saving_this_month",
        name="Saving this month",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_saving_month,
    ),
    FoxESSAgileSensorDescription(
        key="saving_this_year",
        translation_key="saving_this_year",
        name="Saving this year",
        native_unit_of_measurement=PENCE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_saving_year,
    ),
    FoxESSAgileSensorDescription(
        key="plan_state",
        translation_key="plan_state",
        name="Plan state",
        icon="mdi:state-machine",
        value_fn=_plan_state,
        attributes_fn=_plan_state_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="active_tariff",
        translation_key="active_tariff",
        name="Tariff",
        icon="mdi:tag",
        value_fn=_active_tariff,
        attributes_fn=_active_tariff_attributes,
    ),
    FoxESSAgileSensorDescription(
        key="peak",
        translation_key="peak",
        name="Peak",
        icon="mdi:flash",
        value_fn=_peak,
        attributes_fn=_peak_attributes,
    ),
)


class FoxESSAgileSensor(FoxESSAgileEntity, SensorEntity):
    """One reading out of the coordinator's data."""

    entity_description: FoxESSAgileSensorDescription

    def __init__(self, coordinator: FoxESSAgileCoordinator, entry: ConfigEntry,
                 description: FoxESSAgileSensorDescription) -> None:
        """Set the sensor up against the coordinator."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """The value. None shows as unknown, which is not the same as zero."""
        return self.entity_description.value_fn(self.coordinator.data or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Whatever else is worth knowing about this reading."""
        attributes_fn = self.entity_description.attributes_fn
        if attributes_fn is None:
            return {}
        return attributes_fn(self.coordinator.data or {})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    """Set up the sensors from a config entry."""
    coordinator: FoxESSAgileCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        FoxESSAgileSensor(coordinator, entry, description)
        for description in SENSORS
    )


__all__ = ["PLATFORMS", "SENSORS", "FoxESSAgileSensor",
           "FoxESSAgileSensorDescription"]
