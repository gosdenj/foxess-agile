"""Constants for the FoxESS tariff scheduler.

Everything a setting can be is here, so the config flow, the planner and the
writer all agree on the same defaults.
"""

DOMAIN = "foxess_agile"

#: The platforms the integration sets up.
PLATFORMS = ["sensor", "switch", "button"]


# --- setup defaults --------------------------------------------------------

DEFAULT_REGION = "H"
DEFAULT_TIMEZONE = "Europe/London"
DEFAULT_RESERVE_SOC = 30
DEFAULT_MAX_SOC = 95
DEFAULT_ARRAY_KWP = 5.53
DEFAULT_TILT = 35
DEFAULT_AZIMUTH = 45
DEFAULT_PERFORMANCE_RATIO = 0.85
DEFAULT_DRY_RUN_DAYS = 7
#: How many schedule windows the inverter will take.  Zero means "whatever
#: the device says", which is what it is set to: the H1-5.0-E-G2 here reports
#: 96, so the plan is never short of room and nothing is ever folded away.
DEFAULT_GROUP_BUDGET = 0
DEFAULT_INVERTER_KW = 5.0
DEFAULT_DEGRADATION_P = 1.0
DEFAULT_FALLBACK_LOAD_KWH = 0.35

#: How long the most expensive period of the day is, in hours.  On Flux this
#: is the 16:00 to 19:00 band at 37.20p; the band is found from the prices
#: rather than written down, so it follows the tariff if Octopus changes it.
PEAK_HOURS = 3

#: How much the battery must have in hand, above the load, in a peak half
#: hour.  The state of charge is worked out in steps of a hundredth of a
#: kilowatt hour, so a plan that arrives at the peak with the load covered
#: and nothing to spare can still come up a whisker short when it is played
#: out.  Fifty watt-hours of margin is five steps, and it costs almost
#: nothing to carry.
PEAK_MARGIN_KWH = 0.05

#: The column names the house's own history is expected to have. A table
#: that belongs to somebody else has names nobody here chose, so they are
#: configurable - these are only the guesses.
DEFAULT_HISTORY_TIME_COLUMN = "recorded_at"
DEFAULT_HISTORY_PRODUCTION_COLUMN = "production_kwh"
DEFAULT_HISTORY_CONSUMPTION_COLUMN = "consumption_kwh"

#: How much of the house's own history to read, in days.
HISTORY_DAYS = 730

#: How often the learned model is re-seeded from that history, in days.  The
#: pattern is a season and not a day, so a month is often enough - and the
#: re-seed is what keeps it from going stale.
HISTORY_REFRESH_DAYS = 30

# --- physics ---------------------------------------------------------------

#: Charging and discharging each lose a little. The pair is what a kWh bought
#: on the grid is worth when it comes back out.
CHARGE_EFFICIENCY = 0.94
DISCHARGE_EFFICIENCY = 0.94
ROUND_TRIP = CHARGE_EFFICIENCY * DISCHARGE_EFFICIENCY

# --- how the integration runs ------------------------------------------------

MODE_SUGGEST = "suggest"
MODE_DRY_RUN = "dry_run"
MODE_AUTO = "auto"
MODES = (MODE_SUGGEST, MODE_DRY_RUN, MODE_AUTO)

# --- what a slot can do -----------------------------------------------------

#: Leave the inverter alone: it follows the house.
ACTION_HOLD = "hold"
#: As HOLD, but nothing may be exported - the energy stays in the battery.
ACTION_HOLD_NO_EXPORT = "hold_no_export"
#: As HOLD, but nothing may be imported - the battery must cover the house.
ACTION_HOLD_NO_IMPORT = "hold_no_import"
#: Force charging from the grid.
ACTION_CHARGE = "charge"
#: Force discharging, into the house or into the grid.
ACTION_DISCHARGE = "discharge"

#: The power levels a charge or a discharge may be asked for, as fractions of
#: the inverter's rating. Zero is not in here: "do not do it" is a different
#: action from "do it at no power".
POWER_LEVELS = (0.25, 0.5, 0.75, 1.0)

# --- learning ---------------------------------------------------------------

#: How fast the load profile moves towards what it sees.
LOAD_ALPHA = 0.15
#: An observation this many times the profile is an outlier - someone ran the
#: oven - and is folded in far more slowly.
LOAD_OUTLIER_FACTOR = 3.0
LOAD_OUTLIER_ALPHA = 0.02
#: How fast the daily total moves.
SCALE_ALPHA = 0.2
#: How fast the forecast's overall accuracy is re-estimated.
REALISATION_ALPHA = 0.25
#: How fast the per-slot forecast bias is re-estimated.
PV_BIAS_ALPHA = 0.15
#: How fast the dump outcome is re-estimated.
DUMP_ALPHA = 0.2

#: The forecast has to be this good before the planner will act on it.
#: The bar is this multiplied by the dump factor, so a run of losing dumps
#: raises it and a run of paying ones lowers it.
MIN_DUMP_CONFIDENCE = 0.35
#: A forecast this far out is not trusted at all.
CONFIDENCE_ERROR_LIMIT = 0.4
#: How much more than the forecast the sun has been delivering at a half hour
#: before that hour's forecast is not to be trusted. A forecast that has been
#: promising a third more sun than the sky delivers is not one to sell on.
MAX_SLOT_OVERPROMISE = 0.3
#: How many times that half hour has to have been checked before the
#: over-promising counts for anything.
MIN_BIAS_SAMPLES = 5

#: Where the learned model is kept.
STORAGE_KEY = "learning"
STORAGE_VERSION = 1

# --- cadences ----------------------------------------------------------------

POLL_FOXESS = 300        # the datalogger uploads every five minutes
POLL_METER = 600         # the live meter
POLL_HOURLY = 3600       # rates and forecasts
POLL_DAILY = 86400       # the settled readings that feed the learning

#: How often the array's production report is read. It is a month at a time
#: and barely changes, so it is not fetched on every cycle.
PV_REPORT_INTERVAL = 21600
