# The backtest

The planner, the prices as they were published, and the house's own record
of what it actually did.

This is the test that settles the questions. Everything else - the plan, the
gate, the learning model - is a mechanism; this is the measurement of
whether the mechanism is worth having.

## What was run

- **The period:** 1 May to 26 November 2026, 210 days.
- **The prices:** the published rates for Octopus Agile and Octopus Flux in
  region H, fetched from Octopus's public rates endpoint for every half hour
  of the period. Agile is half-hourly (10,082 rows each side); Flux is banded
  (842 import rows, 844 export rows) and is cut into half hours at the same
  price.
- **The house:** the Octopus meter's own half-hourly readings (10,080 import
  and 10,080 export), the inverter's own daily registers (214 days of house
  consumption, PV yield, grid in, grid out, battery charge and discharge),
  the inverter's hourly registers where they exist, and a reanalysis of the
  sky for the shape of the sun.
- **The planner:** the shipped one, unchanged. The plan comes from
  `planner.plan`, the arithmetic from `backtest.run` and
  `backtest.compare_tariffs`.

Both tariffs were run over the same days, with the same load and the same
sun, so the comparison is a comparison and not an accident of the weather.

## What it found

| | Agile | Flux |
|---|---:|---:|
| The house alone, over 210 days | £621.03 | £522.02 |
| With the planner | £100.24 | **−£109.16** |
| Saved, over 210 days | £520.79 | **£631.18** |
| Saved, a day | 248.0p | **300.6p** |
| Imported | 2,295 kWh | 2,456 kWh |
| Exported | 2,293 kWh | 2,488 kWh |
| ...of it from the battery | 1,557 kWh | 1,755 kWh |

Best day on Flux: 10 July, £2.62 without the battery, −£1.82 with it.
Worst day on Flux: 24 October, £5.17 without, £4.22 with.

**Flux is the better tariff by these numbers**, and by a wide margin: £110
over seven months on the saving, and more on the bill.

### A question the numbers raise

The battery is 11.52 kWh with a 30 % reserve, so 7.49 kWh of it is available
to send to the grid - about 7.97 kWh once the discharge losses are counted.
Yet the plan sends **11.88 kWh** to the grid on the brightest July days.

That is not energy out of nowhere. On a 27 kWh day the array fills the
battery again in the afternoon, and the evening dump is of *fresh sun* rather
than of yesterday's: the battery is cycled more than once in a day. What has
to hold is that the state of charge never leaves the band between the reserve
and the ceiling, and that every kilowatt hour exported was in the battery at
the moment it was exported - and it does. Checked on every day of a July and
a November:

- the lowest state of charge on any day: **30.0 %** - the reserve is 30 %,
  and it is never crossed, to serve the house or to feed the grid
- the highest state of charge on any day: **93.1 %** - under the 95 % ceiling

```bash
python3 tools/check_export.py --days 20 --end 2026-07-31
```

## What the bill would look like

The figures above leave the standing charges out, because they are the same
either way. They are not, though, between the tariffs:

| | Agile | Flux |
|---|---:|---:|
| Standing charge, import | 59.26p a day | 47.47p a day |
| Standing charge, export | 0 | 0 |
| Energy bought | £404.37 | £483.29 |
| Energy sold | £345.20 | £633.72 |
| Standing charges, 210 days | £124.45 | £99.69 |
| **Net over 210 days** | **£183.62 to pay** | **£50.74 in credit** |

So on Flux the house would be **£50.74 in credit** over the seven months, and
on Agile it would **pay £183.62**. Flux is £234.36 the better choice over
that period - about £33 a month.

The reason is not subtle. Flux's export peak pays **30.16p** between 16:00
and 19:00, while its cheapest import is **16.09p** between 02:00 and 05:00.
A battery that buys in the small hours and sells in the evening makes 14.07p
a kWh, before the round trip's losses and the battery's wear - about 11p a
kWh, net. Agile's export tracks the wholesale market and is usually well
below its own import rate at the same hour, so the same trade does not pay
there; and its standing charge is nearly 12p a day dearer.

The plan finds this on its own. Nothing in the code says "buy at 02:00 and
sell at 16:00"; the objective says a kWh kept for the house is worth the
import rate it avoids, and a kWh sold is worth the export rate, and the
program picks whichever is larger, slot by slot.

## How much of it survives a bad forecast

A perfect forecast is an upper bound. The forecast is not perfect, so the
planner was given a deliberately wrong one - the sun scaled by up to 30 % -
and the plan it made was then played out against what actually happened.

| Forecast error | Agile | Flux |
|---|---:|---:|
| none | 248.00p a day (100 %) | 300.56p a day (100 %) |
| +15 % | 245.09p (99 %) | 295.29p (98 %) |
| −15 % | 246.09p (99 %) | 295.75p (98 %) |
| +30 % | 240.28p (97 %) | 291.28p (97 %) |
| −30 % | 242.98p (98 %) | 288.57p (96 %) |

**A third of the forecast wrong still keeps 96 % of the saving.** The plan is
not fragile: the trade it makes is a trade the *prices* make, and the prices
are known exactly; the forecast only decides how much sun there is to sell.

There is a trap here that is worth naming. The shipped backtester has a
forecast-error knob that scales the sun and the load it is given - and then
uses the scaled figures for the baseline as well. That measures a *different
world*, not a wrong forecast, and it shows: the saving it reports goes **up**
when the sun is scaled up (Agile: 248.0p a day at no error, 254.1p at +15 %,
258.0p at +30 %). A real forecast error cannot make the saving go up. The
error is applied here where it belongs - the planner is given a wrong
forecast, and the plan it makes is then played out against what actually
happened - and the saving goes down, as it should.

## The weak points, stated plainly

A backtest is only as good as the data it is run on, and two things in this
one are models rather than measurements.

**The load is reconstructed.** The meter's readings are what the house took
from the grid. When the battery is serving the house, the meter says nothing
about the house's consumption at all - in July the house used 15.1 kWh a day
and took only 8.0 kWh from the grid, because the sun and the battery covered
the rest. So the load has to be put back together: the battery's grid
charging is taken out of the metered import, and what is left - the load the
sun and the battery served at home - is put into the half hours where the
metered import was negligible, because those are the half hours the battery
was serving the house in. The day's total is then the inverter's own register
of house consumption for that day, which is a measurement.

Checked against the inverter's *hourly* register of house consumption on the
30 days where both exist:

| | Error |
|---|---:|
| Half hour by half hour, average | 0.16 kWh |
| The evening peak half hour, average | 0.48 kWh |
| The worst half hour on any day | 1.6 kWh, in the 02:00–04:30 charging window |

**The integration now learns its load from the same place.** The shipped
model takes the *shape* of the day from the inverter's hourly register of
house consumption and the *total* from its daily register, rather than from
the meter's import readings. That is the same distinction this backtest
draws, and `tools/check_load_model.py` measures what the difference is
worth: over 21 days in November 2026, a forecast built from the meter's
import shape was out by 0.44 kWh a half hour against the house's real use
and left the house without power in 73 half hours, where the forecast built
from the inverter's register was out by 0.16 kWh and served the house every
day.

So the shape is good - a sixth of a kilowatt hour in the average half hour -
and the worst case is the small hours, which is where the plan buys the
energy it sells in the evening. The size of the arbitrage is uncertain byroughly that much: a few pence a day, not tens of pence.

Two more things worth knowing about the data, because they bound what any
backtest of this house can claim:

- The metered import agrees with the inverter's own grid register to
  **+0.60 kWh a day** on average, worst +0.98. The metered export agrees to
  **−0.01 kWh a day**. Two independent instruments, and they agree.
- The inverter's **daily and hourly registers of house consumption differ by
  1.52 kWh a day** - about a ninth of the house's use. That is the device
  disagreeing with itself, and it is a floor on the uncertainty here that no
  amount of care in the reconstruction can get under.

**The sun comes from a reanalysis, not from the array.** The forecast's
irradiance is used for the shape of the day; the *amount* is calibrated
against what the array actually made. The array's own daily figures are
measurements and the calibration is fitted against them, but a reanalysis is
not a forecast and it is not the roof.

## Running it again

```bash
python3 tools/backtest_run.py --start 2026-05-01 --end 2026-11-26
```

The credentials come from the foxess-dashboard settings file or from the
environment. Nothing is printed that would identify the account, and nothing
is ever written to the inverter: the backtest reads the device and reads
Octopus, and stops there.

Three more tools sit beside it:

- `tools/reserve_compare.py` - what the reserve costs, and what the house's
  own rule costs, over the same kind of days.
- `tools/check_load.py` - the load reconstruction, day by day, against the
  inverter's own hourly register.
- `tools/check_load_model.py` - which source of truth makes the forecast
  closest to the house, and what the wrong one costs the plan.
