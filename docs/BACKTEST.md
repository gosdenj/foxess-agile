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
- **The house:** the Octopus meter's own half-hourly readings (10,081 import
  and 10,081 export), the inverter's own daily registers (214 days of house
  consumption, PV yield, grid in, grid out, battery charge and discharge),
  the inverter's hourly registers where they exist, and a reanalysis of the
  sky for the shape of the sun.
- **The planner:** the shipped one, unchanged. The plan comes from
  `planner.plan`, the arithmetic from `backtest.run` and
  `backtest.compare_tariffs`.

Both tariffs were run over the same days, with the same load and the same
sun, so the comparison is a comparison and not an accident of the weather.

**The run.** These are the figures from the run of 4 December 2026, made with
the planner as it ships now. Running it again moves them by a penny or two -
Octopus restates settled readings and the inverter reconciles its own
registers as the days pass - and the planner is the same code either way,
which is checked by running a settled window twice and comparing the output
byte for byte.

## What it found

| | Agile | Flux |
|---|---:|---:|
| The house alone, over 210 days | £299.19 | £145.78 |
| With the planner | £122.63 | **−£56.00** |
| Saved, over 210 days | £176.56 | **£201.77** |
| Saved, a day | 84.1p | **96.1p** |
| Imported | 2,180 kWh | 2,228 kWh |
| Exported | 2,019 kWh | 2,095 kWh |
| ...of it from the battery | 1,172 kWh | 1,216 kWh |

Best day on Flux: 4 October, £1.65 without the battery, £0.46 with it - a
saving of £1.19. Worst day on Flux: 26 November, £3.39 without, £2.92 with.

**Not one of the 210 days lost money on Flux.** The worst still saved 47p. On
Agile seven days did lose money, the worst of them 17 August, when the house
was already £0.71 in credit without a battery and the plan spent 60p of that
credit buying energy it did not need. The best day on Agile was 20 September,
£3.31 better with the battery than without.

**Flux is the better tariff by these numbers**: £25 over seven months on the
saving alone, and a great deal more once the standing charges are counted.

### What "the house alone" means

The house with no battery, but with the same sun: it serves its own use from
the array, buys the shortfall at the import rate and sells the surplus at the
export rate. That is the same baseline the integration measures live, so the
number the card shows and the number published here are the same number -
both come from `savings.baseline_cost`.

**These figures were corrected.** The baseline used to charge the import rate
for the whole of the house's consumption *and* credit the sun's surplus on
top of it, which counted the PV-covered load twice. Measured over 21 days of
November 2026 that overstated the saving by 75p a day - £274 a year - and it
had done so in every figure published before. The table above is the
corrected run.

### A question the numbers raise

The battery is 11.52 kWh with a 30 % reserve, so 7.49 kWh of it is available
to send to the grid - about 7.04 kWh once the discharge losses are counted.
Yet the plan sends **8.75 kWh** from the battery on the brightest July days,
and 22.81 kWh to the grid in total.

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
| Energy bought | £374.92 | £423.32 |
| Energy sold | £291.64 | £517.62 |
| Battery wear, at 1p a kWh charged | £39.35 | £38.30 |
| Standing charges, 210 days | £124.45 | £99.69 |
| **Net over 210 days** | **£247.08 to pay** | **£43.69 to pay** |
| The same house with no battery | £423.64 to pay | £245.47 to pay |
| **The battery is worth** | **£176.56** | **£201.78** |

So on Flux the house would **pay £43.69** over the seven months, and on Agile
it would **pay £247.08**. Flux is £203.39 the better choice over that period -
about £29 a month. And on Flux the battery itself is worth £201.78 over those
seven months, about £29 a month.

The last two rows are arithmetic on the ones above: the baseline with the
standing charges added, and the difference between the two. The wear row is
what makes the table add up to the "with the planner" figure above it - the
planner charges a penny for every kilowatt hour it puts into the battery, so
the energy bought, the energy sold and the wear together are the plan's cost.

The reason is not subtle. Flux's export peak pays **30.16p** between 16:00
and 19:00, while its cheapest import is **16.09p** between 02:00 and 05:00.
A battery that buys in the small hours and sells in the evening makes 14.07p
a kWh before the round trip's losses, and **11.95p a kWh net** once they are
counted. Agile's export tracks the wholesale market and is usually well
below its own import rate at the same hour, so the same trade does not pay
there; and its standing charge is nearly 12p a day dearer.

The plan finds this on its own. Nothing in the code says "buy at 02:00 and
sell at 16:00"; the objective says a kWh kept for the house is worth the
import rate it avoids, and a kWh sold is worth the export rate, and the
program picks whichever is larger, slot by slot.

## The peak, and whether it was kept clear

The house should not take anything from the grid while the price is at its
worst. On Flux that is 16:00 to 19:00, at 37.20p, and it is the same band
every day of the year - the published rates for all 210 days carry 37.20p in
every half hour of it and nothing else.

The arithmetic above usually gets the planner there by itself, but "usually"
is not a guarantee, so the peak was measured over the same 210 days with the
forecast deliberately wrong:

| | Days the peak was kept clear | Bought in the peak |
|---|---:|---:|
| A perfect forecast | 210 of 210 | 0.00 kWh |
| The sun forecast 15 % high | 210 of 210 | 0.00 kWh |
| The sun forecast 15 % low | 210 of 210 | 0.00 kWh |
| The sun forecast 30 % high | 210 of 210 | 0.00 kWh |
| The sun forecast 30 % low | 210 of 210 | 0.00 kWh |
| The load forecast 15 % low | 210 of 210 | 0.00 kWh |

That is the planner with the peak given to it as a constraint, which is what
it is now: it may not take anything from the grid in those half hours, and it
buys ahead of them instead. On no day did the battery fail to cover the peak
either, so the constraint never had to be dropped to keep the house supplied.
The battery's state of charge is carried from one day to the next, as it is in
the backtest.

**An earlier measurement is worth keeping, because it says what the constraint
is for.** With nothing but the objective - no constraint at all - the planner
let the grid in at the peak on up to three days in 210, and by almost nothing:
0.03 kWh over the whole period. That figure was measured before the discharge
arithmetic was corrected and `tools/check_peak.py` no longer offers a way to
run the planner without the constraint, so it has not been re-measured. It is
kept here as the reason the constraint exists rather than as a current number.

The constraint is not unconditional, and it is worth saying what it cannot do.
The battery has 7.49 kWh above the 30 % floor; if the house needs more than
that across the peak, the grid has to make up the difference, and the plan
says so rather than leaving the house in the dark. And a forecast that is
wrong about the *load* cannot be rescued by a constraint on the planner,
because the planner does not know how wrong it is.

```bash
python3 tools/check_peak.py --start 2026-05-01 --end 2026-11-26 --pv-error -0.15
```

## How much of it survives a bad forecast

A perfect forecast is an upper bound. The forecast is not perfect, so the
planner was given a deliberately wrong one - the sun scaled by up to 30 % -
and the plan it made was then played out against what actually happened.

| Forecast error | Agile | Flux |
|---|---:|---:|
| none | 84.08p a day (100 %) | 96.08p a day (100 %) |
| +15 % | 81.62p (97 %) | 91.64p (95 %) |
| −15 % | 83.29p (99 %) | 92.42p (96 %) |
| +30 % | 77.87p (93 %) | 88.11p (92 %) |
| −30 % | 81.59p (97 %) | 86.48p (90 %) |

**A third of the forecast wrong still keeps 90 % of the saving on Flux**, and
97 % on Agile. The plan is not fragile: the trade it makes is a trade the
*prices* make, and the prices are known exactly; the forecast only decides
how much sun there is to sell.

There is a trap here that is worth naming. The shipped backtester has a
forecast-error knob that scales the sun and the load it is given - and then
uses the scaled figures for the baseline as well. That measures a *different
world*, not a wrong forecast, and it shows: the saving it reports goes **up**
when the sun is scaled up (Flux: 96.1p a day at no error, 97.5p at +15 %,
98.0p at +30 %). A real forecast error cannot make the saving go up. The
error is applied here where it belongs - the planner is given a wrong
forecast, and the plan it makes is then played out against what actually
happened - and the saving goes down, as it should: 96.1p becomes 86.5p at
−30 %, a loss of a tenth.

## The dump gate, and what it costs not to believe the forecast

The gate is the one part of the plan that rests on the weather. When it does
not believe the forecast it holds the dump back: every slot that was sending
battery energy to the grid becomes a slot that keeps it. The backtester
measures both ends of that, because the live gate decides from a model
learned by watching the sky and settled days cannot rebuild it - so these are
the two bounds, not two forecasts.

| | saving a day | exported | from the battery | held back |
|---|---:|---:|---:|---:|
| **Agile**, forecast believed | 84.08p | 2,019 kWh | 1,172 kWh | 0 |
| **Agile**, never believed | 65.15p | 944 kWh | 0 | 1,216 kWh |
| **Flux**, forecast believed | 96.08p | 2,095 kWh | 1,216 kWh | 0 |
| **Flux**, never believed | 34.97p | 853 kWh | 0 | 1,217 kWh |

So the pessimistic end is a smaller gain and not a loss: 65p a day on Agile
and 35p a day on Flux, against 84p and 96p when the forecast is believed.
What the gate gives up is the arbitrage - the energy bought in the small hours
to sell in the evening goes to the house instead of to the grid - and what it
keeps is the sun's own surplus, which is exported whether the battery dumps or
not.

The held-back column comes to more than the battery exports when the forecast
is believed, because a battery that is never emptied has more to sell on the
days that follow: the plan keeps asking to dump energy the gate will not let
it sell.

**A fallback was tried and taken out.** For a while a veto fell back to the
plan that would have been made if the forecast had promised no sun at all, on
the reasoning that the energy sold at the Flux peak was bought in the small
hours and the sky has no part in it. Measured over these 210 days it was a
loss rather than a smaller gain - **−261.87p a day on Flux and −176.35p on
Agile** - because a plan made without sun also throws away the solar that
would have served the house. Holding the dump is blunt, and it does give up
the Flux peak, but it does not invent a day without a roof on it.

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
| The evening peak half hour, average | 0.49 kWh |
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
energy it sells in the evening. The size of the arbitrage is uncertain by
roughly that much: a few pence a day, not tens of pence.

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
