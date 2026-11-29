# What the Lovelace card looks like

These are not drawings.  Each picture is the card's own JavaScript, loaded
into a page that looks like Home Assistant and drawn by a headless browser,
with the entity states that the integration's own sensors produce.

The states come from the integration's own coordinator, run against the live
inverter and the live Octopus account in **dry-run** mode: the real prices,
the real battery, the real forecast and a real plan.  Nothing is written to
the inverter - dry-run mode works the plan out and stops there.

The pictures were taken on 28 November 2026, at about half past three in the
afternoon.

To make them again:

```bash
python3 tools/mockup.py
```

That writes the pages and the pictures into `docs/mockups/`.

## The card on a banded tariff (Flux)

![The card in Home Assistant's dark theme](mockups/card-dark.png)

This is what the card looks like in Home Assistant's dark theme, on the
account's own tariff - Flux, which publishes three or four prices a day.

From the top:

- **The heading** and the **tariff** underneath it: the import tariff code,
  the export tariff code, and the region.  This is read from the account
  every cycle, so a tariff change shows up on its own.
- **The mode chip** on the right.  `dry-run` here, in orange.  It turns
  blue when the integration is running automatically, and says `paused` when
  it is not.
- **Import** and **Export**: the two prices right now, in pence per
  kilowatt hour.  On Flux these are 26.65p and 11.06p.
- **Battery**: the state of charge as a percentage, with a bar under it.  The
  30 % reserve is not drawn on the bar - the bar is what the battery is
  doing, not what the plan is allowed to do with it.
- **Next**: what the plan says the inverter will do next.  `charging at 3.8
  kW` here - the half hour that is running now is a charging one.
- **The plan**: a bar for each price band, tall for the expensive ones and
  short for the cheap ones, and coloured by what the plan does in it - grey
  for holding, blue for charging, orange for discharging.  Today and
  tomorrow are drawn one above the other.  A thin vertical line marks the
  half hour that is running now.  Hovering over a column says what it is:
  the times, both prices, the power, the state of charge at each end, and
  the action.
- **The dump decision**: whether the surplus goes to the grid or stays at
  home, and why.  Here it says `held back`, because the forecast is only 3 %
  trusted - a fresh install has nothing to compare the forecast against yet.
  The reason is spelled out underneath.
- **Solar**: the sunlight forecast for today and tomorrow.
- **Peak**: the most expensive period of the day, and whether the grid was
  kept out of it.  Here it is 16:00 to 19:00 at 37.20p - Flux's evening band,
  and the same every day of the year - and the note underneath says it is
  `covered from the battery - the grid is not used`.  When the battery
  cannot cover the period, the note says so instead.
- **Savings**: what the plan is worth, and what the battery has actually
  earned.  **Projected** is today's plan against doing nothing - £1.81 at
  the time the picture was taken.  **This week**, **this month** and **this
  year** are what the battery has actually earned, measured from the meter's
  own readings once they arrive: so they are a day or two behind, and they
  are a fact rather than a forecast.  The week can be negative, and here it
  was - £0.07 - because a day the battery filled at the wrong price and
  emptied at a worse one was a loss.
- **The buttons**: **Plan now**, **Apply** and **Pause**.
- **The note** under the buttons says what the mode means.  In a dry run it
  says that nothing is written until the week is up.

## The same card in the light theme

![The card in Home Assistant's light theme](mockups/card-light.png)

The card follows Home Assistant's theme.  There is nothing to configure: the
colours come from Home Assistant's own variables, and the card darkens and
lightens with the rest of the dashboard.

## The same card on a half-hourly tariff (Agile)

![The card on a half-hourly tariff](mockups/card-agile.png)

This is the card with the same house and the same forecast, but with Agile
prices - one price every half hour instead of a band that covers hours.

The day is drawn a half hour at a time: one bar for each half hour, tall for
the expensive ones.  Only every fourth one is labelled, with the time and the
price, because forty-eight prices do not fit across a card; the rest are in
the tooltip, which is where the exact price of any half hour is.

Here the import price is 34.08p and the export price 17.68p, and the plan is
holding rather than charging: on a half-hourly tariff the plan follows the
prices as they move, and at half past three on a November afternoon the
price is going up.

Notice that the plan is different from the Flux one.  On Flux the plan
charges in the cheap band and holds in the dear one.  On Agile the prices
move every half hour, and the plan follows them.

## The card before there is a plan

![The card with no plan yet](mockups/card-empty.png)

On a fresh install the card says `No plan yet - the integration publishes one
every few minutes.`  The first poll takes a moment longer than the rest,
because the model has to learn the shape of the house from the inverter's
own record before it can plan anything.

## What you can do with it

**The three buttons.**

| Button | What it calls | What happens |
|---|---|---|
| **Plan now** | `foxess_agile.plan_now` | works the plan out again and publishes it |
| **Apply** | `foxess_agile.apply_plan` | writes the plan on screen to the inverter |
| **Pause** | `foxess_agile.set_mode` | goes back to a dry run, and writes nothing |

**Apply** is only offered when writing is allowed - in a dry run and in
automatic mode.  It is greyed out in `suggest` mode, where the plan is worked
out and nothing is ever written.  **Pause** puts the integration back into a
dry run: the plan is still worked out and shown, but nothing is written.

**Charting the savings.**  The running total is an ordinary Home Assistant
sensor, so the built-in **statistics graph** card draws it without anything
being installed:

```yaml
type: statistics-graph
title: Savings
chart_type: line
stat_types: [sum]
period: month
entities:
  - sensor.foxess_agile_total_saving
```

and `stat_types: [change]` with `chart_type: bar` gives a bar for each day -
what the battery earned, and what it lost.  The card's period selector gives
the week, the month and the year views.

**The entities.**  The integration creates eighteen sensors, and the card
reads thirteen of them.  The others are `planned_import_cost`,
`planned_export_revenue`, `total_saving` and `daily_saving`, which are not
on the card because they are more use in a statistics graph or an energy
dashboard than in a picture.  Every one of them is an ordinary sensor, so
they can go into any other card: a glance tile, a history graph, a template
sensor, an automation.

**The services** are available to automations as well.  `foxess_agile.plan_now`,
`foxess_agile.apply_plan`, `foxess_agile.set_mode` (with `mode` set to
`suggest`, `dry_run` or `auto`) and `foxess_agile.restore_backup` are all
callable from an automation.

**The device panel.** The integration's own entry in Home Assistant's device
page carries an **Automatic mode** switch and three buttons: **Plan now**,
**Apply plan** and **Restore backup**.  The last one puts back the schedule
that was on the inverter before the last write, which is the way out if a
write ever goes wrong.

## What changes over the first week

The card is in `dry-run` mode when the integration is set up, and stays
there for seven days.  The plan is worked out, shown, and compared against
what the inverter actually did - but nothing is written.  The dry-run note
under the buttons says so for the whole week.

The mode chip is the one thing to watch.  When the dry run is up and the
forecast has been trusted enough, the chip turns blue and says `auto`, and
from then on the plan is written to the inverter as it changes.  Until then
it stays orange and says `dry-run`.

The forecast's confidence climbs as the days pass: the model compares what
it predicted against what the sun actually did, and the dump decision stops
saying `held back` once the forecast is worth believing.
