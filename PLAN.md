# FoxESS × Octopus — a tariff scheduler for Home Assistant

A plan, not an implementation. Everything below was measured against the live
APIs on 27 November 2026, not read off a product page. Where a fact is
unverified it says so, and there is a test for it.

**Revision 2 — 27 November 2026.** Adds Octopus Flux support, the solar-gated
export dump, the learning model, and the public-repository build.

---

## 0. A correction to Revision 1

Revision 1 said: *"never grid-charge in order to export"*, on the strength of
104 Agile slots where the export rate was below the import rate in every one.

**That is true of Agile and false of Flux**, and it is the single most
important difference between the two tariffs for a battery.

| | buy at | sell at | net |
|---|---|---|---|
| **Flux** cheap band → export peak | 16.09p | 30.16p | **+10.46p/kWh** |
| **Agile** cheapest 3 h → best export slot | 31.16p | 36.09p | **+0.60p/kWh** |

Under Flux the export peak band (16:00–19:00, 30.16p) sits well above the
import cheap band (02:00–05:00, 16.09p), so buying cheap and selling into the
peak is worth about ten pence a kWh — and holding midday solar until that band
is worth **+19.10p/kWh**, because midday export only pays 11.06p.

So the rule is not "never grid-charge to export". The rule is:

> **Grid-charge for export only when the spread survives the round trip.** That
> is computed per slot from the published rates, so it is right on Flux and
> right on Agile without anyone having to know which tariff is in force.

Everything else in Revision 1 stands.

**A second correction, from six months of published rates.** Revision 1 also
said Agile import was "+19.03p/kWh more expensive" than Flux. That was one
unlucky week in November. Over **180 days of published rates (1 May – 26
November 2026)** the two are within three quarters of a penny of each other:

| | Agile import | Flux import | Agile export | Flux export |
|---|---|---|---|---|
| mean | 26.31p | 25.65p | 14.05p | 13.58p |
| cheapest | **−8.79p** | 14.61p | 0.00p | 4.70p |
| dearest | 94.76p | 37.20p | 46.52p | 30.16p |

So Flux is not the cheaper tariff. It is the **smoother** one: it averages the
market into three fixed blocks and never goes below zero. Agile tracks the
market, and on **341 half-hours over those six months the import price was
negative** — you were paid to take energy. Flux cannot do that, and it caps
what it will pay for an export at 30.16p where Agile paid 46.52p.

**And the shape of a day, over the same 180 days.** The eight cheapest half
hours of **every single day** fell between 00:00 and 03:59. The dearest were
16:00–19:00. And there is a **second cheap region at midday** — 10:00–14:00
averages 18.5p to 20.6p import, because the sun pushes the price down at
lunchtime. 12:00 averages 18.52p import and 10.49p export.

That is worth saying plainly, because it is **your strategy, confirmed by the
published data**:

- your 02:00–05:00 charge window is the overnight trough, every day;
- your 16:00–19:00 no-go zone is the evening peak, every day;
- and your mid-day top-ups land in the lunchtime dip, which on Agile is
  **cheaper than the standard band you pay on Flux** — 18.5p against 26.65p.

### 0.1 What the six months say about the choice

| | Flux | Agile |
|---|---|---|
| import, six-month mean | 25.65p | 26.31p |
| import, worst half hour | 37.20p | 94.76p |
| export, six-month mean | 13.58p | 14.05p |
| export, best half hour | 30.16p | 46.52p |
| half hours at a negative import price | 0 | **341** |
| half hours at a zero export price | 0 | **some** |
| 3 h cheap → 3 h dear, mean | 21.11p | 23.76p |
| the same, on the worst of 210 days | 21.11p | 13.05p |

On the plain average the two are a wash. Agile wins in three ways Flux cannot
reach: it pays you to consume on 341 half hours, it paid up to 46.52p for an
export, and its spread is wider more often — but it also exposes you to a
94.76p peak, which is a cost if the battery is not full when it arrives.

**This is a question for the software, not for me.** The comparison depends on
the month, on the season, on how much you export, and on how much the battery
can shift — and the planner can answer all four from the published rates and
two years of your own history. §4.9 says how.

---

## 1. The short version

Your H1-5.0-E-G2 can be driven on a half-hourly grid. The FoxESS scheduler
takes **time windows with a work mode and per-window grid limits**, and your
inverter declares room for up to 96 of them — though the cloud only ever hands
back 8, and establishing which is true is the first job.

Octopus publishes rates for both sides — half-hourly on Agile, banded on Flux
— and you already have an export MPAN and a battery that holds 11.52 kWh. The
pieces fit.

Three things shape the design:

1. **Flux is banded, not half-hourly.** Three fixed blocks a day, repriced
   roughly monthly: 02:00–05:00, 05:00–16:00, 16:00–19:00, 19:00–02:00. So
   under Flux the interesting decision is **how much** to dump in the export
   peak, not **when** — when is fixed at 16:00–19:00.

2. **The dump into the export peak is worth +19.10p/kWh**, against +10.46p/kWh
   for buying cheap and dumping, and it is only available if there is surplus
   to dump. So the dump has to be **gated on the solar forecast**: on a grey
   day there is nothing to shift into the peak, and the decision to grid-charge
   instead depends on the house's own consumption leaving headroom.

3. **Prices are published; load and sunlight are not.** The rate for every
   half hour is known in advance. How much the house will use, and how much
   sun there will be, are not — and they differ day to day, and differ from
   what the forecast said. That is what the learning model is for.

The build is a public GitHub repository with a Home Assistant config flow:
you paste the FoxESS API key and the Octopus API key, it checks both, and it
never writes to the inverter until you say so.

---

## 2. What is there, measured

### 2.1 The inverter

| | |
|---|---|
| Model | `H1-5.0-E-G2` (H1 G2), `productType: H1-G2` |
| Rated output | 5.0 kW |
| Firmware | manager 1.78, master 1.59, slave 1.03 |
| Battery | 4 × `ECS2900-2` BMU, design capacity **11.52 kWh** |
| Plant timezone | `Europe/London` |
| Scheduler | `function: {"scheduler": true}` |
| Master switch | `{"enable": true, "support": true}` |
| EMS / AI Link | **not present** — `/op/v1/ems/*` and `/op/v0/ems/*` both 404 |

That last row matters: it rules out a real-time power-setpoint actuator. The
Mode Scheduler is the only way to command this inverter, which shapes §4.

### 2.2 The scheduler's controls

Read live from `/op/v3/device/scheduler/get`:

| Field | Range | Meaning |
|---|---|---|
| `workMode` | `ForceCharge`, `ForceDischarge`, `SelfUse`, `Feedin`, `Backup`, `ForceCharge(BAT)`, `ForceDischarge(BAT)` | behaviour in the window |
| `secondWorkMode` | `Feedin`, `Backup`, `SelfUse` | secondary behaviour |
| `fdPwr` | 0 – 10500 W | force charge/discharge power (the app's `capacity × 1050`) |
| `fdSoc` | 10 – 100 % | stop charging/discharging here |
| `minSocOnGrid` | 10 – 100 % | floor held while on grid — **the outage reserve** |
| `maxSoc` | 10 – 100 % | ceiling in the window |
| `importLimit` | 0 – 100000 W | cap on grid import |
| `exportLimit` | 0 – 100000 W | cap on grid export |
| `pvLimit` | 0 – 20000 W | cap on PV |
| start/end | hour 0–23, minute 0–59 | window bounds, account-local time |

`importLimit` and `exportLimit` are the load-bearing discovery: a **direct,
per-window throttle on the grid connection**, which is exactly the primitive a
tariff scheduler needs. `exportLimit: 0` in a window should hold the energy in
the battery instead of selling it; `importLimit: 0` should stop it buying.

The global settings surface (`/op/v0/device/setting/get`) offers only
`PeakShaving`, `Feedin`, `Backup`, `SelfUse` — **no forced charge or
discharge**. Forced modes exist *only* as a scheduler group.

### 2.3 The group-count limit — answered

Measured again on 27 November 2026, reading all three scheduler endpoints on
the same device with no write:

| Endpoint | Groups returned | `maxGroupCount` |
|---|---:|---:|
| `/op/v0/device/scheduler/get` | 8 | not declared |
| `/op/v1/device/scheduler/get` | 8 | not declared |
| `/op/v3/device/scheduler/get` | **4** | **96** |

The eight was a v0/v1 artefact: four active groups plus four disabled
placeholders. The endpoint the software **writes** to is v3, and v3 returns
only the active groups and declares a ceiling of **96**.

So the ceiling is 96, not 8, and the "pivotal unknown" is settled: the plan
is never short of room. The writer therefore uses the device's own declared
limit rather than a hardcoded budget — a budget set lower than the device's
limit folds windows away that the inverter had space for, and every folded
window is money left on the table.

What the *write* path accepts is still §6's test 1, and it is worth running:
the declared ceiling and the accepted ceiling are not always the same thing.

### 2.4 Your current schedule

The app has written four real groups — the Flux cheap band plus two manual
top-ups — measured again on 27 November 2026:

| Window | Mode | fdPwr | fdSoc |
|---|---|---|---|
| 02:00 – 05:00 | ForceCharge | 5000 W | 100 % |
| 12:00 – 13:00 | ForceCharge | 2500 W | 70 % |
| 13:00 – 14:59 | ForceCharge | 3000 W | 85 % |
| 00:00 – 23:59 | SelfUse | 100 W | 20 % |

Every group carries `minSocOnGrid: 10`, `maxSoc: 100`, `exportLimit: 100000`
W, `importLimit: 100000` W and `pvLimit: 20000` W, and the three charge
groups carry `secondWorkMode: SelfUse`.

Two things follow from this that the earlier plan did not know:

- **The inverter's own limits are not the constraint.** A 100 kW import limit
  and a 100 kW export limit mean the inverter will not clip a 5 kW plan; the
  real ceiling on export is the DNO connection and the inverter's own rating.
- **The 02:00–05:00 force-charge to 100 % is exactly the Flux cheap band**,
  and it already fills the battery. Under Flux the software's import-side job
  is therefore not "find the cheap band" — that is fixed — but "decide how
  much to hold for the peak, and when to release it".

The fourth is a full-day `SelfUse` group that **overlaps** the other three.
FoxESS's own app writes overlapping groups, which contradicts the "no
overlapping windows" rule in the third-party `foxess-control` documentation
(`errno 42023`). That contradiction is test 2 in §6 — and it matters, because
if overlaps are legal then one catch-all group can sit underneath N narrow
windows and the group budget stops being the binding constraint.

**What the device reads back** (measured again on 27 November 2026, from
`/op/v3/device/scheduler/get`, with no write):

- The groups come back with `extraParam` as a nested object of **floats**, and
  with **no `enable` field at all**. The writer's read-back comparison
  therefore has to ignore `enable` and treat `5000` and `5000.0` as the same
  thing — which it does.
- The device **stores the window bounds exactly as they are given**: the app's
  own four groups use two different conventions, `02:00 → 05:00` and
  `13:00 → 14:59`, and neither has been adjusted. So a window written as
  `02:00 → 04:59` will come back as `02:00 → 04:59`.
- The full-day group is `00:00 → 23:59`, which says the end is **the last
  minute included** rather than an exclusive boundary. That is the convention
  the writer uses: a half hour ending at 04:00 becomes `03:59`.

The read-back comparison is therefore sound. What is still unknown is what the
device *accepts* — §6's five tests.

### 2.5 The Octopus account

From `GET /v1/accounts/A-3B178E7A/`:

- Postcode `PO4 0PL` → **region H**
- Import MPAN `2000014911734`, export MPAN `2000060835810`
- Meter serial `21L3505523`, one dual-register meter
- Current import tariff `E-1R-FLUX-IMPORT-23-02-14-H`
- Current export tariff `E-1R-FLUX-EXPORT-23-02-14-H`

History: Flexible Octopus → Octopus 12M Fixed → Flux import (from March 2025),
with a matching Flux export from the same date.

The tariff and rate endpoints are **public** — no API key needed. Only the
account and consumption endpoints need the key.

### 2.6 The tariffs, measured

27 November 2026, region H, VAT-inclusive p/kWh:

**Import**

| | Flux (yours now) | Agile |
|---|---|---|
| daily mean | **26.65** | **45.68** |
| cheapest | 16.09 (02:00–05:00) | 30.89 |
| dearest | 37.20 (16:00–19:00) | 71.46 |
| best 3 h apart | 21.11 p | 34.84 p |
| standing charge | 47.47 p/day | 59.26 p/day |

**Export**

| | Flux (yours now) | Agile Outgoing |
|---|---|---|
| daily mean | **13.61** | **23.08** |
| cheapest | 4.70 (02:00–05:00) | 16.25 |
| dearest | 30.16 (16:00–19:00) | 36.09 |
| best 3 h apart | 25.47 p | 16.85 p |
| standing charge | none | none |

**Flux is three fixed blocks a day**, repriced roughly monthly. Its 16:00–19:00
band is *both* the import peak (37.20p) *and* the export peak (30.16p) — the
one window where the grid is paying you 30p for energy and charging you 37p for
energy, simultaneously. That is the window this whole project exists to play.

On the export side, the alternatives are: **Outgoing Octopus** is a flat 12p
since 1 March 2026; **Prime Outgoing Octopus** is 16p for 16:00–19:00 and 9p
otherwise; **Agile Outgoing Octopus** is the half-hourly one.

Rates are published about **48 hours ahead** (I could see 26 Nov 17:30Z through
28 Nov 22:30Z at 17:25Z on the 27th), so tomorrow's full day is available from
roughly 16:00 UK time — and the plan is re-run when prices are revised.

### 2.7 The house and the sun

| | |
|---|---|
| Import, 20–25 Nov | 19.4 kWh/day (16.6, 21.3, 24.0, 21.6, 17.4, 15.4) |
| Mean load | 0.68 kW; peak slot 5.64 kW |
| Export, same period | **0.03 kWh/day** — essentially nil, because it is November |
| PV | 5.53 kWp, tilt 35°, azimuth 45° (south-west), PR 0.85 |
| Location | Portsmouth, 50.799 N, 1.0913 W |

November export is nil because the array cannot cover the load. Summer export
is where the money is, and the export MPAN's history only holds ~6 days, so
the plan's savings estimate is built from the PV forecast, not history.

**The forecast was over-predicting the sun by three quarters.** Measured on
27 November 2026 against the inverter's own production report (28 days,
1 October to 27 November): with the array's nameplate size and a performance
ratio of 0.85, the forecast promised **208 kWh** where the array actually made
**119 kWh** — a ratio of **0.57**. The forecast was promising **1.75×** what
the panels deliver.

The error is not a constant offset. On bright days the forecast is roughly
twice what the array makes (8 November: 11.9 kWh forecast, 6.2 kWh made;
13 November: 12.9 against 5.9) and on dull days it is nearly right
(15 November: 4.2 against 4.3; 20 November: 2.6 against 2.9). That is the
signature of a plane-of-array model that over-states the clear-sky
irradiance, not of an array that is the wrong size.

The **calibration is what fixes it**: fitting the measured production against
the forecast's irradiation gives a factor of **2.98 kWh per kWh/m²**, which
at a performance ratio of 0.85 implies an array of **3.51 kWp** rather than
the 5.53 kWp it is believed to be. The forecast that comes out of that is
honest, and it is the forecast the dump gate is judged against — so the gate
would have been judging a forecast that was three quarters too generous.

The calibration was **not wired up** in the first cut of the code: the
coordinator fetched the forecast but never fitted it, so the integration
would have run on the uncalibrated forecast forever. It is now fitted on
every cycle from the production report, and the measured size is on the
solar sensors.

The same numbers are in `foxess-dashboard`, so that dashboard's forecast is
over-predicting by the same factor.

**The inverter keeps the house's own consumption, hour by hour.** The device's
report endpoint (`POST /op/v0/device/report/query`) returns two shapes:

| `dimension` | What it gives | Kept for |
|---|---|---|
| `month` | one value per **day** of a month, positionally | the whole history (2025-01 returns zeros; 2025-06 and later work) |
| `day` | 24 values, one per **hour**, local time | about five weeks |

`loads` is the house's own consumption — what the house used, whether it came
from the grid, the sun or the battery. That is the measurement the planner
needs, and it is not the same thing as the meter's import readings.

Three facts about it, all measured on this house:

- The **hourly sum is about 1.5 kWh a day below the daily register** (mean
  −1.53 kWh/day over 37 days, 24 October to 27 November 2026), because each
  hour is rounded to a tenth of a kilowatt hour. The daily register is the
  better total; the hourly report is the only source of shape.
- The house's real shape, averaged over 37 days, is **flat** — 0.26 to
  0.43 kWh a half hour through the day — and rises in the evening to
  **0.48 kWh at 18:00 and 0.57 kWh at 19:00**. The meter's import over the
  same period is a different shape entirely: 2.29 kWh at 03:30, 0.01 kWh at
  19:00.
- On the **daily** register the identity `loads = import + discharge −
  charge` holds closely, so the daily figures can be checked against the
  meter's.

The daily register and the Supabase table are the same measurement: every
column of `solar_data_entries` matches the inverter's own register exactly
(mean and worst error 0.00 kWh), so the history is a mirror of the device
rather than a second opinion.

### 2.8 What you already have that we can reuse

`~/GitHub/foxess/foxess-dashboard` already contains, standard-library only:

- `foxess/api.py` — a working FoxESS Open API client: signing, `real/query`,
  device and plant listing, report endpoints.
- `foxess/octopus.py` — a working Octopus client: REST + GraphQL, meter-point
  lookup, consumption, rate series.
- `foxess/weather.py` — **Open-Meteo `global_tilted_irradiance` at your
  array's tilt and azimuth, with 21 days of history, and a calibration step
  that fits the array's real output against the inverter's measured PV
  yield.** A properly calibrated plane-of-array forecast, which is what export
  planning needs.
- `foxess/sun.py` — the solar geometry model, already validated against Home
  Assistant's `sun.sun`.

Two things need fixing before reuse: the Agile tariff fallback codes are wrong
for you (`…-A` instead of `…-H`, and `E-2R-` where the export code is
`E-1R-`), and there is no half-hourly PV forecast series yet — only the daily
figure. Both are small, and both are part of the port.

---

## 3. The money says

### 3.1 The value ladder

Every kWh in the battery has a value, and the values are not equal. At the
Flux peak band, for one kWh:

| Use | Pays | Note |
|---|---|---|
| Serve the house | **37.20p** | avoids the peak import |
| Dump to the grid | **30.16p** | the export peak |
| Hold to the overnight band | 11.06p | exported later |
| Sell at midday | 11.06p | the standard band |

**The house comes first.** Dumping is second. That ordering is the single most
important rule in the planner, and it is why the export peak is not
automatically the best use of the battery.

### 3.2 The three plays, under Flux

**Hold midday solar for the export peak: +19.10p/kWh.**
Solar arrives around midday and would otherwise be sold at 11.06p. Held until
16:00–19:00 it earns 30.16p. Every kWh you can shift into that band is worth
19.10p — and it needs no grid at all.

**Buy cheap, dump in the peak: +10.46p/kWh.**
Buy at 16.09p in the 02:00–05:00 band, sell 0.88 kWh at 30.16p: 26.54p in,
16.09p out. **Profitable** — but only if the cheap-band charge does not have
to serve the house overnight instead, and only if the battery still has the
headroom at 16:00 to discharge into the peak.

**Avoid the import peak: +37.20p per kWh not imported.**
The largest single number in the table, and the reason the reserve is set at
30 % rather than 0 %.

### 3.3 The same under Agile

| Use | Pays |
|---|---|
| Serve the house at the import peak | 66.00p |
| Dump to the grid at the best export slot | 36.09p |
| Hold to a later band | 16.25p – 36.09p |

Buy-cheap-and-dump on Agile is worth +0.60p/kWh on the single best export
slot of the sampled day, and **negative on the day average**. So the same
planner, reading the published rates, simply stops doing it — which is the
point of computing the spread per slot rather than hard-coding a rule.

### 3.4 Being paid to consume

Over the six months, **341 half hours had a negative import price**, the
cheapest at **−8.79p**. On those half hours Octopus pays the house to take
energy — and a battery that fills itself is paid for doing it.

This is the one thing Flux cannot do and the strongest argument for moving.
A kWh taken at −5p and used at the evening's 45p is worth **+50p**, and it
costs nothing to set up: the planner already buys at the lowest price of the
day, and on a negative day that is a *payment* rather than a cost.

It also changes what the cheap half hours are for. Normally the cheapest hours
are the ones you charge in. Sometimes they are the ones you charge in *and*
sell from, because the export price has gone to zero at the same time —
Octopus floors Agile Outgoing just above zero when the wholesale price is
negative. On those days **exporting is worth nothing**, and the right thing is
to keep the energy at home and use it against a dear import. The planner
finds this without a special case: an export price of zero makes exporting
worthless, and the objective stops paying for it.

### 3.5 Why the dump has to be gated on the forecast

The +19.10p play needs **surplus**: energy in the battery at 16:00 that the
house does not want and that will not be sold at midday. Whether there is
surplus depends on tomorrow's sun, which is a forecast, and the forecast is
wrong some of the time.

Three ways to be wrong:

- **The sun does not come.** No surplus, no dump. The battery is whatever the
  grid charged, and grid-charging to sell is only worth +10.46p — and it
  competes with keeping the battery for the evening.
- **The house uses more than expected.** The energy you were going to dump is
  needed at 19:00, and dumping it means importing at 37.20p to replace it.
  That turns +30.16p into −37.20p.
- **The sun comes but later than expected.** The surplus arrives at 15:55 and
  the export peak is over.

So the dump decision needs a forecast, a confidence in that forecast, and a
margin big enough to survive being wrong. The gate is in §4.5.

### 3.6 What this is worth

Roughly, for the trading band of 7.48 kWh (11.52 kWh × 65 %, between a 30 %
floor and a 95 % ceiling) and ~5 kW of inverter:

- **Flux, on the import side**, holding 5 kWh from the 16.09p band to the
  37.20p peak: 5 kWh × 88 % × 21.11p ≈ **93p/day**.
- **Flux, on the export side**, shifting 5 kWh of midday solar from 11.06p to
  30.16p: **95p/day**.
- **Agile**, same two: 5 × 0.88 × 23.76p ≈ 105p/day and a correspondingly
  higher peak to displace — and on some days 46.52p.

That is roughly £2 to £3 a day, or **£700–£1,100 a year** depending on
season and how much you export — against which Agile's +19.03p/kWh on the
unshifted import (about £145/yr of extra cost, £43 of it standing charge) has
to be weighed, offset by Agile export's +9.47p/kWh on every exported kWh.

**The net is close, and it depends on summer export volume that the meter's
6-day history cannot tell us.** So the software measures it: the planner runs
against the live tariff and, in a comparison mode, against any candidate, and
reports the difference. That is a feature, not a spreadsheet.

### 3.7 Two years of history

You have a Supabase database with two years of your own production and
consumption. That changes three things, and one of them is decisive.

**The load profile stops being learned.** The model in §4.6 starts from
nothing and takes a fortnight to be worth anything. With two years of
half-hourly consumption it starts with a profile that is already right — by
slot of day, by season, by weekday and weekend — and the learning only has to
track the *changes*: someone home more often, a heat pump, an electric car.

**The solar forecast gets a seasonal calibration.** The dashboard's
`calibrate()` fits one factor: how many kWh the array collects per kWh/m² of
irradiation. That is a compromise across a seasonal swing of about eight to
one — a December factor is not a June factor. With two years of production the
factor can be fitted **per month**, and the forecast becomes a measurement
rather than an assumption. That is the difference between a forecast you trust
and one you check.

**The whole thing can be backtested, and that is the decisive one.** Octopus
serves the rates for any past period — I pulled 180 days of half-hourly Agile
import and export prices for this analysis — and with two years of production
and consumption the planner can be run over 2025 and 2026 and asked what it
would have done. Its decisions can be compared against what actually happened:
the import, the export, the state of charge, and the bill.

That is the only way to know whether the strategy works before letting it near
the inverter. It is also the only way to settle the tariff question properly,
because the answer moves with the season: in the six months measured, Agile
and Flux are within 0.7p of each other on both sides, but November — the
month you are in — favours Flux at the bottom of the market and Agile at the
top, and the net depends on how much you shift and how much you export.

**How it is wired in.** Supabase's PostgREST API is plain HTTPS with a bearer
key, so the integration can read it with the standard library — no extra
dependency, no separate service. The history is an **optional** input: with a
URL and a key configured, the integration seeds its model from the history and
keeps a backtest; without one, it learns the house's level from the
inverter's own register, as described in §4.6. Nothing about the plan depends on it, and nothing is
written to the database.

---

## 4. The design

### 4.1 Shape

A **custom integration** — `foxess_agile` — in a **public** repository,
`github.com/gosdenj/foxess-agile`, installable from the Marketplace with no
container and no new stack.

```
┌──────────────────────────────────────────────────────────┐
│  Home Assistant                                          │
│                                                          │
│   foxess_agile (custom integration)                      │
│     ├─ config_flow   FoxESS key + SN, Octopus key +      │
│     │                account, array, reserve, mode        │
│     ├─ coordinator   polls FoxESS + Octopus + Open-Meteo │
│     ├─ learning      load profile, PV realisation, dump  │
│     │                outcome — persisted, updated daily  │
│     ├─ planner       rates + forecast + SoC → a plan     │
│     ├─ writer        plan → FoxESS groups → write + verify│
│     ├─ entities      sensors, switch, numbers, buttons    │
│     ├─ services      plan_now / apply / pause / restore   │
│     └─ lovelace      the card                            │
└───────────┬──────────────────────────┬───────────────────┘
            │                          │
   FoxESS Open API              Octopus REST + GraphQL
   (key + MD5 signature)       (key + Basic auth)
            │                          │
            └──────────┬───────────────┘
                       │
              Open-Meteo (free, no key)
              plane-of-array irradiance
```

The FoxESS, Octopus and solar clients are **ported** from `foxess-dashboard`
into `custom_components/foxess_agile/` (stdlib only, nothing to install), with
the Agile tariff codes corrected for region H and the tariff resolved from the
account rather than assumed. The Marketplace copies `custom_components/` only, so
the clients have to live inside it; the dashboard keeps its own copy.

### 4.2 What the coordinator polls, and how often

| Source | Call | Cadence | Why |
|---|---|---|---|
| FoxESS | `real/query` (SoC, pvPower, loadsPower, feedinPower, gridConsumptionPower, batChargePower, batDischargePower) | 5 min | the datalogger uploads every ~300 s, so faster is pointless |
| FoxESS | `scheduler/get` (v3) | 30 min | read-back verification |
| FoxESS | generation report | hourly | actual PV for the learning model |
| Octopus | rates for the active import + export tariff | hourly, plus on price change | prices change ~16:00 |
| Octopus | `smartMeterTelemetry` via GraphQL | 10 min | live import/export |
| Octopus | settled consumption | daily | the load profile |
| Open-Meteo | irradiance forecast | hourly, 7 days | the PV forecast |

**API budget: ~340 calls/day against a documented 1440/day ceiling.**

### 4.3 Rates: bands and slots

The rate series is **whatever the active tariff produces**, and the two shapes
are genuinely different:

- **Agile**: 48 rows a day, each 30 minutes, each with its own price.
- **Flux**: 5 rows a day — three bands, each covering many hours, plus the
  overnight band that straddles midnight.

The planner consumes a **half-hourly series** either way, so a banded series is
expanded into the half hours it covers. One representation, two tariffs.

**Flux's bands straddle midnight.** The 19:00–02:00 band ends on the next
calendar day, so the expansion has to be done against a local-midnight day
boundary and the day's slot list has to be built in local time — which is
Europe/London, the same clock the inverter's schedule uses.

**On a clock-change day there are 46 or 50 half hours, not 48.** The planner
works in local wall time and never assumes 48.

### 4.4 The planner

**Time base.** Europe/London local, aligned to the plant's `ianaTimezone` and
to Octopus's settlement clock. Slot boundaries line up exactly.

**Inputs per slot.**

- `p_i` import price, `e_i` export price (p/kWh, VAT inclusive) — **known**
- `load_i` house load (kWh) — **predicted**, §4.6
- `pv_i` PV generation (kWh) — **predicted**, §4.6
- `soc` now, `E` usable capacity (default 11.52 kWh, read from the inverter's
  `batteryDesignCapacity`), floor 30 %, ceiling 95 %
- `P_max` 5.0 kW → 2.5 kWh per slot

**Decisions per slot.** Grid import (kWh), grid export (kWh), and the resulting
SoC.

**Objective.** Minimise `Σ p_i·import_i − e_i·export_i` plus a degradation
charge per kWh cycled, subject to the floor, the ceiling, the inverter's power
limit, and never importing and exporting in the same slot.

**Method.** Dynamic programming over a discretised SoC grid — 1 % steps, about
65 states × 48 slots ≈ 3,100 cells. It is nothing to compute, it is
deterministic, it has no solver dependency, and it is **exactly testable**: a
known price curve has a known optimum and a test can assert it. A greedy
heuristic cannot make that promise, and a greedy heuristic is where this kind
of code usually goes wrong.

The DP handles the two couplings that make greedy wrong: it will not buy
energy it cannot use, and it will not export energy a later, better slot would
pay more for.

**The value ladder is enforced by the objective, not by a rule.** Because the
DP is told the true import and export prices, "serve the house" beats "dump to
the grid" automatically — 37.20p avoided import beats 30.16p earned — because
the DP prices every kWh by where it ends up. No special case for Flux.

**Grid-charging for export** falls out of the same objective: a kWh bought at
16.09p and sold at 30.16p is worth +10.46p, so the DP buys it; the same kWh
bought at 31.16p and sold at 36.09p is worth +0.60p, which the degradation
charge may or may not survive, and the DP mostly does not buy it. The rule is
not written down anywhere; it is the objective.

**Output per slot:** `mode` (HOLD / CHARGE / DISCHARGE), `charge_kw`,
`discharge_kw`, `import_limit_kw`, `export_limit_kw`.

**Mapping a plan to FoxESS groups.**

| Plan | FoxESS group |
|---|---|
| CHARGE | `workMode: ForceCharge`, `fdPwr: charge_kw×1000`, `fdSoc`: target, `maxSoc`: target, `importLimit`, `exportLimit` |
| DISCHARGE | `workMode: ForceDischarge`, `fdPwr: discharge_kw×1000`, `fdSoc`: floor to discharge down to, `exportLimit` |
| HOLD | `workMode: SelfUse`, `importLimit`, `exportLimit` |

`minSocOnGrid` is the reserve (30 %) in every group, which is how the outage
floor is enforced. `pvLimit` is the array's rating, so the inverter is never
asked for more than the roof can deliver.

### 4.5 The solar gate — when to dump, and when not

The planner proposes a dump; the gate decides whether to believe it. This is a
separate step because it is where the forecast error gets cashed out.

**The dump candidate** is the energy in the battery that is surplus to the
house's needs during the export window and will not be wanted later.

**The margin** of dumping one kWh now:

```
margin = (e_now − e_later) × η          what the grid pays now vs later
       − degradation                       cost of cycling it
       − avoided_import_credit            what keeping it for the house was worth
       − refill_cost                       what it costs to get the energy back
```

Under Flux at the peak band: `(30.16 − 11.06) × 0.88 = 16.80p`, against
`avoided_import_credit` of `37.20p` when the house still needs it — so the
dump only wins where the house does not.

**The gate has four conditions, all of which must hold.**

1. **The margin is positive.** Computed per slot from the live rates.
2. **There is surplus.** The forecast surplus at the window, corrected by the
   learned realisation factor, is positive and larger than the battery's
   minimum useful level.
3. **The forecast is trusted.** The recent spread of the realisation factor is
   small, and the per-slot forecast bias for that time of day is not strongly
   negative — that is, the forecast has not repeatedly over-promised at that
   hour.
4. **The house will not want it.** The predicted load across the export window
   and the hours after it is covered by the battery without this energy.

**If the forecast is not favourable**, condition 2 or 3 fails and the plan
falls back to the one that would have been made if the forecast had promised
no sun at all. That plan sells only what does not rest on the weather —
energy already in the battery, or bought in the 02:00–05:00 band — and keeps
the rest. On Flux the evening peak is the whole trade, so cancelling it
because the sky was overcast would throw away an arbitrage the weather has
no part in; the fallback is what stops that happening, and it is a whole
plan rather than a set of patched slots, so its totals, its state of charge
and the targets written to the inverter all agree with each other.

The fallback is used only when it does not export more than the plan it
replaces, so a veto can never put more into the grid than the forecast was
trusted to. When it would, or when there is no fallback, every slot that was
sending battery energy to the grid is turned into a slot that keeps it.

That is the whole of "only when the solar forecast is favourable": the dump is
the bonus play, the evening is the dependable one, and the gate decides how
much of each is on.

### 4.6 The learning model

**Prices are published. Load and sunlight are not.** The learning model exists
to supply the second kind, and to correct the first kind's assumptions about
the second.

Four learned quantities, all exponentially weighted, all persisted in the
integration's storage so they survive restarts:

**A. The load profile** `load_hat[slot]` — an EWMA of the observed half-hourly
consumption at that slot-of-day.

```
load_hat[s] ← load_hat[s] + α_L × (observed[s] − load_hat[s])
```

α_L = 0.15. **Robustness:** an observation more than three times the profile
is treated as an outlier — someone ran the oven — and folded in with a much
smaller α, so one shower does not become the new normal for that slot.

> **The observation is the house's own consumption, and nothing else.**
> It comes from the inverter's hourly register (`loads`), which measures what
> the house used in each hour of the day. It does **not** come from the
> meter's import readings, and this is worth being precise about, because the
> two look interchangeable and are not.
>
> The meter's import series says what came **off the grid**. When the
> battery is charging from the grid that is the battery, not the house; when
> the sun and the battery are serving the house the meter says nothing at
> all. Measured on this house over 21 days in November 2026, the meter's
> import is 2.29 kWh in the half hour at 03:30 — the inverter's own
> overnight charging window — and 0.01 kWh at 19:00, when the house is at
> its busiest. The real consumption at 19:00 is 0.57 kWh. The import series
> is a picture of the inverter's charging schedule, not of the house.
>
> Feeding that to the planner does not merely make the forecast less
> accurate; it makes the plan wrong. Measured against the house's real
> consumption over those 21 days, the forecast from the meter's shape was
> out by 0.44 kWh a half hour on average and by 2.87 kWh at worst; the
> forecast from the inverter's register was out by 0.16 kWh on average and
> 1.35 kWh at worst. Worse, playing both plans back against the real house,
> the plan made from the meter's shape left the house without power in 73
> half hours, on 17 of the 21 days, because the windows it chose assumed the
> house needed nothing in the evening. The plan made from the inverter's
> register served the house every day.
>
> The inverter's hourly report is kept for about five weeks, so the profile
> is learned a day at a time as the days go by, and the datalogger's
> retention is not a limit on it.

> **A model that learned its shape the old way starts again.** The profile
> used to come from the meter's import readings, and a model carrying that
> shape is not a model of this house. It is thrown away rather than allowed
> to decay into the right one — decay at α_L = 0.15 takes a fortnight, and
> every one of those days would be planned on a picture of the inverter's
> charging schedule. The dry run is only a week long, so there is no room
> for that. It starts again **filled in**: the fourteen days of hourly
> detail the inverter still keeps are folded in at once, which takes about
> two seconds and leaves the profile settled from the first hour of the
> dry run.

**A2. The monthly level** `monthly[MM]` — the house's typical use on an
ordinary day of each calendar month, in kWh.

This is the seasonal half of the forecast, and it cannot come from a recent
week: a January and an August are different, and only a season of history
knows it. It is read from the house's own two-year record — the `loads`
register, mirrored into Supabase — with each calendar month averaged over
the years it appears in. The inverter's own daily register supplies the same
figure for any month the history has not reached, so the level is known even
without a history.

The profile and the level are in the same units — kilowatt hours of the
house's own use — and the forecast is their product:

```
load[s] ← load_hat[s] × (monthly[month] / Σ load_hat) × scale
```

so the day's total comes to the month's typical daily total, and the shape
says how it is spread across the day.

**B. The daily scale** `scale` — how much the household's total usage has moved
since the level was learned, as a ratio. Computed each day from the
inverter's daily register against the month's level:

```
scale ← scale + α_S × (day_total / month_level − scale)
```

α_S = 0.2. This is what catches *someone is home more often*, a heat pump
coming on, an EV arriving. Without it the profile is a set of averages and a
change of habit is invisible for weeks.

Both numbers are in kilowatt hours of the house's own use. The daily register
is the better total — the hourly report rounds each hour to a tenth of a
kilowatt hour and adds up to about 1.5 kWh a day below it — so the register
provides the day's total and the hourly report provides the shape.

**C. PV realisation and per-slot bias** — how much of the forecast actually
materialises, and where it is systematically wrong.

```
realisation ← realisation + α_R × (actual_pv / forecast_pv − realisation)
pv_bias[s]  ← pv_bias[s] + α_B × (actual_pv[s] − forecast_pv[s])
```

α_R = 0.25, α_B = 0.15. The daily factor catches "the forecast is 20 % high
this week"; the per-slot bias catches "15:00 is reliably cloudier than the
forecast says". Together they are the confidence in §4.5 condition 3.

**D. The dump outcome** `dump_score` — whether past dumps actually paid.

After each export window closes, the realised outcome is compared with what
the plan predicted:

```
paid = (realised_export_rate − counterfactual_rate) × dumped_kWh − degradation
dump_score ← dump_score + α_D × (normalised(paid) − dump_score)
```

α_D = 0.2. A positive score makes the gate more willing; a negative one makes
it more cautious. This is the mechanism that stops the planner from repeating a
mistake: if the sun has not come and the dumps have been landing badly, it
stops dumping.

**Cold start.** With no data, the model falls back to the month's level
spread evenly across the day, and the uncalibrated PV forecast. It says so —
the card shows "learning from N days of data", and diagnostics reports the
sample counts. The profile fills in within a day or two, because the
inverter's hourly register always has the day before; only the *shape* takes
a fortnight to settle.

**Everything is deterministic and inspectable.** These are four coefficients
and four arrays with explicit update rules, so a test can assert what happens
after a week of over-forecast days. No model server, no training, no
dependencies. That matters more here than sophistication: it can be wrong
visibly.

### 4.7 The writer, and the group budget

1. **Read** the current schedule from `/op/v3/device/scheduler/get` (v3 returns
   the declared ranges and the limits; v1 returns flat fields; v0 returns
   `null` for app-set schedules — all three handled).
2. **Sanitise** it: drop `workMode: Invalid` placeholders, strip fields the
   write rejects, clamp `fdSoc ≥ 10`, clamp `minSocOnGrid ≤ fdSoc`, and keep
   any `Backup` group unless the user explicitly asked for it to go — their
   outage protection is not ours to overwrite.
3. **Merge** the plan into the group budget.
4. **Validate** every invariant the API enforces.
5. **Write** with `/op/v3/device/scheduler/enable`, which is the endpoint that
   takes `extraParam` where `importLimit` and `exportLimit` live.
6. **Read back and compare.** The write is not trusted until the read-back
   matches. A write that returns `errno: 0` and does not take effect is a
   failure, and the plan says so.

**The group budget** is a setting, discovered by test 1.

- **≥ 48 groups accepted**: one group per slot, written once a day when the
  prices publish, and re-written only if the plan changes materially.
- **8 groups accepted**: the 48-slot plan is *merged* into 8 windows —
  adjacent slots with the same mode and the same limits merge into one, where
  they differ the window is split at the boundary, and if there are still too
  many the plan is coarsened by keeping the windows with the largest economic
  effect and filling the rest with a safe HOLD.

**Flux is the easy case and is worth saying so**: a Flux day has four bands, so
the plan needs about four groups and the budget never binds. The group-limit
problem is an Agile problem.

**A note on the dump under a budget.** Dumping needs a `ForceDischarge` group
in the export window. Under Flux that window is one band, so it is one group
of the four. Under Agile the export peak moves daily and the window has to be
recomputed each day — which is what the budget has to leave room for.

### 4.8 Safety

This writes to a live battery that is also someone's outage protection.

**Modes, in order.**

| Mode | Behaviour |
|---|---|
| `suggest` | plans are computed and shown; **nothing is written** |
| `dry_run` | every plan that would be written is computed, logged and compared against what is actually on the inverter — but nothing is written. **Starts here** |
| `auto` | the plan is written, after the dry run has run its seven days |

`dry_run` promotes itself to `auto` after the configured number of days, **but
only if** the dry run was clean — no failed writes, no unmatched read-backs,
no plan that wanted to go below the reserve, and a dump score that did not
collapse. If the dry run was messy it stays in `dry_run` and says why. It
never promotes itself silently.

**Other guards.**

- **Backup.** Before every write, the current schedule is saved — to a
  `Restore backup` button, and to a dated file in the integration's storage.
- **Kill switch.** A `pause` switch stops all writes immediately, from the
  card or by automation. In `pause` the integration does not write and does
  not promote itself out of `dry_run`.
- **Fail-safe on error.** If the planner raises, the write fails, or the
  read-back does not match, the integration writes nothing and leaves the
  inverter alone. It does not clear the schedule and it does not write a
  half-formed plan.
- **The reserve is never negotiable.** `minSocOnGrid` is the reserve in every
  group. The planner cannot plan below it and the writer clamps it. An outage
  leaves the house 30 % of 11.52 kWh — about 3.5 kWh, some five hours at your
  average load. **The cost, measured:** your inverter's own floor is 10 %,
  about 1.15 kWh, and raising it to 30 % withholds about 2.3 kWh a day from
  the peak shaving. Run over 21 real November days with the house's own load
  and the prices as Octopus published them, the reserve costs **72.5p a day**
  — 240.8p a day at 10 %, 313.3p a day at 30 % — or about **£265 over a
  winter**. What it buys is 3.5 kWh of cover in an outage instead of 1.15 kWh:
  five hours at your average load rather than one and a half.

  Two things that measurement settled, and that the earlier estimate had
  wrong:

  - **The reserve does not cost you the evening peak.** The planner buys at
    02:00–05:00, where Flux pays 16.09p, and covers 16:00–19:00 — the
    37.20p band — from the battery. The grid supplied nothing in the peak in
    every reserve from 0 % to 40 %. The old worry, that a 30 % reserve leaves
    the battery empty by 15:00 and misses the peak, was a fault in the model,
    not a fact about the reserve.
  - **The planner beats the house's own rule by a wide margin.** The rule you
    have been running by hand — top up 10:00–12:00 to 50 %, 14:00–16:00 to
    80 %, cover 16:00–19:00 — costs **433.7p a day** on the same data and the
    same 10 % floor. The planner costs **240.8p**. The difference is 193p a
    day: the rule buys at 26.65p in the middle of the day and never at
    16.09p in the small hours, and it leaves the export peak money on the
    table.

  The reserve is a setting, so it can be changed and measured — but it is not
  changed without saying so.

- **The inverter's own `Backup` group is preserved.**
- **Manual changes are noticed.** If someone edits the schedule in the FoxESS
  app, the read-back differs from what we wrote; the integration backs off and
  says so rather than fighting the app for control.

### 4.9 The card

```
┌──────────────────────────────────────────────────────┐
│  FoxESS · Flux          [suggest|dry-run|auto]  ⏻    │
│  Now  14:32   import 26.65p   export 11.06p         │
│  Battery 63% ▓▓▓▓▓▓░░░░░░░   3.5 kWh in reserve     │
├──────────────────────────────────────────────────────┤
│  Bands today                      ▓ today  ▒ tomorrow│
│   02 ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│   05 ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│   16 ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓ │ ← export peak
│   19 ░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░ │
│      ░ hold   ▓ charge   █ discharge   bar = price  │
├──────────────────────────────────────────────────────┤
│  Dump?  Yes — 4.2 kWh into the 16:00 peak (30.16p)  │
│        forecast: 12.1 kWh surplus, 88% confidence   │
│  Plan  ·  Today £−1.84 (vs no battery)  ·  Tomorrow  │
│  [Plan now]  [Apply]  [Pause]  [Restore backup]      │
└──────────────────────────────────────────────────────┘
```

- Under Flux the band structure is drawn as bands; under Agile as 48 slots.
- The card shows the **dump decision and its reasoning** — how much, at what
  rate, and how confident the forecast is — because that is the decision
  worth a human's eye.
- Today's and tomorrow's estimated saving against a no-battery baseline.
- **Apply is enabled only in `dry_run` or `auto`**, and is the only way to
  write outside `auto`.

### 4.10 Entities and services

| Entity | Type | Notes |
|---|---|---|
| `sensor.foxess_agile_current_import_rate` | sensor | p/kWh |
| `sensor.foxess_agile_current_export_rate` | sensor | p/kWh |
| `sensor.foxess_agile_next_action` | sensor | text, with a timestamp |
| `sensor.foxess_agile_dump_decision` | sensor | dump / no dump, with the reason |
| `sensor.foxess_agile_dump_confidence` | sensor | 0–1 |
| `sensor.foxess_agile_planned_import_cost` | sensor | £ today |
| `sensor.foxess_agile_planned_export_revenue` | sensor | £ today |
| `sensor.foxess_agile_estimated_saving` | sensor | £ vs a no-battery baseline |
| `sensor.foxess_agile_battery_soc` | sensor | % |
| `sensor.foxess_agile_reserve_soc` | sensor | % |
| `sensor.foxess_agile_pv_forecast_today` | sensor | kWh |
| `sensor.foxess_agile_pv_realisation` | sensor | actual ÷ forecast |
| `sensor.foxess_agile_plan_state` | sensor | `suggest` / `dry-run` / `auto` / `paused` / `error` |
| `sensor.foxess_agile_active_tariff` | sensor | the tariff codes read from the account |
| `sensor.foxess_agile_tariff_comparison` | sensor | £/year difference, current vs candidate |
| `switch.foxess_agile_auto` | switch | the kill switch / mode toggle |
| `button.foxess_agile_plan_now` | button | compute a plan |
| `button.foxess_agile_apply` | button | write it |
| `button.foxess_agile_restore_backup` | button | put the old schedule back |

Services: `plan_now`, `apply_plan`, `pause`, `resume`, `restore_backup`,
`set_mode`.

### 4.11 The public repository, the Marketplace and the setup interfaces

Because the repository is public and installable, everything a user needs has
to be reachable through Home Assistant rather than through a config file.

**Where it is installed from.** Home Assistant 2026.11 brought HACS into core
as the **Marketplace** (HACS was donated to the Open Home Foundation, and
`Settings → Marketplace` is now the way community integrations are installed).
The catalogue is still `hacs/default`, the metadata is still `hacs.json`, and
the HACS validation action still does the checking — so the repository needs
no change to be installable. What changes is the *path* a user takes:

| Home Assistant | Where the repository is added |
|---|---|
| 2026.11 and later | **Settings → Marketplace → Add from link**, then **Install**. The setup opens straight away; there is nothing to restart. |
| 2026.10 and earlier | HACS as a custom integration: **⋮ → Custom repositories**, category **Integration**, then **Install** and a restart. |

The README carries both, and the installation section is wrapped in
`ha-marketplace:exclude-start` / `exclude-end` markers so the Marketplace's
own page of the repository shows an install button rather than a set of
instructions that are in its way. The markers are ignored by Home Assistant
before 2026.12, which shows the whole README, so they are safe to add now.

Two things the Marketplace checks that HACS did not, and that this repository
had to answer for:

- **Files in the right place.** The Marketplace installs the *first* folder
  under `custom_components/` and nothing else, so the Lovelace card in
  `lovelace/` is simply not installed as part of the integration. It is not
  refused — it is ignored. See §4.12 for what that means for the card.
- **A loadable manifest.** `manifest.json` needs a `domain` of lowercase
  letters, numbers, underscores and hyphens — `foxess_agile` — and a `version`
  the loader accepts.

The Marketplace also checks a minimum Home Assistant version, read from
`hacs.json`. Ours is `2024.10.0`, which is what the integration actually
needs; the Marketplace is the newer thing, not the integration.

**`manifest.json`** — `domain: foxess_agile`, `config_flow: true`,
`requirements: []` (standard library only — nothing to pip-install at
start-up), `iot_class: cloud_polling`, `issue_tracker` pointing at the repo,
and `categories: ["energy.solar_batteries", "energy.energy_prices"]`, which
is what the integration is for and where a person would look for it.

**`config_flow.py`** — the setup, in three steps:

1. **FoxESS.** The API key, the device serial number and the region domain.
   The flow calls `plant/list` and `device/list` with the key and, if the
   serial is blank, offers the inverters it finds as a dropdown. It reports
   the model, the battery capacity and the timezone it read.
2. **Octopus.** The API key and the account number. The flow calls the
   account, reads the **active tariff codes on both sides** and the meter
   points, and shows what it found — including whether the tariff is banded
   or half-hourly, because that changes what the planner can do.
3. **House and behaviour.** The array size (defaulting to what the dashboard
   knows: 5.53 kWp, tilt 35°, azimuth 45°), the reserve (default 30 %), the
   inverter's rated power (default from the device detail), and the mode
   (default `dry_run`).

Credentials go into the config entry, which Home Assistant stores encrypted;
nothing is written to the repository and nothing is printed to the log.

**`diagnostics.py`** — a download button that dumps the last plan, the current
scheduler state, the rate series, the learning model's coefficients and
sample counts, and the last few errors — with the API keys, account number
and MPANs redacted.

**`translations/en.json` and `strings.json`** — the flow, the entities and the
services, so a non-English install is not left with English labels.

**`services.yaml`** — the service definitions with their fields and selectors.

**The Lovelace card** — a JavaScript file in the repository, installed by
copying it into `www/`, referenced from the README with the YAML snippet that
adds it to a dashboard. The card reads the integration's entities and the
plan, and needs no extra plumbing. §4.12 is about whether it should stay
like that.

**CI** — a GitHub Actions workflow that runs the tests on every push and runs
the HACS validation action, so the repository cannot drift out of shape
without the build going red.

**`hacs.json`** — the metadata: the name, the minimum Home Assistant version,
and that the content is not in the root of the repository.

### 4.12 The card, and the catalogue

Two questions the Marketplace raises that HACS did not. Both were answered on
28 November 2026.

**Should the card have its own repository?** The Marketplace installs a
dashboard card properly: it downloads the JavaScript file to
`www/community/<repository name>/` and **adds it as a dashboard resource**
itself, with a version in the URL so browsers pick up the new file. That is
the whole of the card's installation, and the user adds
`type: custom:foxess-agile-card` to a dashboard and nothing else.

It only does that for a repository of the **dashboard** type, and a repository
holds one item of one type — so the card and the integration cannot both be
installed from one repository.

**The card stays where it is.** It is copied into `config/www/` by hand and
registered in `configuration.yaml`, which works on every version of Home
Assistant, including the ones before the Marketplace existed. The cost is one
manual step and two repositories to publish instead of one, with the card's
version to keep in step with the integration's. The card's smoke test also
lives beside the card, which is where it belongs. The manual step is
documented in the README.

**Should the integration be in the catalogue?** The catalogue is still
`hacs/default`, and it is how an integration is found without a link. The
review wants more than the HACS action does: a **brand icon**, the
**hassfest** action passing as well, and a pull request against
`hacs/default` — which the HACS team says takes **months** to review.

**Not for now.** The repository is installed from a link, which works, and the
link reaches everybody who follows it. The two prerequisites — the brand icon
and hassfest — are known and cheap, and can be done when the catalogue is
wanted.

### 4.13 The mockups, and three defects they found

The card had never been drawn. It had a smoke test, and the smoke test checks
the card's **logic** — that it reads the right entities, escapes what it is
given, and calls the right services — but a stub DOM has no CSS engine, so
nothing in it could say whether the card *looked* right.

So the card is now drawn for real. `tools/mockup.py` runs the integration's own
coordinator against the live inverter and the live Octopus account in
**dry-run** mode, puts the coordinator's data through the integration's own
sensors exactly as Home Assistant does, loads the card's own JavaScript into
a page that looks like Home Assistant, and draws it with a headless browser.
The pictures are in `docs/MOCKUPS.md`.

Three defects came out of it, and the first two would have made the
integration unusable on the house:

**`PV_REPORT_INTERVAL` and `HISTORY_DAYS` were never imported.** They are
defined in `const.py` and used in `coordinator.py`, but the `from .const
import (...)` list did not include them. Python does not look a name up when
a module is loaded — it looks it up when the name is *used* — so the
coordinator imported perfectly and passed every test. The first poll reached
the name only on its second half (`self._pv_report_at is None or ...`
short-circuits on the first cycle), and the first poll was fine. **Every
poll after that failed**, with `name 'PV_REPORT_INTERVAL' is not defined`,
and the cycle's blanket `except` turned that into `state: error` and an
empty plan. `HISTORY_DAYS` was the same mistake, and it is only reached when
a history is configured — which this house has.

**`PV_REPORT_INTERVAL` is in seconds and was compared with a `timedelta`.**
`now - self._pv_report_at > PV_REPORT_INTERVAL` raised `TypeError: '>' not
supported between instances of 'datetime.timedelta' and 'int'` on the second
poll. The constant is a number of seconds, like the other cadences in
`const.py`, so the comparison has to build the `timedelta` itself.

**The card's stylesheet used `:host`.** The card has no shadow root — it
sets its own `innerHTML` — so a `:host` rule matches nothing at all, and
every colour the card defined was undefined. The bars had no colour, the
battery bar had no fill, the buttons had no border and the mode chip had no
background. The card looked as though it had been drawn but not filled in.
The colours are now set on the element itself.

Two more were found by looking at the pictures rather than the code: the
marker that says "this half hour is running now" was drawn over the time
label and struck through it, and on a half-hourly tariff the row of prices
under the bars overlapped into a smear.

**The repository has no linter**, so `tools/check_names.py` is one: it walks
the syntax tree and reports every name a module reads but never binds. It
found the two missing imports, and `tests/test_names.py` runs it over the
integration so they cannot come back.

### 4.14 The savings, and a correction to the backtest

The card showed what the plan was worth, and nothing that added up. There was
no running total, no week, no month, no year - and there could not be, because
the integration had no counter to count.

**The baseline was wrong.** This came first, because the saving is measured
against it. The baseline is the house with no battery: the roof still makes
what it makes, the house serves its own use from the sun, buys the shortfall
at the import rate and sells what is left over at the export rate. The shipped
`baseline_p` charged the import rate for the whole of the house's
consumption *and* credited the sun's surplus at the export rate - so a house
whose roof covered part of its use was charged twice over for that part: once
as import it never bought, and once as export it never sold.

Measured on the real house over 21 days, the shipped baseline put the saving
at **3,337p** where the corrected one puts it at **1,761p** - **75p a day,
£274 a year**, overstating the saving by nearly half. The planner's own
`step` function has always used the right convention, so the baseline was the
odd one out: it was not measuring the same house the planner was planning
for. The baseline now lives in `savings.py` and the backtest uses it, so the
number the card shows and the number the backtest publishes are the same
number and cannot drift apart. **Every figure in `docs/BACKTEST.md` that
depends on the baseline is affected.**

**Two savings, and they are not the same thing.**

*Realised* is what the battery actually earned. It is the difference between
two bills for the same day - what the house would have paid with no battery,
and what it actually paid - measured over the same hours, at the same prices,
and both including the sun the house made and sold. The house's own use and
the sun's yield come from the inverter's hourly register, what came off the
grid and what went back to it come from the meter's own readings, and the
prices come from Octopus as they were published. It settles a day or two
later, because the meter's readings arrive late, and **it can be negative**: a
battery that filled at the wrong price and emptied at a worse one lost money
that day.

*Projected* is what the plan on screen is worth against doing nothing. It
uses the forecast rather than the meter's readings, so it is available at
once, and it moves as the plan moves. It was previously reported as the
negative of the plan's own cost, which is not the same thing at all: a plan
that earns money is not the same as a plan that beats doing nothing, and the
sensor was documented as the second while doing the first. It now measures
the second, as documented.

**A day is only settled when two measurements agree.** The inverter's own
daily register and the meter's readings are two measurements of the same
grid, and the inverter's hourly report is a third; when they disagree the day
is left alone, because a saving worked out from figures that do not agree is
worse than no saving at all. Only the hours that can be measured are used - an
hour with no price, or with no reading, is left out of both sides rather than
counted as a zero - and a day with fewer than twenty measurable hours is not
settled at all.

**The meter only publishes six days of readings on its latest page**, and the
page carries no link to what came before it. The client was reading that page
and stopping, so the history was six days long. It now asks a week at a time,
which reaches back as far as the inverter's hourly register goes - about five
weeks.

**The running total is a `total`, not a `total_increasing`.** It goes up and
down, because a losing day is a losing day, and a counter that cannot go down
is a counter that is not telling the truth. Home Assistant's statistics graph
card plots it either way: `stat_types: [sum]` for the running line and
`stat_types: [change]` for a bar for each day, with the card's own period
selector giving the week, the month and the year.

**What it is worth so far.** Measured on the real house over the twenty-nine
days the meter's readings reach back to, the schedule that is on the inverter
now - FoxESS's own, not the planner's - earned **£6.65**, about **23p a day**.
The planner's own plan is worth several times that over the same days, which
is the difference the integration is for.

---

### 4.15 The peak

**The house should not take anything from the grid while the price is at its
worst.** On Flux that is 16:00 to 19:00, at 37.20p against 16.09p in the small
hours - and it is the same band every day of the year, because Flux's bands do
not move. Agile's do: its dearest hour is wherever the market put it.

The planner already arrives there on its own. A kilowatt hour kept for the
house is worth the import rate it avoids, so a kilowatt hour bought at 16.09p
and held until 16:00 is worth 21p, and the dynamic program buys it. That is
the whole of §4.4's rule, applied to this case.

**But an emergent property is not a guarantee, and this one has to hold all
year.** So it was measured, over 210 real days on Flux, with the house's own
load and the sun's own shape, and the forecast deliberately wrong:

| | Days the peak was kept clear, before | after |
|---|---:|---:|
| A perfect forecast | 210 of 210 | 210 of 210 |
| The sun forecast 15 % high | 210 of 210 | 210 of 210 |
| The sun forecast 15 % low | **208 of 210** | **210 of 210** |
| The sun forecast 30 % high | **209 of 210** | **210 of 210** |
| The sun forecast 30 % low | 210 of 210 | 210 of 210 |
| The load forecast 15 % low | **207 of 210** | **210 of 210** |
| Both 30 % wrong, the same way | 210 of 210 | 210 of 210 |
| The battery starting flat at the reserve every morning | 210 of 210 | 210 of 210 |

Before the constraint, the worst case was three days in 210 where the plan
imported at the peak - and it imported a *little*, 0.03 kWh over the whole
period, which is how the gap was found: an import of nothing is still an
import.

**So the peak is now a constraint.** `tariffs.peak_band` finds the most
expensive period from the published prices - the dearest three hours on the
clock, which on Flux is exactly 16:00 to 19:00 - and the planner refuses any
action that would take anything from the grid in those half hours. It buys
ahead of them instead, which is the point: the plan has to commit to covering
the peak rather than hope the sun will cover it.

Four things about it that are deliberate:

- **The band is found, not written down.** It follows the tariff if Octopus
  changes it, and it works on Agile, where the peak moves with the market.
  A band of flat prices is not a peak, and is not treated as one.
- **The battery has to arrive with something to spare.** The state of charge
  is worked out in steps of a hundredth of a kilowatt hour, so a plan that
  covers the load exactly can still come up a whisker short when it is
  played out. A protected slot therefore needs the load covered *and*
  50 watt-hours in hand. That was the last of the gap: without it, 31 October
  2026 still bought 13 watt-hours at the peak.
- **The constraint is dropped when it cannot be met.** The battery has 7.49 kWh
  above the 30 % floor. If the house needs more than that during the peak, the
  grid has to make up the difference - a house without power is worse than a
  dear one - and the plan says the peak was not kept.
- **It is a constraint on the plan, not a promise about the world.** A forecast
  that is wrong about the *load* cannot be rescued by a constraint on the
  planner, because the planner does not know how wrong it is. What the
  constraint does is stop the plan from *choosing* to import at the peak
  because it expects the sun to fill the gap later.

The card shows the peak, what it costs, and whether the grid was kept out of
it; `sensor.foxess_agile_peak` carries the same thing. And
`tools/check_peak.py` runs the check over any period, with the forecast
deliberately wrong:

```bash
python3 tools/check_peak.py --days 210 --pv-error -0.15
```

---

## 5. Build order

1. **The probe.** A script that reads the device's capabilities, the account's
   tariffs and the meter's data, and prints what it found. The evidence above
   came from exactly this kind of script, and it is what the diagnostics page
   shows.
2. **The five tests** in §6. These decide the design, so they come before the
   design is finished.
3. **The clients** — FoxESS, Octopus, solar — ported and corrected.
4. **The planner** as a pure function: `(rates, forecast, state) → plan`. No
   I/O. Tested against known price curves with known answers.
5. **The learning model** as a pure function too: `(observations, state) →
   state`. Tested by feeding it a week of data and asserting what it learns.
6. **The writer**: validate, write, read back, restore.
7. **The card**, showing the plan and the dump decision. Still nothing written.
8. **`dry_run`**, live for seven days.
9. **`auto`**, when the dry run has been clean.
10. **The tariff comparison**, once there is a season of data behind it.

---

## 6. The five tests

Each answers something the plan depends on and cannot assume. They run
against the live inverter, in order, with a restore between them, and each is
**semantically neutral** — every test writes a schedule that *behaves the same
as what is already there*, so a test that goes wrong leaves the inverter doing
exactly what it was doing before.

**They are written and ready: `tools/live_test.py`.** It does nothing without
a test number and `--yes`, so it cannot be run by accident:

```bash
python3 tools/live_test.py --test 1        # shows the schedule, writes nothing
python3 tools/live_test.py --test 1 --yes  # writes, then restores
python3 tools/live_test.py --restore        # put the backed-up schedule back
```

The schedule is copied to `tools/live_test_backup.json` before anything is
written, so it can be put back by hand if a test goes wrong.

**They have not been run.** The decision was to leave the integration
read-only for now and let the dry run go first; the five questions stay open
until then, and the writer is written to be safe without the answers.

**Test 1 — how many groups does it take?**
Split one existing window into two halves and write it: `12:00–13:00` becomes
`12:00–12:30` and `12:30–13:00`. Same behaviour, one more group. Keep going:
6, 8, 12, 16, 24, 48. Find where the write is refused and stop. Restore the
original four afterwards. *Decides:* `group_budget`.

*Evidence so far:* the device declares **96** on the v3 read, which is the
endpoint the software writes to; the v0 and v1 reads return eight groups
because they include four disabled placeholders. The plan now uses the
device's declared limit, so nothing is folded away. What the *write* accepts
is still worth finding out.

**Test 2 — are overlapping groups allowed?**
The app's own schedule has a full-day `SelfUse` group overlapping three
`ForceCharge` groups, and the third-party documentation says overlaps are
rejected with `errno 42023`. Write the current schedule back unchanged, then
write it with one window split in two, so the catch-all overlaps two groups
instead of one. *Decides:* whether the budget can be spent on a catch-all plus
specific windows.

*Evidence so far, from reading the device and not writing to it:* the
inverter is **running** those overlapping groups, so the device accepts them
at least when the app puts them there. The writer therefore refuses
overlaps for a plan — where two windows disagreeing about the same moment is
a contradiction — but allows them for a restore, because a restore that
refused to put back what was there would not be a safety net. The test is
still worth running, because "the app can write it" and "the API can write
it" may not be the same thing.

**Test 3 — is the window end inclusive or exclusive?**
The app writes `endMinute: 0` for some windows and `endMinute: 59` for others,
so the convention is ambiguous. Write `14:00–14:30` and `14:30–15:00` and
watch which half hour the inverter actually acts in. *Decides:* the minute
convention for every group we write. Getting this wrong means the battery
charges half an hour late — expensive and invisible.

**Test 4 — does `exportLimit: 0` mean "do not export"?**
Set `exportLimit: 0` on a window with spare solar and watch the export meter.
The alternative reading — that 0 means "no limit" — would be a disastrous and
completely silent failure, so it is worth testing explicitly rather than
inferring from the declared range.

**Test 5 — do `importLimit` and `exportLimit` apply in `SelfUse`?**
The limits are the whole export-control mechanism, and `SelfUse` is the mode
that does the holding. Set a limit in a `SelfUse` window and confirm the
inverter honours it.

Each test records its result in `NOTES.md`, and each one has a restore step.

---

## 7. Open questions

**The tariff is the big one, and the backtest has answered it.** You are on
Flux today and want Agile. Run over 210 real days with the prices as they
were published, the planner saves **£255.38** under Flux against **£198.57**
under Agile - and once the standing charges are counted, which are not the
same on the two tariffs (Flux's import standing charge is 47.47p a day,
Agile's is 59.26p), the house would be **£51.01 in credit** under Flux and
**would pay £183.91** under Agile.

*Those figures predate a correction to the planner's discharge arithmetic and
have not been re-measured; see the note at the top of `docs/BACKTEST.md`. The
conclusion they support - that Flux is the better tariff - rests on the
prices, which have not changed, but the amounts need measuring again.*

The reason is the export peak. Flux pays **30.16p** between 16:00 and 19:00
against an import of **16.09p** in the small hours, so a battery that buys
overnight and sells in the evening makes about 11p a kWh net. Agile's export
tracks the wholesale market and is usually below its own import rate at the
same hour, so the same trade does not pay there.

**So: stay on Flux.** The one thing that could have changed the answer was
being able to keep Flux import *and* move the export side to Agile Outgoing,
which would have taken the best of the two — Flux's cheap band and peak
against Agile's export rates.

**Octopus will not split Flux.** Asked, the answer is no: Flux is sold as a
pair, and the export side cannot be moved to Agile Outgoing while the import
side stays on Flux. That closes the question, and it closes it in the
direction the backtest had already pointed. Flux it is, on both sides, and
the pairing that would have been better is not available.

Nothing in the software changes. The integration reads the tariff codes off
the account and prices whichever it finds, so it is on Flux because the
account is on Flux — and if the account ever moves, the plan follows without
being told. What is on the account today, read from it:

```
import: E-1R-FLUX-IMPORT-23-02-14-H     export: E-1R-FLUX-EXPORT-23-02-14-H
```

**The meter arrangement, read from the account** (which settles the second
question below on its own):

| | Import | Export |
|---|---|---|
| MPAN | 2000014911734 | 2000060835810 |
| Profile class | 1 — domestic unrestricted | 8 — the domestic export profile |
| Meter | 21L3505523 | 21L3505523 |
| Registers | one, the settlement register | one, the settlement register |
| Tariff | `E-1R-FLUX-IMPORT-23-02-14-H` | `E-1R-FLUX-EXPORT-23-02-14-H` |

One physical meter, two meter points, two separate agreements. Profile class
8 is what *every* domestic export meter point is registered under — it is the
non-half-hourly export profile, not a business profile. So:

- The export side does **not** need re-profiling for a half-hourly export
  tariff. Octopus's half-hourly tariffs are billed on the daily average for a
  domestic customer, on both sides, so the profile class is not the obstacle.
- The import side is profile class 1, which is the normal domestic meter and
  the one every domestic Agile customer is on.
- **The obstacle was the pairing, not the meter.** Octopus's own page says
  "you can only pair Outgoing Octopus with certain import tariffs", and the
  table of which is an image rather than text. Octopus has since confirmed
  that Flux is not split.

**The bands the planner works to**, read from the live rates on 28 November
2026 — both sides banded, and the export peak is three times the overnight
export rate:

| | 05:00–16:00 | 16:00–19:00 | 19:00–02:00 | 02:00–05:00 |
|---|---:|---:|---:|---:|
| Import | 26.6452p | 37.2027p | 26.6452p | 16.0877p |
| Export | 11.0603p | **30.1643p** | 11.0603p | 4.6956p |

The export peak is worth more than the import at the same hour, so a kWh of
battery energy is worth more sold at 16:00 than it is worth kept for the
house — and the plan's job is to work out how much of it there is, which is
what the surplus gate is for.

**Decisions taken, for the record:**

| | |
|---|---|
| Interface | Custom integration, no container — the Marketplace from Home Assistant 2026.11, HACS before that |
| The Lovelace card | stays in this repository, copied into `config/www/` by hand; it is not given a repository of its own |
| The default catalogue | not for now — the integration is installed from a link |
| Repository | `github.com/gosdenj/foxess-agile`, public |
| Autonomy | `dry_run` for seven days, then `auto`, with a kill switch |
| Reserve | **30 %** — confirmed, knowing it costs 72.5p a day against the inverter's own 10 % floor, and that it does *not* cost the evening peak |
| Tariff | **Flux, on both sides** — confirmed; the backtest puts it £234.92 the better choice over 210 days, and Octopus has confirmed that Flux cannot be split, so the export side stays on Flux's own export rates |
| Licence | **MIT** — confirmed |
| The five live tests | **deferred**; written and ready in `tools/live_test.py`, and the integration stays read-only until they are run |
| The house's own history | optional; the setup step and the seeding are in place, and it needs the URL, key, table and column names |
| Dump | gated on the solar forecast, the load prediction and the learned dump score |
| Learning | four EWMA models — load profile, daily scale, PV realisation, dump outcome |
| The load model's source | the **inverter's** register of house consumption — the hourly report for the shape, the daily register for the total. Not the meter's import readings, which measure the grid rather than the house |
| PV | calibrated Open-Meteo plane-of-array forecast, ported from the dashboard |
| Language | standard library only, like the rest of your code |

---

## 8. Repository layout

```
foxess-agile/
├── custom_components/foxess_agile/
│   ├── __init__.py        setup, coordinator, services
│   ├── manifest.json      config_flow: true, requirements: []
│   ├── const.py           domain, defaults, tariff tables
│   ├── config_flow.py     the four-step setup
│   ├── coordinator.py     polling and the plan cycle
│   ├── entity.py          shared base
│   ├── sensor.py switch.py button.py
│   ├── planner.py         the DP, the peak constraint and the dump gate
│   ├── savings.py         what a day saved, against the same baseline
│   ├── learning.py        the four models
│   ├── history.py         optional: Supabase history and the backtest
│   ├── backtest.py        the planner over a year, and the baseline
│   ├── writer.py          groups, validation, write, read-back
│   ├── tariffs.py         bands vs slots, the peak band, and the region
│   ├── foxess_api.py      ported
│   ├── octopus_api.py     ported
│   ├── solar.py           ported
│   ├── diagnostics.py     redacted dump
│   ├── brand/             the icon, drawn by tools/make_brand.py
│   ├── services.yaml
│   ├── strings.json translations/en.json
├── lovelace/foxess-agile-card.js
├── docs/
│   ├── BACKTEST.md        the backtest, and what it says
│   ├── MOCKUPS.md         what the card looks like, drawn from the real thing
│   └── mockups/*.png      the pictures themselves
├── tests/
├── tools/
│   ├── backtest_run.py    the backtest, over real prices
│   ├── check_peak.py      whether the peak was kept clear
│   ├── check_export.py    whether the plan's export is possible
│   ├── check_load.py      the reconstructed load, against the inverter
│   ├── check_load_model.py which source of truth makes the best forecast
│   ├── reserve_compare.py what the reserve costs
│   ├── check_names.py     names that are used but never bound
│   ├── make_brand.py      the brand icon
│   ├── live_test.py       the five live tests, and the restore
│   ├── history_report.py  a look at a Supabase history
│   └── mockup.py          the pictures, from the real card and the real data
├── hacs.json
├── .github/workflows/ci.yml
├── PLAN.md  README.md
```

---

## Appendix — the API calls, for reference

**FoxESS Open API** — `https://www.foxesscloud.com`, headers `token`,
`timestamp` (epoch ms), `lang`, `signature` = `md5(path + "\r\n" + token +
"\r\n" + timestamp)`.

| Call | Purpose |
|---|---|
| `POST /op/v0/plant/list` | plants; carries `ianaTimezone` |
| `POST /op/v0/device/list` | the inverter |
| `GET /op/v1/device/detail?sn=` | model, capacity, `batteryDesignCapacity`, `function` |
| `POST /op/v1/device/real/query` | live telemetry (v1: `sns`, not `sn`) |
| `POST /op/v3/device/scheduler/get` | schedule + `maxGroupCount` + declared ranges |
| `POST /op/v3/device/scheduler/enable` | **write**, with `extraParam` |
| `POST /op/v1/device/scheduler/get/flag` | the master switch |
| `POST /op/v0/device/setting/get` | global settings |
| `POST /op/v0/device/report/query` | the production reports: `dimension: "month"` gives a value per **day** of a month, `dimension: "day"` gives 24 hourly values. Variables: `PVEnergyTotal` (the array), `loads` (the house's own consumption), `gridConsumption`, `feedin`, `chargeEnergyToTal`, `dischargeEnergyToTal` |

Note: `POST /op/v0/device/scheduler/get` returns `result: null` for a schedule
set in the app. Use v1 or v3 to read.

**Octopus** — `https://api.octopus.energy/v1`, Basic auth with the API key as
the username and an empty password.

| Call | Auth | Purpose |
|---|---|---|
| `GET /accounts/{account}/` | key | properties, meter points, **active tariff codes** |
| `GET /products/{code}/electricity-tariffs/{tariff}/standard-unit-rates/` | **public** | the rate series — banded on Flux, half-hourly on Agile |
| `GET /products/{code}/electricity-tariffs/{tariff}/standing-charges/` | **public** | standing charge |
| `GET /electricity-meter-points/{mpan}/meters/{serial}/consumption/` | key | settled half-hourly readings (~6 days) |
| `POST /v1/graphql/` | key → Kraken token | live `smartMeterTelemetry` |

**Region H codes for you:**

| Product | Tariff code |
|---|---|
| Agile Octopus (import) | `E-1R-AGILE-24-10-01-H` |
| Agile Outgoing Octopus (export) | `E-1R-AGILE-OUTGOING-19-05-13-H` |
| Flux Import (current) | `E-1R-FLUX-IMPORT-23-02-14-H` |
| Flux Export (current) | `E-1R-FLUX-EXPORT-23-02-14-H` |
| Outgoing Octopus (export, flat 12p) | `E-1R-OUTGOING-VAR-24-10-26-H` |
