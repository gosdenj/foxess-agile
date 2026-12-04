# FoxESS Agile Scheduler

<img src="custom_components/foxess_agile/brand/icon.png" width="96" align="right" alt="">

A Home Assistant integration that schedules a FoxESS H1-5.0-E-G2 inverter
against Octopus Energy prices. It reads the FoxESS Cloud Open API and the
Octopus APIs, works out what the battery should do in each half hour, and
writes the result to the inverter's Mode Scheduler as time windows with their
own grid limits.

Banded tariffs (Octopus Flux) and half-hourly ones (Agile Octopus and Agile
Outgoing Octopus) are both supported. Nothing is written to the inverter until
the integration has been in a dry run for seven days.

![The card in Home Assistant's dark theme](docs/mockups/card-dark.png)

## Installation

<!-- ha-marketplace:exclude-start -->

Home Assistant 2026.11 and later has the **Marketplace** built in — it is
HACS, brought into Home Assistant — and the repository is added from a link.
On 2026.10 and earlier, HACS is a custom integration that has to be
installed first.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=gosdenj&repository=foxess-agile&category=integration)

**Home Assistant 2026.11 or later**

1. Go to **Settings → Marketplace → Add from link**.
2. Enter `https://github.com/gosdenj/foxess-agile` and add it. The Marketplace
   asks what the repository holds; choose **Integration**.
3. Open the repository and choose **Install**. The setup opens straight away,
   and there is nothing to restart.

**Home Assistant 2026.10 or earlier**

1. Install HACS from **Settings → Apps → Install app → Get HACS**.
2. In HACS, open the menu (⋮) and choose **Custom repositories**.
3. Add `https://github.com/gosdenj/foxess-agile` with the category
   **Integration**.
4. Install **FoxESS Agile Scheduler**.
5. Restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Setup

Settings → Devices & services → **Add integration** → **FoxESS Agile
Scheduler**. On 2026.11 and later the Marketplace takes you straight there
after the install; on older versions you add it yourself. The setup is four
steps, and each one checks what it is given against the live API before it
moves on, so a key that is wrong is found here rather than three days later
when the schedule does not appear.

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
4. **The house's own history (optional).** The URL, key and table of a
   Supabase database holding two years of production and consumption. Leave
   them blank to skip it - see below for what it is for.

After the setup, **Configure** on the integration changes the house's
settings - the reserve, the array's size, the battery's limits - and the
integration restarts itself to pick them up.

An update still needs a restart, in the Marketplace as in HACS. Nothing is
written to the inverter until the integration has been in a dry run for seven
days, so a restart is never urgent.

## What it does

**The plan.** Every half hour the planner works out what the battery should do,
slot by slot, carrying the battery's state of charge forward. A kWh sold to the
grid is worth the export rate; a kWh kept for the house is worth the import
rate it avoids. The program takes whichever is larger, so the same planner is
right on both tariffs without being told which one it is on. On Flux the
export peak pays well, so holding midday sun for it is worth it; on Agile the
export rate is below the import rate at every hour, so buying to sell loses
money and the program mostly declines to.

**The peak.** The house is kept off the grid during the most expensive hours
of the day - see [The peak](#the-peak) below.

**The dump.** On a sunny day there is more energy than the house can use, and
the question is whether to sell it into the grid. The plan decides how much;
a separate gate then checks that decision, because it is the one that depends
on the weather. The forecast has to be trusted enough before any battery energy
goes into the grid, and the trust grows as the forecast is checked against
what the panels actually did. When it is not trusted enough, the energy stays
at home instead, which costs little and avoids buying it back at the peak.

**The forecast.** The sunlight expected today and tomorrow comes from
Open-Meteo, corrected for the array's size, tilt and azimuth, and calibrated
against what the array has actually produced.

**The dry run.** For the first seven days nothing is written to the inverter.
The plan is worked out, and the card shows what would have been written and
when. Only when the dry run has run its course, and the forecast has been
checked against reality at least three times, does the integration promote
itself to automatic and start writing.

## The peak

**The house should not take anything from the grid while the price is at its
worst.** On Flux that is 16:00 to 19:00, at 37.20p against 16.09p in the small
hours, and it is the same band every day of the year.

The planner is told that band and may not import in it, so it buys in the small
hours and holds the energy for the evening. The band is found from the published
prices rather than written down, so it follows the tariff - on a half-hourly
tariff, where the dearest hour moves with the market, it is the three hours
around it.

The one thing the rule cannot do is take energy from below the reserve. The
battery has 7.49 kWh above the 30 % floor, and if the house needs more than
that during the peak, the grid has to make up the difference. The constraint is
dropped then, rather than the house left without power, and the card says so.

Over 210 real days on Flux the peak was kept clear on every one of them - with
a perfect forecast, with the sun forecast 15 % or 30 % high or low, with the
load forecast 15 % low, and with the battery starting flat at the reserve every
morning. Before the rule existed it was missed on up to three days a year, by a
hair: 30 watt-hours over the whole period.

```bash
python3 tools/check_peak.py --days 210 --pv-error -0.15
```

## The Lovelace card

The pictures are drawn from the real card and the real data. There are more
of them in **[docs/MOCKUPS.md](docs/MOCKUPS.md)**.

<details>
<summary>The light theme, a half-hourly tariff, and a fresh install</summary>

![The card in Home Assistant's light theme](docs/mockups/card-light.png)

![The card on a half-hourly tariff](docs/mockups/card-agile.png)

![The card with no plan yet](docs/mockups/card-empty.png)

</details>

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
forecast for today and tomorrow, the peak and whether it was kept clear, and
the savings - what the plan is worth, and what the battery has actually
earned this week, this month and this year.

The buttons are **Plan now**, **Apply** and **Pause**. **Apply** writes the
plan to the inverter, so it is only offered when the integration is in
automatic mode; during the dry run it is greyed out, because the dry run is a
promise that nothing is written for seven days.

Every key is optional:

| Key | What it does |
|---|---|
| `title` | the heading, `FoxESS Agile` by default |
| `entities` | override any of the entity ids the card reads |
| `plan_entity` | the entity holding the plan's slots |
| `services` | override the services the buttons call |

The card finds its entities by name as well as by id, so it keeps working if
Home Assistant ever names them differently. These are the sensors the
integration creates, and the ones the card can use:

| Entity | Shows |
|---|---|
| `sensor.foxess_agile_current_import_rate` | the price of importing now |
| `sensor.foxess_agile_current_export_rate` | the price of exporting now |
| `sensor.foxess_agile_next_action` | what the plan says next |
| `sensor.foxess_agile_dump_decision` | dump, or held back, and why |
| `sensor.foxess_agile_dump_confidence` | how much the forecast is trusted |
| `sensor.foxess_agile_planned_import_cost` | what the plan will cost to buy from the grid |
| `sensor.foxess_agile_planned_export_revenue` | what the plan will earn by selling to the grid |
| `sensor.foxess_agile_battery_soc` | the battery's state of charge |
| `sensor.foxess_agile_pv_forecast_today` | the sunlight forecast for today |
| `sensor.foxess_agile_pv_forecast_tomorrow` | the sunlight forecast for tomorrow |
| `sensor.foxess_agile_peak` | the most expensive period of the day, and whether it was kept clear |
| `sensor.foxess_agile_estimated_saving` | what the plan is worth against doing nothing |
| `sensor.foxess_agile_total_saving` | what the battery has actually earned, running total |
| `sensor.foxess_agile_daily_saving` | what the battery earned on the last day that settled |
| `sensor.foxess_agile_saving_this_week` | what it has earned this week |
| `sensor.foxess_agile_saving_this_month` | what it has earned this month |
| `sensor.foxess_agile_saving_this_year` | what it has earned this year |
| `sensor.foxess_agile_plan_state` | the mode, and the plan's slots |
| `sensor.foxess_agile_active_tariff` | the tariff the house is on |

## The savings

Two numbers, and they are not the same thing.

**The projected saving** is what the plan on screen is worth against doing
nothing. It is available at once and it moves as the plan moves.

**The realised saving** is what the battery actually earned: the difference
between what the house would have paid that day with no battery at all, and
what it actually paid, over the same hours and at the same prices. It settles
a day or two later, because the meter's own readings arrive late, and it can
be negative - a battery that filled at the wrong price and emptied at a worse
one lost money that day.

The realised saving is kept as a running total in
`sensor.foxess_agile_total_saving`, which is a `total` rather than a
`total_increasing` for exactly that reason: it goes up and down, and a counter
that cannot go down is not telling the truth.

### Charting them

Home Assistant's own **statistics graph** card does the work, and nothing
needs installing. The running total as a line:

```yaml
type: statistics-graph
title: Savings
chart_type: line
stat_types: [sum]
period: month
entities:
  - sensor.foxess_agile_total_saving
```

The same thing as a bar for each day - what the battery earned, and what it
lost:

```yaml
type: statistics-graph
title: Savings by day
chart_type: bar
stat_types: [change]
period: month
entities:
  - sensor.foxess_agile_total_saving
```

The card's period selector gives the week, the month and the year views, and
the recorder keeps hourly statistics for years, so the history is a long one.
For a chart that groups by calendar week or month, the **Statistics Graph
Chart Card** from HACS does that too - it is the same data with a different set
of options.

## Safety

- **Nothing is written for seven days.** The integration starts in a dry run
  and writes nothing to the inverter until that has run its course.
- **There is a kill switch.** **Pause** on the card puts the integration into
  a dry run, which stops it writing immediately. The same thing can be done
  from an automation with the `foxess_agile.set_mode` service and
  `mode: dry_run`. A pause holds: it starts the seven days again, so the
  integration does not put itself back into automatic a minute later.
- **The reserve is never planned below.** Every window the planner asks for
  carries the reserve as its floor, and the program will not schedule a
  discharge that takes the battery below it - not to serve the house and not
  to feed the grid. The reserve is also written to the inverter as
  `minSocOnGrid`, so the plan and the device agree about it.
- **The schedule is backed up before it is replaced**, so the one that was
  there can be put back.
- **A write that does not take is noticed.** The schedule is checked before it
  is written and read back afterwards. If the inverter refuses it, or what
  comes back is not what was sent, the integration says so and stops writing.

The reserve is a choice, and it has a price: measured over 21 real November
days, moving it from the inverter's own 10 % floor to 30 % costs **72.5p a
day** - about £21 a month - and buys 3.5 kWh of cover in an outage instead of
1.15 kWh. It does not cost the evening peak: the planner buys in the small
hours and covers 16:00-19:00 from the battery at any reserve from 0 % to 40 %.

## What it is worth

The planner was run over **210 real days** - 1 May to 26 November 2026 - with
the prices as they were published and the house's own record of what it
actually did. The full method, the data's weak points and the numbers are in
**[docs/BACKTEST.md](docs/BACKTEST.md)**.

| | Agile | Flux |
|---|---:|---:|
| The house alone, over 210 days | £299.19 | £145.78 |
| With the planner | £100.62 | **−£109.60** |
| Saved, over 210 days | £198.57 | **£255.38** |
| Saved, a day | 94.6p | **121.6p** |

> These figures predate a correction to the planner's discharge arithmetic and
> have not been re-measured since; see the note at the top of
> [docs/BACKTEST.md](docs/BACKTEST.md). The prices and the reasoning below are
> unaffected.

Once the standing charges are counted - which are not the same on the two
tariffs - the house would be **£51.01 in credit** under Flux and would **pay
£183.91** under Agile.

The reason is not subtle. Flux pays **30.16p** for export between 16:00 and
19:00 against an import of **16.09p** in the small hours, so a battery that
buys overnight and sells in the evening makes about 11p a kWh net. Agile's
export usually sits below its own import rate at the same hour, so the same
trade does not pay there.

A forecast that is a third wrong still keeps 90 % of the saving, because the
trade the plan makes is a trade the *prices* make, and the prices are known
exactly.

Flux it is, then, on both sides. Octopus sells Flux as a pair and will not
split it, so the export side stays on Flux's own export rates rather than
Agile Outgoing's. The integration is not told any of this: it reads the
tariff codes off the account and prices whichever it finds, so it follows the
account if the account ever moves.

## The house's own history (optional)

The integration can be pointed at a [Supabase](https://supabase.com) database
holding two years of solar production and household consumption. Supabase's
PostgREST API is plain HTTPS with a bearer key, so this needs nothing beyond
the standard library - no extra dependency and no separate service. The
database is read, and only ever read.

With a history configured, the learned model starts from real data instead of
starting empty: the house's **seasonal level** - how much it uses on an
ordinary January against an ordinary August - is taken from two years of
actual use, and the array's collection factor is fitted per month rather than
assumed for the year.

The history is **optional**. Without one, the integration learns the house's
shape from the inverter's own hourly register and its level from the
inverter's daily register, and everything else works exactly the same. The
history is what makes the level *seasonal* rather than recent.

Note that the house's shape never comes from the meter's import readings:
they say what came off the grid, which when the battery is charging is mostly
the battery and not the house. See **[PLAN.md](PLAN.md)** §4.6.

There is a tool for looking at a history before trusting it with anything -
`tools/history_report.py` - and the URL, key and table can be given in the
environment as `SUPABASE_URL`, `SUPABASE_KEY` and `SUPABASE_TABLE`, so the key
does not have to appear in the shell's history.

## Development

**[PLAN.md](PLAN.md)** holds the measured findings and the full design: what
was measured against the live API, what the money says, how the planner works,
how a plan is mapped onto the FoxESS scheduler, the safety model, and the
build order.

Everything is standard library Python - there is nothing to install to run
the tests, and nothing to install for Home Assistant either.

```bash
python3 -m unittest discover -s tests    # the Python tests
node tests/card-smoke-test.js            # the card, against a stub DOM
python3 tools/check_names.py             # names that are used but never bound
```

The tests deliberately avoid the network: no test calls Octopus, FoxESS or
Open-Meteo. The ones that need Home Assistant run against a small stub of it
in `tests/ha_stub`. `tools/check_names.py` is the linter this repository does
without one - Python finds a missing name when it is used, not when the module
is loaded, so a module can be shipped with a name that is simply not there.

The tools in `tools/` do talk to the network, and they are the ones that
produce the numbers in `docs/BACKTEST.md`:

| Tool | What it does |
|---|---|
| `tools/backtest_run.py` | the backtest: the planner, the prices as they were, the house's own record |
| `tools/check_peak.py` | whether the plan keeps the grid out of the most expensive hours |
| `tools/reserve_compare.py` | what the reserve costs, and what the house's own rule costs |
| `tools/check_load.py` | the reconstructed load, day by day, against the inverter's hourly register |
| `tools/check_load_model.py` | which source of truth makes the forecast closest to the house, and what the wrong one costs |
| `tools/check_export.py` | whether the plan's export is physically possible |
| `tools/live_test.py` | the five live tests, against the inverter, with a restore after each |
| `tools/history_report.py` | a look at a Supabase history before trusting it with anything |
| `tools/mockup.py` | the pictures in this README and in `docs/MOCKUPS.md`, from the real card and the real data |

`tools/live_test.py` is the only one that writes to the inverter, and it does
nothing without both a test number and `--yes`:

```bash
python3 tools/live_test.py --test 1     # shows the schedule, writes nothing
python3 tools/live_test.py --test 1 --yes   # writes, then restores
```

## Credits

The FoxESS and Octopus clients, and the calibrated solar forecast, are ported
from [foxess-dashboard](https://github.com/gosdenj/foxess-dashboard) - the
wall-panel dashboard for the same inverter.
