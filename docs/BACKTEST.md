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

Checked against the inverter's *hourly* register of house consumption, where
that exists, the reconstruction is close through the day and the evening and
least good in the small hours:

| | Error against the inverter's hourly register |
|---|---|
| Daytime and evening half hours | 0.2 to 0.4 kWh |
| 02:00 to 04:30, where the battery charges | up to 1.6 kWh |

That is the honest weakness. The small hours are exactly where the plan buys
the energy it sells in the evening, so the size of the arbitrage is uncertain
by roughly that much - a few pence a day, not tens of pence.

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

Two more tools sit beside it:

- `tools/reserve_compare.py` - what the reserve costs, and what the house's
  own rule costs, over the same kind of days.
- `tools/check_load.py` - the load reconstruction, day by day, against the
  inverter's own hourly register.
