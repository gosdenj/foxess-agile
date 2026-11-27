# FoxESS Agile Scheduler

A Home Assistant integration that schedules a FoxESS H1-5.0-E-G2 inverter
against Octopus Energy prices. It reads the FoxESS Cloud Open API and the
Octopus APIs, works out a plan for each half hour with a dynamic program over
the battery's state of charge, and writes the result to the inverter's Mode
Scheduler as time windows with a work mode and per-window grid limits.

Banded tariffs (Octopus Flux) and half-hourly ones (Agile Octopus and Agile
Outgoing Octopus) are both supported. Nothing is written to the inverter until
the integration has been in a dry run for seven days.

## Installation

1. In HACS, open the menu (⋮) and choose **Custom repositories**.
2. Add `https://github.com/gosdenj/foxess-agile` with the category
   **Integration**.
3. Install **FoxESS Agile Scheduler**.
4. Restart Home Assistant.

## Setup

Settings → Devices & services → **Add integration** → **FoxESS Agile**. The
setup is three steps, and each one checks what it is given against the live
API before it moves on, so a key that is wrong is found here rather than three
days later when the schedule does not appear.

1. **The inverter.** The FoxESS API key and the inverter's serial number. The
   key is in the FoxESS app, under **Account → API management**. Leave the
   serial number empty and the flow reads it from your account; the model and
   the battery's capacity are read from the inverter at the same time.
2. **The tariff.** The Octopus API key and the account number. Both are on the
   Octopus dashboard - the account number is the `A-` number on the same page.
   The region and the tariff codes are read from the account rather than
   assumed, so the integration keeps working across a tariff change.
3. **The house.** The size of the array in kWp, the reserve, and the mode. The
   reserve is the percentage of the battery kept back for a power cut. The mode
   starts at `dry_run`, where the plan is worked out but nothing is written to
   the inverter. The step also takes the array's tilt and azimuth, the battery's
   limits, and the inverter's rating.

## What it does

**The plan.** Every half hour the planner runs a dynamic program over the
battery's state of charge. A kWh sold to the grid is worth the export rate; a
kWh kept for the house is worth the import rate it avoids. The program takes
whichever is larger, slot by slot, carrying the state of charge forward, so
the same planner is right on both tariffs without being told which one it is
on. On Flux the export peak pays well, so holding midday sun for it is worth
it; on Agile the export rate is below the import rate at every hour, so buying
to sell loses money and the program mostly declines to.

**The dump.** On a sunny day there is more energy than the house can use, and
the question is whether to sell it into the grid. The plan decides how much;
a separate gate then checks that decision, because it is the one that depends
on the weather. The forecast has to be trusted enough before any battery energy
goes into the grid, and the trust grows as the forecast is checked against
what the panels actually did. When it is not trusted enough, the energy stays
at home instead, which costs little and avoids buying it back at the peak.

**The dry run.** For the first seven days nothing is written to the inverter.
The plan is worked out, and the card shows what would have been written and
when. Only when the dry run has run its course, and the forecast has been
checked against reality at least three times, does the integration promote
itself to automatic and start writing.

**The forecast.** The sunlight expected today and tomorrow comes from
Open-Meteo, corrected for the array's size, tilt and azimuth, and calibrated
against what the array has actually produced.

## The house's own history (optional)

The integration can be pointed at a [Supabase](https://supabase.com) database
holding two years of solar production and household consumption. Supabase's
PostgREST API is plain HTTPS with a bearer key, so this needs nothing beyond
the standard library - no extra dependency and no separate service. The
database is read, and only ever read.

With a history configured, the learned model starts from real data instead of
starting empty: the load profile is seeded with two years of actual use, and
the array's collection factor is fitted per month rather than assumed for the
year. It also gives the backtester something to run against.

The history is **optional**. Without one, the integration learns from the
meter's own readings and everything else works exactly the same.

To look at a history before trusting it with anything:

```bash
python3 tools/history_report.py \
  --url https://your-project.supabase.co \
  --key "$SUPABASE_KEY" \
  --table your_table \
  --time-column recorded_at \
  --production-column production_kwh \
  --consumption-column consumption_kwh
```

The URL, key and table can also be given as `SUPABASE_URL`, `SUPABASE_KEY`
and `SUPABASE_TABLE` in the environment, so the key does not have to appear in
the shell's history.

## The Lovelace card

The card is a single JavaScript file with no build step and no dependencies.
Copy it into `config/www/`:

```bash
cp lovelace/foxess-agile-card.js /path/to/homeassistant/config/www/
```

Register it as a dashboard resource in `configuration.yaml`:

```yaml
lovelace:
  resources:
    - /local/foxess-agile-card.js
```

Then add the card to a dashboard:

```yaml
type: custom:foxess-agile-card
```

It shows the mode, the current import and export rates, the battery's state of
charge, the plan for the day as a timeline of half hours or bands coloured by
what the plan does, the dump decision and the reasoning behind it, the solar
forecast for today and tomorrow, and the estimated saving. The buttons are
**Plan now**, **Apply** and **Pause**.

Every key is optional:

| Key | What it does |
|---|---|
| `title` | the heading, `FoxESS Agile` by default |
| `entities` | override any of the entity ids the card reads |
| `plan_entity` | the entity holding the plan's slots |
| `services` | override the services the buttons call |

The card expects these entity ids, all of which the integration creates:

| Entity | Shows |
|---|---|
| `sensor.foxess_agile_current_import_rate` | the price of importing now |
| `sensor.foxess_agile_current_export_rate` | the price of exporting now |
| `sensor.foxess_agile_next_action` | what the plan says next |
| `sensor.foxess_agile_dump_decision` | dump, or held back, and why |
| `sensor.foxess_agile_dump_confidence` | how much the forecast is trusted |
| `sensor.foxess_agile_battery_soc` | the battery's state of charge |
| `sensor.foxess_agile_pv_forecast_today` | the sunlight forecast for today |
| `sensor.foxess_agile_pv_forecast_tomorrow` | the sunlight forecast for tomorrow |
| `sensor.foxess_agile_estimated_saving` | what the plan is worth |
| `sensor.foxess_agile_plan_state` | the mode, and the plan's slots |
| `sensor.foxess_agile_active_tariff` | the tariff the house is on |

The card finds them by name as well as by id, so it keeps working if Home
Assistant ever names them differently.

## Safety

- **Nothing is written for seven days.** The integration starts in a dry run
  and writes nothing to the inverter until that has run its course.
- **There is a kill switch.** **Pause** on the card puts the integration into
  a dry run, which stops it writing immediately. The same thing can be done
  from an automation with the `foxess_agile.set_mode` service and
  `mode: dry_run`.
- **The reserve is never planned below.** Every window the planner asks for
  carries the reserve as its floor, and the program will not schedule a
  discharge that takes the battery below it.
- **The schedule is backed up before it is replaced**, so the one that was
  there can be put back.
- **A write that does not take is noticed.** The schedule is checked before it
  is written and read back afterwards. If the inverter refuses it, or what
  comes back is not what was sent, the integration says so and stops writing.

## The design

**[PLAN.md](PLAN.md)** holds the measured findings and the full design: what
was measured against the live API, what the money says, how the planner works,
how a plan is mapped onto the FoxESS scheduler, the safety model, and the
build order.

## Development

Everything is standard library Python - there is nothing to install to run
the tests, and nothing to install for Home Assistant either.

```bash
python3 -m unittest discover -s tests    # the Python tests
node tests/card-smoke-test.js            # the card, against a stub DOM
```

The tests deliberately avoid the network: no test calls Octopus, FoxESS or
Open-Meteo. The ones that need Home Assistant run against a small stub of it
in `tests/ha_stub`.

## Credits

The FoxESS and Octopus clients, and the calibrated solar forecast, are ported
from [foxess-dashboard](https://github.com/gosdenj/foxess-dashboard) - the
wall-panel dashboard for the same inverter.
