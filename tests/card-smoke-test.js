/**
 * Smoke test for the Lovelace card: a stub DOM, a stub Home Assistant, and
 * the three cases that matter - a full set of entities, no entities at all,
 * and a bad configuration.
 */
const fs = require("fs");
const path = require("path");

const CARD = path.join(__dirname, "..", "lovelace", "foxess-agile-card.js");

/* --- the smallest DOM that will do ------------------------------------- */
class FakeElement {
  constructor() {
    this.dataset = {};
    this._innerHTML = "";
    this._body = { innerHTML: "" };
    this._listeners = {};
  }
  set innerHTML(value) {
    this._innerHTML = value;
  }
  get innerHTML() {
    return this._innerHTML;
  }
  querySelector(selector) {
    return selector === ".agile-body" ? this._body : null;
  }
  addEventListener(type, fn) {
    (this._listeners[type] = this._listeners[type] || []).push(fn);
  }
  dispatch(type, event) {
    (this._listeners[type] || []).forEach((fn) => fn(event));
  }
}
global.HTMLElement = FakeElement;
let defined = null;
global.customElements = {
  get: () => defined,
  define: (name, cls) => {
    defined = cls;
  },
};
global.window = { customCards: [] };

/* --- a Home Assistant that knows a few things -------------------------- */
function makeHass(states, extra) {
  const calls = [];
  const subscriptions = [];
  return Object.assign(
    {
      states,
      calls,
      subscriptions,
      themes: { darkMode: false },
      config: { time_zone: "Europe/London" },
      locale: { language: "en-GB" },
      connection: {
        subscribeEvents(callback, eventType) {
          subscriptions.push(eventType);
          return Promise.resolve(() => {});
        },
      },
      callService(domain, service, data) {
        calls.push({ domain, service, data });
        return Promise.resolve();
      },
    },
    extra || {},
  );
}

const { FoxESSAgileCard } = require(CARD);
const Card = global.window.customCards.length ? require(CARD) : null;
const Klass = defined;

/* --- the entities ------------------------------------------------------ */
const NOW = new Date();
NOW.setMinutes(NOW.getMinutes() < 30 ? 0 : 30, 0, 0);
function slot(offsetMinutes, mode, importP, exportP, extra) {
  const start = new Date(NOW.getTime() + offsetMinutes * 60000);
  const end = new Date(NOW.getTime() + (offsetMinutes + 30) * 60000);
  return Object.assign(
    {
      start: start.toISOString(),
      end: end.toISOString(),
      mode,
      import_p: importP,
      export_p: exportP,
    },
    extra || {},
  );
}

const FULL_STATES = {
  "sensor.foxess_agile_current_import_rate": {
    entity_id: "sensor.foxess_agile_current_import_rate",
    state: "26.65",
    attributes: { rate_kind: "half-hourly" },
  },
  "sensor.foxess_agile_current_export_rate": {
    entity_id: "sensor.foxess_agile_current_export_rate",
    state: "11.06",
    attributes: {},
  },
  "sensor.foxess_agile_next_action": {
    entity_id: "sensor.foxess_agile_next_action",
    state: "charging at 2.5 kW",
    attributes: {},
  },
  "sensor.foxess_agile_dump_decision": {
    entity_id: "sensor.foxess_agile_dump_decision",
    state: "dump",
    attributes: { reason: "4.2 kWh into the grid", dump_kwh: 4.2, surplus_kwh: 12.1 },
  },
  "sensor.foxess_agile_dump_confidence": {
    entity_id: "sensor.foxess_agile_dump_confidence",
    state: "88",
    attributes: {},
  },
  "sensor.foxess_agile_battery_soc": {
    entity_id: "sensor.foxess_agile_battery_soc",
    state: "63",
    attributes: {},
  },
  "sensor.foxess_agile_pv_forecast_today": {
    entity_id: "sensor.foxess_agile_pv_forecast_today",
    state: "12.1",
    attributes: {},
  },
  "sensor.foxess_agile_pv_forecast_tomorrow": {
    entity_id: "sensor.foxess_agile_pv_forecast_tomorrow",
    state: "9.4",
    attributes: {},
  },
  "sensor.foxess_agile_estimated_saving": {
    entity_id: "sensor.foxess_agile_estimated_saving",
    state: "184",
    attributes: {},
  },
  "sensor.foxess_agile_saving_this_week": {
    entity_id: "sensor.foxess_agile_saving_this_week",
    state: "-523",
    attributes: {},
  },
  "sensor.foxess_agile_saving_this_month": {
    entity_id: "sensor.foxess_agile_saving_this_month",
    state: "2140",
    attributes: {},
  },
  "sensor.foxess_agile_saving_this_year": {
    entity_id: "sensor.foxess_agile_saving_this_year",
    state: "9641",
    attributes: {},
  },
  "sensor.foxess_agile_plan_state": {
    entity_id: "sensor.foxess_agile_plan_state",
    state: "dry-run",
    attributes: {
      mode: "dry_run",
      slots: [
        slot(-30, "hold", 12.1, 6.2),
        slot(0, "charge", 26.65, 11.06, { kw: 2.5, soc_start: 40, soc_end: 62 }),
        slot(30, "discharge", 5.0, 30.16, { kw: 5.0, soc_start: 62, soc_end: 40 }),
      ],
    },
  },
  "sensor.foxess_agile_active_tariff": {
    entity_id: "sensor.foxess_agile_active_tariff",
    state: "E-1R-FLUX-IMPORT-23-02-14-H",
    attributes: { export_tariff: "E-1R-FLUX-EXPORT-23-02-14-H", region: "H" },
  },
  "sensor.foxess_agile_peak": {
    entity_id: "sensor.foxess_agile_peak",
    state: "2026-11-27T16:00:00+00:00",
    attributes: {
      start: "2026-11-27T16:00:00+00:00",
      end: "2026-11-27T19:00:00+00:00",
      price_p: 37.2,
      kept_clear: true,
      protected: true,
      import_kwh: 0.0,
      reason: "the grid is not used in the peak",
    },
  },
};

let failures = 0;
function check(name, condition, detail) {
  if (condition) {
    console.log(`  ok   ${name}`);
  } else {
    failures += 1;
    console.log(`  FAIL ${name}${detail ? ` -- ${detail}` : ""}`);
  }
}

console.log("1. registration");
check("customElements.define called", defined !== null);
check("window.customCards registered", global.window.customCards.length === 1
  && global.window.customCards[0].type === "foxess-agile-card");
check("getCardSize() is 6", new Klass().getCardSize() === 6);

/* The card has no shadow root: it sets its own innerHTML.  A ":host" rule
   therefore matches nothing, and every colour the card defines would be
   undefined - the bars would have no colour at all and the buttons would
   have no border.  The colours have to be set on the element itself. */
console.log("1b. the stylesheet");
const cardSource = fs.readFileSync(CARD, "utf8");
check("no :host rules",
  !cardSource.includes(":host {")
  && !cardSource.includes(":host(")
  && !cardSource.includes(":host["),
  "the card has no shadow root, so :host matches nothing");
check("the colours are set on the element",
  cardSource.includes("foxess-agile-card {")
  && cardSource.includes("--agile-hold"));
check("the dark theme is set on the element",
  cardSource.includes('foxess-agile-card[data-theme="dark"]'));
check("the light theme is set on the element",
  cardSource.includes('foxess-agile-card[data-theme="light"]'));

console.log("2. setConfig");
const card = new Klass();
card.setConfig({ type: "custom:foxess-agile-card" });
check("a valid config is accepted", true);
let threw = false;
try {
  card.setConfig({ type: "something-else" });
} catch (err) {
  threw = err instanceof Error;
}
check("an invalid config throws an Error", threw);
threw = false;
try {
  card.setConfig(null);
} catch (err) {
  threw = err instanceof Error;
}
check("a missing config throws an Error", threw);
threw = false;
try {
  card.setConfig({ type: "custom:foxess-agile-card", entities: { soc: 42 } });
} catch (err) {
  threw = err instanceof Error;
}
check("a bad entity id throws an Error", threw);

console.log("3. every entity unavailable");
const empty = new Klass();
empty.setConfig({ type: "custom:foxess-agile-card" });
empty.hass = makeHass({
  "sensor.foxess_agile_current_import_rate": {
    entity_id: "sensor.foxess_agile_current_import_rate",
    state: "unavailable",
    attributes: {},
  },
});
empty.render();
const emptyHtml = empty.querySelector(".agile-body").innerHTML;
check("renders without throwing", typeof emptyHtml === "string" && emptyHtml.length > 0);
check("shows a dash for the missing rate", emptyHtml.includes("—"));
check("says there is no plan", emptyHtml.includes("No plan yet"));

console.log("4. a full set of entities");
const full = new Klass();
full.setConfig({ type: "custom:foxess-agile-card", title: "FoxESS" });
full.hass = makeHass(FULL_STATES);
full.render();
const html = full.querySelector(".agile-body").innerHTML;
check("renders the title", html.includes("FoxESS"));
check("renders the mode", html.includes("dry-run"));
check("renders the import rate", html.includes("26.65p"));
check("renders the export rate", html.includes("11.06p"));
check("renders the state of charge", html.includes("63%"));
check("renders the tariff", html.includes("E-1R-FLUX-IMPORT-23-02-14-H"));
check("renders the dump decision", html.includes("dump"));
check("renders the dump reason", html.includes("4.2 kWh into the grid"));
check("renders the confidence", html.includes("88% trusted"));
check("renders the projected saving in pounds", html.includes("£1.84"));
check("renders today's forecast", html.includes("12.10 kWh"));
check("shows the savings section", html.includes("Savings"));
check("shows the projected saving", html.includes("Projected"));
check("shows the saving for this week", html.includes("-£5.23"));
check("shows the saving for this month", html.includes("£21.40"));
check("shows the saving for this year", html.includes("£96.41"));
check("a losing week is shown as a loss", html.includes("-£5.23"));
check("says the realised saving settles late",
  html.includes("settled once the meter has been read"));
check("shows the peak section", html.includes("Peak"));
check("shows the peak window", html.includes("16:00–19:00"));
check("shows the peak price", html.includes("37.20p"));
check("says the grid is kept out of the peak",
  html.includes("covered from the battery - the grid is not used"));
check("renders the next action", html.includes("charging at 2.5 kW"));
check("renders the three slots", (html.match(/class="agile-slot [a-z]/g) || []).length === 3, "count=" + (html.match(/class="agile-slot [a-z]/g) || []).length);
check("colours the charge slot", html.includes("agile-slot charge"));
check("colours the discharge slot", html.includes("agile-slot discharge"));
check("marks the current slot", /class="agile-slot[^"]*current/.test(html));
check("subscribed to state_changed", full.hass.subscriptions.includes("state_changed"));
check("sets the theme attribute", full.dataset.theme === "light");

console.log("5. a banded tariff");
const banded = new Klass();
banded.setConfig({ type: "custom:foxess-agile-card" });
const bandStates = JSON.parse(JSON.stringify(FULL_STATES));
bandStates["sensor.foxess_agile_current_import_rate"].attributes.rate_kind = "banded";
bandStates["sensor.foxess_agile_plan_state"].attributes.slots = [
  slot(-120, "hold", 12.1, 6.2),
  slot(-90, "hold", 12.1, 6.2),
  slot(-60, "charge", 26.65, 11.06),
  slot(-30, "charge", 26.65, 11.06),
  slot(0, "hold", 12.1, 6.2),
  slot(30, "hold", 12.1, 6.2),
];
banded.hass = makeHass(bandStates);
banded.render();
const bandHtml = banded.querySelector(".agile-body").innerHTML;
check("groups the half hours into three bands", (bandHtml.match(/class="agile-slot [a-z]/g) || []).length === 3, "count=" + (bandHtml.match(/class="agile-slot [a-z]/g) || []).length);
check("uses the banded layout", bandHtml.includes("agile-slots banded"));

console.log("6. the buttons");
const buttons = new Klass();
buttons.setConfig({ type: "custom:foxess-agile-card" });
buttons.hass = makeHass(FULL_STATES);
buttons.render();
function click(action) {
  buttons.dispatch("click", {
    target: {
      closest: () => ({
        getAttribute: () => action,
      }),
    },
  });
}
click("plan_now");
click("apply");
click("pause");
setTimeout(() => {
  const services = buttons.hass.calls.map((call) => `${call.domain}.${call.service}`);
  check("Plan now calls the plan service", services.includes("foxess_agile.plan_now"));
  check("Apply calls the apply service", services.includes("foxess_agile.apply_plan"));
  check("Pause calls the set_mode service", services.includes("foxess_agile.set_mode"));
  const pause = buttons.hass.calls.find((call) => call.service === "set_mode");
  check("Pause asks for the dry run", pause && pause.data && pause.data.mode === "dry_run");

  console.log("7. untrusted values are escaped");
  const nasty = new Klass();
  nasty.setConfig({ type: "custom:foxess-agile-card" });
  const nastyStates = JSON.parse(JSON.stringify(FULL_STATES));
  nastyStates["sensor.foxess_agile_next_action"].state = '<img src=x onerror="alert(1)">';
  nastyStates["sensor.foxess_agile_dump_decision"].attributes.reason = "<script>bad()</script>";
  nasty.hass = makeHass(nastyStates);
  nasty.render();
  const nastyHtml = nasty.querySelector(".agile-body").innerHTML;
  check("the state is escaped", !nastyHtml.includes("<img src=x"));
  check("the attribute is escaped", !nastyHtml.includes("<script>"));
  check("the escaped text is still there", nastyHtml.includes("&lt;script&gt;"));


  console.log("8. the remaining paths");
  const suggest = new Klass();
  suggest.setConfig({ type: "custom:foxess-agile-card" });
  const suggestStates = JSON.parse(JSON.stringify(FULL_STATES));
  suggestStates["sensor.foxess_agile_plan_state"].attributes.mode = "suggest";
  suggestStates["sensor.foxess_agile_plan_state"].state = "suggest";
  suggest.hass = makeHass(suggestStates);
  suggest.render();
  const suggestHtml = suggest.querySelector(".agile-body").innerHTML;
  check("Apply is disabled in suggest mode", /data-action="apply"[^>]*disabled/.test(suggestHtml));
  check("the mode is shown as suggest", suggestHtml.includes(">suggest<"));
  check("getStubConfig names the card", JSON.stringify(suggest.getStubConfig()) === JSON.stringify({ type: "foxess-agile-card" }));
  check("getConfigElement does not throw", suggest.getConfigElement() === undefined);

  const entityApi = new Klass();
  entityApi.setConfig({ type: "custom:foxess-agile-card" });
  const entityHass = makeHass(FULL_STATES);
  entityHass.connection.subscribeEntityStateChanges = function (callback, entityIds) {
    entityHass.subscriptions.push(`entity:${entityIds.length}`);
    return Promise.resolve(() => {});
  };
  entityApi.hass = entityHass;
  entityApi.render();
  check("uses subscribeEntityStateChanges when it is there", entityHass.subscriptions.some((s) => s.startsWith("entity:")));
  check("does not also use state_changed", !entityHass.subscriptions.includes("state_changed"));

  console.log("9. entity ids that Home Assistant named differently");
  const renamed = new Klass();
  renamed.setConfig({ type: "custom:foxess-agile-card" });
  const renamedStates = JSON.parse(JSON.stringify(FULL_STATES));
  // Home Assistant renames the entities: the integration's own prefix is
  // gone and the "current_" has been dropped.
  renamedStates["sensor.foxess_agile_import_rate"] = renamedStates["sensor.foxess_agile_current_import_rate"];
  delete renamedStates["sensor.foxess_agile_current_import_rate"];
  renamedStates["sensor.foxess_agile_export_rate"] = renamedStates["sensor.foxess_agile_current_export_rate"];
  delete renamedStates["sensor.foxess_agile_current_export_rate"];
  renamed.hass = makeHass(renamedStates);
  renamed.render();
  const renamedHtml = renamed.querySelector(".agile-body").innerHTML;
  check("finds the import rate under its new name", renamedHtml.includes("26.65p"));
  check("finds the export rate under its new name", renamedHtml.includes("11.06p"));

  const unrelated = new Klass();
  unrelated.setConfig({ type: "custom:foxess-agile-card" });
  const unrelatedStates = JSON.parse(JSON.stringify(FULL_STATES));
  unrelatedStates["sensor.somebody_elses_import_rate"] = {
    entity_id: "sensor.somebody_elses_import_rate",
    state: "99.99",
    attributes: { rate_kind: "half-hourly" },
  };
  unrelatedStates["sensor.foxess_agile_import_rate"] = unrelatedStates["sensor.foxess_agile_current_import_rate"];
  delete unrelatedStates["sensor.foxess_agile_current_import_rate"];
  unrelated.hass = makeHass(unrelatedStates);
  unrelated.render();
  const unrelatedHtml = unrelated.querySelector(".agile-body").innerHTML;
  check("prefers this integration's entity over another's", unrelatedHtml.includes("26.65p"));
  check("does not show the other integration's rate", !unrelatedHtml.includes("99.99p"));

  console.log(failures === 0 ? "\nALL CHECKS PASSED" : `\n${failures} CHECK(S) FAILED`);
  process.exit(failures === 0 ? 0 : 1);
}, 10);
