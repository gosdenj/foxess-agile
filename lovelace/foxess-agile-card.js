/**
 * FoxESS Agile Scheduler - Lovelace card.
 *
 * A plain custom card: no build step, no dependencies, nothing bundled. Copy it
 * into `config/www/` and add it to a dashboard as
 * `type: custom:foxess-agile-card`.
 *
 * It reads the integration's own entities and nothing else - no API calls, no
 * extra plumbing - and updates itself when one of them changes.
 *
 * Config (every key is optional):
 *
 *   type: custom:foxess-agile-card
 *   title: FoxESS Agile          # the heading
 *   entities:                     # override any of the entity ids
 *     battery_soc: sensor.foxess_agile_battery_soc
 *   plan_entity: sensor.foxess_agile_plan_state   # where the plan's slots live
 *   services:
 *     plan_now: foxess_agile.plan_now
 *     apply: foxess_agile.apply_plan
 *     set_mode: foxess_agile.set_mode
 */

const CARD_TAG = "foxess-agile-card";

/** The entities the card reads, by a short name. */
const DEFAULT_ENTITIES = {
  import_rate: "sensor.foxess_agile_current_import_rate",
  export_rate: "sensor.foxess_agile_current_export_rate",
  next_action: "sensor.foxess_agile_next_action",
  dump_decision: "sensor.foxess_agile_dump_decision",
  dump_confidence: "sensor.foxess_agile_dump_confidence",
  battery_soc: "sensor.foxess_agile_battery_soc",
  pv_today: "sensor.foxess_agile_pv_forecast_today",
  pv_tomorrow: "sensor.foxess_agile_pv_forecast_tomorrow",
  estimated_saving: "sensor.foxess_agile_estimated_saving",
  saving_week: "sensor.foxess_agile_saving_this_week",
  saving_month: "sensor.foxess_agile_saving_this_month",
  saving_year: "sensor.foxess_agile_saving_this_year",
  plan_state: "sensor.foxess_agile_plan_state",
  active_tariff: "sensor.foxess_agile_active_tariff",
  peak: "sensor.foxess_agile_peak",
};

/** The services the buttons call, by a short name. */
const DEFAULT_SERVICES = {
  plan_now: "foxess_agile.plan_now",
  apply: "foxess_agile.apply_plan",
  set_mode: "foxess_agile.set_mode",
};

/** Where the plan's slots may be found, in the order they are looked for. */
const PLAN_ENTITIES = [
  "sensor.foxess_agile_plan_state",
  "sensor.foxess_agile_plan",
];

/** What a slot may be asked to do, and the colour each gets. */
const ACTION_CLASSES = {
  hold: "hold",
  hold_no_export: "hold",
  hold_no_import: "hold",
  charge: "charge",
  discharge: "discharge",
};

const MODE_LABELS = {
  suggest: "suggest",
  dry_run: "dry-run",
  auto: "auto",
  paused: "paused",
  error: "error",
};

/**
 * Escape a value for putting in HTML.
 *
 * Everything that comes from an entity goes through here. Entity states are
 * usually numbers, but an attribute can hold anything at all - a tariff code,
 * a reason, an error message - and none of it should be able to become markup.
 */
function escapeHtml(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** A number, or null when there is not one. */
function toNumber(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = typeof value === "number" ? value : parseFloat(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** A price in pence, or a dash. */
function formatPence(value) {
  const number = toNumber(value);
  return number === null ? "—" : `${number.toFixed(2)}p`;
}

/** Pence as pounds, or a dash. */
function formatPounds(pence) {
  const number = toNumber(pence);
  if (number === null) {
    return "—";
  }
  // A loss is a loss: the sign goes in front of the pound sign, not behind
  // the number, where it reads as a typo.
  const sign = number < 0 ? "-" : "";
  return `${sign}£${(Math.abs(number) / 100).toFixed(2)}`;
}

/** A number with a fixed number of decimals, or a dash. */
function formatNumber(value, decimals) {
  const number = toNumber(value);
  return number === null ? "—" : number.toFixed(decimals);
}

/** The clock time in an ISO timestamp, as "16:00". */
function formatClock(value) {
  if (!value || typeof value !== "string") {
    return "";
  }
  const match = /T(\d{2}):(\d{2})/.exec(value);
  if (!match) {
    return value;
  }
  return `${match[1]}:${match[2]}`;
}

const STYLES = `
/* The card has no shadow root, so its own colours are set on the element
   itself.  A ":host" rule would never match anything, and every colour
   below would fall back to nothing at all. */
foxess-agile-card {
  --agile-text: var(--primary-text-color, #1c1c1c);
  --agile-muted: var(--secondary-text-color, #6a6a6a);
  --agile-line: var(--divider-color, #dcdcdc);
  --agile-track: rgba(120, 120, 120, 0.16);
  --agile-hold: #8a9099;
  --agile-charge: #2f7fd1;
  --agile-discharge: #d1701f;
  --agile-error: #d1495b;
  --agile-chip: rgba(120, 120, 120, 0.14);
  display: block;
}

foxess-agile-card[data-theme="dark"] {
  --agile-track: rgba(210, 210, 210, 0.2);
  --agile-hold: #9aa0a6;
  --agile-charge: #5aa0ff;
  --agile-discharge: #f0a94a;
  --agile-error: #ff7a86;
  --agile-chip: rgba(210, 210, 210, 0.16);
}

foxess-agile-card[data-theme="light"] {
  --agile-track: rgba(120, 120, 120, 0.16);
  --agile-hold: #8a9099;
  --agile-charge: #2f7fd1;
  --agile-discharge: #d1701f;
  --agile-error: #d1495b;
  --agile-chip: rgba(120, 120, 120, 0.14);
}

ha-card {
  padding: 16px;
}

.agile-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.agile-title {
  font-size: 1.25rem;
  font-weight: 600;
  color: var(--agile-text);
  letter-spacing: 0.01em;
}

.agile-mode {
  font-size: 0.75rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  padding: 3px 8px;
  border-radius: 10px;
  background: var(--agile-chip);
  color: var(--agile-muted);
  white-space: nowrap;
}

.agile-mode[data-mode="auto"] {
  color: var(--agile-charge);
}

.agile-mode[data-mode="dry-run"] {
  color: var(--agile-discharge);
}

.agile-mode[data-mode="error"] {
  color: var(--agile-error);
}

.agile-tariff {
  font-size: 0.8rem;
  color: var(--agile-muted);
  margin-top: 2px;
}

.agile-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 20px;
  margin-top: 12px;
}

.agile-stat {
  min-width: 88px;
  flex: 1 1 88px;
}

.agile-label {
  display: block;
  font-size: 0.72rem;
  text-transform: uppercase;
  letter-spacing: 0.07em;
  color: var(--agile-muted);
}

.agile-value {
  display: block;
  font-size: 1.15rem;
  font-weight: 600;
  color: var(--agile-text);
  font-variant-numeric: tabular-nums;
}

.agile-soc {
  flex: 2 1 140px;
}

.agile-soc-bar {
  height: 8px;
  border-radius: 4px;
  background: var(--agile-track);
  margin-top: 6px;
  overflow: hidden;
}

.agile-soc-fill {
  height: 100%;
  background: var(--agile-charge);
  border-radius: 4px;
  transition: width 0.4s ease;
}

.agile-next {
  margin-top: 12px;
  font-size: 0.9rem;
  color: var(--agile-text);
}

.agile-section-title {
  font-size: 0.72rem;
  text-transform: uppercase;
  letter-spacing: 0.07em;
  color: var(--agile-muted);
  margin: 16px 0 6px;
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
}

.agile-legend {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  text-transform: none;
  letter-spacing: 0;
  font-size: 0.72rem;
}

.agile-legend span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.agile-key {
  width: 9px;
  height: 9px;
  border-radius: 2px;
  display: inline-block;
}

.agile-key.hold { background: var(--agile-hold); }
.agile-key.charge { background: var(--agile-charge); }
.agile-key.discharge { background: var(--agile-discharge); }

.agile-timeline {
  overflow-x: auto;
  overflow-y: hidden;
  -webkit-overflow-scrolling: touch;
  padding-bottom: 2px;
}

.agile-day {
  margin-bottom: 10px;
}

.agile-day-name {
  font-size: 0.75rem;
  color: var(--agile-muted);
  margin-bottom: 4px;
}

.agile-slots {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  min-width: 100%;
  height: 96px;
  padding-top: 14px;
  border-bottom: 1px solid var(--agile-line);
}

.agile-slot {
  flex: 1 0 22px;
  max-width: 46px;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  align-items: center;
  height: 100%;
  position: relative;
}

/* The chart is its own box, so the marker that says "this is now" can be
   drawn over the bars without drawing over the time and the price. */
.agile-chart {
  width: 100%;
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  align-items: flex-end;
  position: relative;
}

.agile-slots.banded .agile-slot {
  flex: 1 0 64px;
  max-width: 140px;
}

.agile-bar {
  width: 100%;
  min-height: 2px;
  border-radius: 2px 2px 0 0;
  background: var(--agile-hold);
}

.agile-slot.charge .agile-bar { background: var(--agile-charge); }
.agile-slot.discharge .agile-bar { background: var(--agile-discharge); }

.agile-slot.current .agile-chart::before {
  content: "";
  position: absolute;
  top: 0;
  bottom: 0;
  left: 50%;
  width: 2px;
  margin-left: -1px;
  background: var(--agile-text);
  opacity: 0.75;
}

.agile-slot.current .agile-slot-time {
  font-weight: 700;
  color: var(--agile-text);
}

.agile-slot-time {
  font-size: 0.62rem;
  color: var(--agile-muted);
  margin-top: 3px;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.agile-slot-price {
  font-size: 0.62rem;
  color: var(--agile-muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.agile-empty {
  font-size: 0.85rem;
  color: var(--agile-muted);
  padding: 12px 0;
}

.agile-dump {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--agile-chip);
}

.agile-dump-head {
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--agile-text);
}

.agile-dump-head[data-decision="dump"] {
  color: var(--agile-discharge);
}

.agile-dump-head[data-decision="held back"] {
  color: var(--agile-error);
}

.agile-dump-reason {
  font-size: 0.82rem;
  color: var(--agile-muted);
  margin-top: 3px;
}

.agile-dump-detail {
  font-size: 0.78rem;
  color: var(--agile-muted);
  margin-top: 3px;
  font-variant-numeric: tabular-nums;
}

.agile-forecast {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  margin-top: 12px;
}

.agile-forecast-item {
  flex: 1 1 120px;
}

/* Four items rather than two, so they are narrower and fit on one line. */
.agile-savings .agile-forecast-item {
  flex: 1 1 88px;
}

/* One item: the peak window and what it costs. */
.agile-peak .agile-forecast-item {
  flex: 0 0 auto;
}

.agile-buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}

.agile-btn {
  font: inherit;
  font-size: 0.85rem;
  font-weight: 600;
  padding: 8px 14px;
  border-radius: 8px;
  border: 1px solid var(--agile-line);
  background: transparent;
  color: var(--agile-text);
  cursor: pointer;
  min-height: 36px;
}

.agile-btn:hover:not(:disabled) {
  background: var(--agile-chip);
}

.agile-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.agile-btn.primary {
  border-color: var(--agile-charge);
  color: var(--agile-charge);
}

.agile-note {
  font-size: 0.72rem;
  color: var(--agile-muted);
  margin-top: 8px;
}

@media (max-width: 480px) {
  ha-card {
    padding: 12px;
  }

  .agile-title {
    font-size: 1.1rem;
  }

  .agile-value {
    font-size: 1rem;
  }

  .agile-btn {
    flex: 1 1 auto;
  }
}
`;

class FoxESSAgileCard extends HTMLElement {
  constructor() {
    super();
    this._config = null;
    this._hass = null;
    this._unsubscribeFn = null;
    this._subscribed = false;

    // One listener for the whole card, so the buttons keep working after the
    // body is rebuilt.
    this.addEventListener("click", (event) => this._onClick(event));
  }

  /* ------------------------------------------------------------------ */
  /* The card API                                                        */
  /* ------------------------------------------------------------------ */

  setConfig(config) {
    if (!config || typeof config !== "object" || Array.isArray(config)) {
      throw new Error("FoxESS Agile: the configuration must be an object.");
    }
    if (config.type !== undefined && !this._isThisCard(config.type)) {
      throw new Error(`FoxESS Agile: expected type "${CARD_TAG}", got "${config.type}".`);
    }
    if (config.entities !== undefined && !this._isPlainObject(config.entities)) {
      throw new Error("FoxESS Agile: 'entities' must be a mapping of names to entity ids.");
    }
    if (config.services !== undefined && !this._isPlainObject(config.services)) {
      throw new Error("FoxESS Agile: 'services' must be a mapping of names to services.");
    }
    if (config.title !== undefined && typeof config.title !== "string") {
      throw new Error("FoxESS Agile: 'title' must be a string.");
    }
    if (config.plan_entity !== undefined && typeof config.plan_entity !== "string") {
      throw new Error("FoxESS Agile: 'plan_entity' must be an entity id.");
    }
    for (const [name, id] of Object.entries(config.entities || {})) {
      if (typeof id !== "string" || !id.includes(".")) {
        throw new Error(`FoxESS Agile: the entity for '${name}' must be an entity id.`);
      }
    }
    for (const [name, service] of Object.entries(config.services || {})) {
      if (typeof service !== "string" || !service.includes(".")) {
        throw new Error(`FoxESS Agile: the service for '${name}' must be a domain.service.`);
      }
    }

    this._config = { ...config };
    // The card is rebuilt from scratch, so any old subscription is dropped.
    this._unsubscribe();
    this._subscribed = false;
  }

  getCardSize() {
    return 6;
  }

  getConfigElement() {
    // No configuration editor: the card has nothing that cannot be set in YAML.
    return undefined;
  }

  getStubConfig() {
    return { type: CARD_TAG };
  }

  set hass(hass) {
    const first = this._hass === null;
    this._hass = hass;
    // Subscribe whichever way round the element and the hass object arrive.
    this._subscribe();
    if (first) {
      this.render();
    } else {
      this._update();
    }
  }

  get hass() {
    return this._hass;
  }

  connectedCallback() {
    this._subscribe();
  }

  disconnectedCallback() {
    this._unsubscribe();
  }

  render() {
    this.innerHTML = `<style>${STYLES}</style><ha-card><div class="agile-body"></div></ha-card>`;
    this._update();
  }

  /* ------------------------------------------------------------------ */
  /* The data                                                            */
  /* ------------------------------------------------------------------ */

  /** The entity id for a short name, after any override. */
  _entity(name) {
    const override = (this._config && this._config.entities) || {};
    const configured = override[name] || DEFAULT_ENTITIES[name] || null;
    if (!configured) {
      return null;
    }
    if (!this._hass || !this._hass.states || this._hass.states[configured]) {
      return configured;
    }
    // The integration sets its own entity ids, but Home Assistant has said
    // that integrations should not, so the name may one day be different.
    // Rather than show an empty card, look for the entity of the same kind
    // whose name ends the same way.
    return this._findBySuffix(configured) || configured;
  }

  /** An entity of the same domain whose name ends the same way. */
  _findBySuffix(entityId) {
    if (!this._hass || !this._hass.states) {
      return null;
    }
    const dot = entityId.indexOf(".");
    if (dot < 0) {
      return null;
    }
    const domain = entityId.slice(0, dot);
    const suffix = entityId.slice(dot + 1);
    const bare = suffix.replace(/^current_/, "");
    let other = null;
    for (const id of Object.keys(this._hass.states)) {
      if (id.indexOf(`${domain}.`) !== 0) {
        continue;
      }
      const name = id.slice(dot + 1);
      const matches = name === suffix
        || name === bare
        || name.endsWith(`_${suffix}`)
        || name.endsWith(`_${bare}`);
      if (!matches) {
        continue;
      }
      if (id.indexOf("foxess_agile") !== -1) {
        return id;
      }
      if (!other) {
        other = id;
      }
    }
    return other;
  }

  /** The service for a short name, after any override. */
  _service(name) {
    const override = (this._config && this._config.services) || {};
    return override[name] || DEFAULT_SERVICES[name] || null;
  }

  /** The state object for an entity, or null when it is not there. */
  _state(entityId) {
    if (!entityId || !this._hass || !this._hass.states) {
      return null;
    }
    const state = this._hass.states[entityId];
    if (!state) {
      return null;
    }
    if (state.state === "unavailable" || state.state === "unknown") {
      return null;
    }
    return state;
  }

  /** The state of an entity as a number, or null. */
  _number(entityId) {
    const state = this._state(entityId);
    return state ? toNumber(state.state) : null;
  }

  /** The state of an entity as text, or "". */
  _text(entityId) {
    const state = this._state(entityId);
    return state ? String(state.state) : "";
  }

  /** An attribute of an entity, or null. */
  _attribute(entityId, name) {
    const state = this._state(entityId);
    if (!state || !state.attributes) {
      return null;
    }
    const value = state.attributes[name];
    return value === undefined ? null : value;
  }

  /** The mode the integration is in. */
  _mode() {
    const entityId = this._entity("plan_state");
    const attribute = this._attribute(entityId, "mode");
    if (attribute) {
      return String(attribute);
    }
    const state = this._text(entityId);
    return state || "unknown";
  }

  /** Whether the tariff is banded or half-hourly. */
  _rateKind() {
    const entityId = this._entity("import_rate");
    const kind = this._attribute(entityId, "rate_kind");
    if (kind) {
      return String(kind);
    }
    const tariff = this._attribute(this._entity("active_tariff"), "rate_kind");
    return tariff ? String(tariff) : "half-hourly";
  }

  /** The plan's slots, whichever entity is holding them. */
  _rawSlots() {
    const candidates = [];
    if (this._config && this._config.plan_entity) {
      candidates.push(this._config.plan_entity);
    }
    candidates.push(...PLAN_ENTITIES);

    for (const entityId of candidates) {
      const state = this._state(entityId);
      if (!state || !state.attributes) {
        continue;
      }
      const attributes = state.attributes;
      const slots = attributes.slots
        || (attributes.plan && attributes.plan.slots)
        || (Array.isArray(attributes.plan) ? attributes.plan : null)
        || (Array.isArray(attributes.plan_slots) ? attributes.plan_slots : null);
      if (Array.isArray(slots) && slots.length) {
        return slots;
      }
    }
    return [];
  }

  /** The plan's slots, in the shape the card draws. */
  _slots() {
    return this._rawSlots()
      .map((slot) => this._normaliseSlot(slot))
      .filter((slot) => slot !== null);
  }

  /** One slot, in the shape the card draws. */
  _normaliseSlot(raw) {
    if (!raw || typeof raw !== "object") {
      return null;
    }
    const action = String(raw.mode || raw.action || "hold");
    return {
      start: raw.start || raw.from || null,
      end: raw.end || raw.to || null,
      action,
      cssClass: ACTION_CLASSES[action] || "hold",
      importP: toNumber(raw.import_p !== undefined ? raw.import_p : raw.price),
      exportP: toNumber(raw.export_p !== undefined ? raw.export_p : raw.export_price),
      kw: toNumber(raw.kw),
      socStart: toNumber(raw.soc_start),
      socEnd: toNumber(raw.soc_end),
      toGrid: toNumber(raw.to_grid_kwh),
    };
  }

  /** The slots of today, and of tomorrow, as the card draws them. */
  _days(slots) {
    const days = new Map();
    for (const slot of slots) {
      const date = this._date(slot.start);
      if (!date) {
        continue;
      }
      const key = this._dayKey(date);
      if (!days.has(key)) {
        days.set(key, { key, date, slots: [] });
      }
      days.get(key).slots.push(slot);
    }
    return Array.from(days.values());
  }

  /** The calendar date of an instant, in the dashboard's own time zone. */
  _dayKey(date) {
    try {
      return new Intl.DateTimeFormat("en-CA", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        timeZone: this._timeZone(),
      }).format(date);
    } catch (err) {
      return date.toISOString().slice(0, 10);
    }
  }

  /** Consecutive slots at the same price, which is what a band is. */
  _bands(slots) {
    const bands = [];
    for (const slot of slots) {
      const last = bands[bands.length - 1];
      const samePrice = last
        && last.importP !== null
        && slot.importP !== null
        && Math.abs(last.importP - slot.importP) < 0.005;
      if (samePrice) {
        last.slots.push(slot);
        last.end = slot.end;
        if (last.exportP === null) {
          last.exportP = slot.exportP;
        }
      } else {
        bands.push({
          start: slot.start,
          end: slot.end,
          importP: slot.importP,
          exportP: slot.exportP,
          slots: [slot],
        });
      }
    }
    for (const band of bands) {
      band.action = this._dominantAction(band.slots);
      band.cssClass = ACTION_CLASSES[band.action] || "hold";
    }
    return bands;
  }

  /** The action most of a band's half hours agree on. */
  _dominantAction(slots) {
    const counts = new Map();
    for (const slot of slots) {
      counts.set(slot.action, (counts.get(slot.action) || 0) + 1);
    }
    let best = "hold";
    let bestCount = -1;
    for (const [action, count] of counts.entries()) {
      if (count > bestCount) {
        best = action;
        bestCount = count;
      }
    }
    return best;
  }

  /* ------------------------------------------------------------------ */
  /* Subscriptions                                                       */
  /* ------------------------------------------------------------------ */

  /** The entity ids the card watches. */
  _watchedEntities() {
    const ids = new Set();
    for (const name of Object.keys(DEFAULT_ENTITIES)) {
      const entityId = this._entity(name);
      if (entityId) {
        ids.add(entityId);
      }
    }
    for (const entityId of PLAN_ENTITIES) {
      ids.add(entityId);
    }
    return Array.from(ids);
  }

  /**
   * Follow the entities the card shows.
   *
   * `subscribeEntityStateChanges` is used when the frontend offers it, and
   * the `state_changed` event otherwise - which is every current version.
   */
  _subscribe() {
    if (this._subscribed || !this._hass || !this._hass.connection) {
      return;
    }
    const connection = this._hass.connection;
    const entityIds = this._watchedEntities();
    const wanted = new Set(entityIds);
    const handler = (payload) => {
      const entityId = payload && payload.entity_id
        ? payload.entity_id
        : payload && payload.data ? payload.data.entity_id : null;
      if (!entityId || !wanted.has(entityId)) {
        return;
      }
      this._update();
    };

    try {
      if (typeof connection.subscribeEntityStateChanges === "function") {
        const unsubscribe = connection.subscribeEntityStateChanges(handler, entityIds);
        this._unsubscribeFn = this._asUnsubscriber(unsubscribe);
      } else if (typeof connection.subscribeEvents === "function") {
        const unsubscribe = connection.subscribeEvents(handler, "state_changed");
        this._unsubscribeFn = this._asUnsubscriber(unsubscribe);
      } else {
        return;
      }
      this._subscribed = true;
    } catch (err) {
      // A card that cannot subscribe still shows the last known state.
      console.warn("FoxESS Agile: could not subscribe to state changes", err);
    }
  }

  /** The unsubscribe functions come back as a promise or a function. */
  _asUnsubscriber(unsubscribe) {
    if (typeof unsubscribe === "function") {
      return unsubscribe;
    }
    if (unsubscribe && typeof unsubscribe.then === "function") {
      return () => {
        Promise.resolve(unsubscribe).then((fn) => {
          if (typeof fn === "function") {
            fn();
          }
        }).catch(() => {});
      };
    }
    return () => {};
  }

  _unsubscribe() {
    if (this._unsubscribeFn) {
      try {
        this._unsubscribeFn();
      } catch (err) {
        // Nothing to do - the connection is going away anyway.
      }
      this._unsubscribeFn = null;
    }
    this._subscribed = false;
  }

  /* ------------------------------------------------------------------ */
  /* Drawing                                                             */
  /* ------------------------------------------------------------------ */

  _update() {
    const body = this.querySelector(".agile-body");
    if (!body) {
      return;
    }
    this._applyTheme();
    body.innerHTML = this._renderBody();
  }

  _applyTheme() {
    const dark = !!(this._hass
      && this._hass.themes
      && this._hass.themes.darkMode);
    this.dataset.theme = dark ? "dark" : "light";
  }

  _renderBody() {
    const mode = this._mode();
    const modeLabel = MODE_LABELS[mode] || mode;
    const title = (this._config && this._config.title) || "FoxESS Agile";
    const tariff = this._tariffText();

    const parts = [];
    parts.push(`
      <div class="agile-header">
        <div>
          <div class="agile-title">${escapeHtml(title)}</div>
          ${tariff ? `<div class="agile-tariff">${escapeHtml(tariff)}</div>` : ""}
        </div>
        <div class="agile-mode" data-mode="${escapeHtml(mode)}">${escapeHtml(modeLabel)}</div>
      </div>
    `);
    parts.push(this._renderStats());
    parts.push(this._renderNextAction());
    parts.push(this._renderTimeline());
    parts.push(this._renderDump());
    parts.push(this._renderForecast());
    parts.push(this._renderPeak());
    parts.push(this._renderSavings());
    parts.push(this._renderButtons(mode));
    return parts.join("");
  }

  _tariffText() {
    const importTariff = this._text(this._entity("active_tariff"));
    if (!importTariff) {
      return "";
    }
    const exportTariff = this._attribute(this._entity("active_tariff"), "export_tariff");
    const region = this._attribute(this._entity("active_tariff"), "region");
    const bits = [importTariff];
    if (exportTariff) {
      bits.push(`export ${exportTariff}`);
    }
    if (region) {
      bits.push(`region ${region}`);
    }
    return bits.join(" · ");
  }

  _renderStats() {
    const importRate = this._number(this._entity("import_rate"));
    const exportRate = this._number(this._entity("export_rate"));
    const soc = this._number(this._entity("battery_soc"));
    const socWidth = soc === null ? 0 : Math.max(0, Math.min(100, soc));

    return `
      <div class="agile-stats">
        <div class="agile-stat">
          <span class="agile-label">Import</span>
          <span class="agile-value">${escapeHtml(formatPence(importRate))}</span>
        </div>
        <div class="agile-stat">
          <span class="agile-label">Export</span>
          <span class="agile-value">${escapeHtml(formatPence(exportRate))}</span>
        </div>
        <div class="agile-stat agile-soc">
          <span class="agile-label">Battery</span>
          <span class="agile-value">${soc === null ? "—" : escapeHtml(`${soc.toFixed(0)}%`)}</span>
          <div class="agile-soc-bar">
            <div class="agile-soc-fill" style="width: ${socWidth.toFixed(1)}%"></div>
          </div>
        </div>
      </div>
    `;
  }

  _renderNextAction() {
    const next = this._text(this._entity("next_action"));
    if (!next) {
      return "";
    }
    return `<div class="agile-next">Next: ${escapeHtml(next)}</div>`;
  }

  _renderTimeline() {
    const slots = this._slots();
    if (!slots.length) {
      return `
        <div class="agile-section-title">Plan</div>
        <div class="agile-empty">No plan yet - the integration publishes one every few minutes.</div>
      `;
    }

    const banded = this._rateKind() === "banded";
    const days = this._days(slots);
    const now = new Date();

    const dayMarkup = days.map((day, dayIndex) => {
      const columns = banded ? this._bands(day.slots) : day.slots;
      const prices = columns
        .map((column) => column.importP)
        .filter((price) => price !== null);
      const max = prices.length ? Math.max(...prices) : null;
      const min = prices.length ? Math.min(...prices) : null;
      const cells = columns.map((column, index) => this._renderColumn(
        column, banded, max, min, now, index, columns.length));
      return `
        <div class="agile-day">
          <div class="agile-day-name">${escapeHtml(this._dayName(day, dayIndex))}</div>
          <div class="agile-slots${banded ? " banded" : ""}">${cells.join("")}</div>
        </div>
      `;
    }).join("");

    const legend = `
      <div class="agile-legend">
        <span><i class="agile-key hold"></i>hold</span>
        <span><i class="agile-key charge"></i>charge</span>
        <span><i class="agile-key discharge"></i>discharge</span>
      </div>
    `;

    return `
      <div class="agile-section-title"><span>Plan</span>${legend}</div>
      <div class="agile-timeline">${dayMarkup}</div>
    `;
  }

  /** One column of the timeline: a half hour, or a band. */
  _renderColumn(column, banded, max, min, now, index, total) {
    const price = column.importP;
    const height = this._barHeight(price, max, min);
    const current = this._isCurrent(column, now);
    const classes = ["agile-slot", column.cssClass];
    if (current) {
      classes.push("current");
    }

    // A band is wide enough for its price to be written under it; half an
    // hour is not.  There the price is only written under the columns that
    // are labelled, and the rest is in the tooltip, so the row of prices
    // does not turn into a smear.
    const labelled = banded || current || index % 4 === 0 || index === total - 1;
    const timeLabel = banded
      ? this._time(column.start)
      : this._slotTime(column, index, total, current);
    const priceLabel = labelled ? formatPence(price) : "";
    const title = this._slotTitle(column, banded);

    return `
      <div class="${classes.join(" ")}" title="${escapeHtml(title)}">
        <div class="agile-chart"><div class="agile-bar" style="height: ${height.toFixed(1)}%"></div></div>
        <div class="agile-slot-time">${escapeHtml(timeLabel)}</div>
        <div class="agile-slot-price">${escapeHtml(priceLabel)}</div>
      </div>
    `;
  }

  /** How tall the price bar is, as a percentage of the track. */
  _barHeight(price, max, min) {
    if (price === null || max === null) {
      return 4;
    }
    if (max === min) {
      return 60;
    }
    // From zero at the cheapest price to the full height at the dearest, so
    // the differences between prices are what the eye reads.
    const ratio = (price - min) / (max - min);
    return Math.max(6, Math.min(100, 6 + ratio * 94));
  }

  /** The time under a half-hourly column - every fourth one is labelled. */
  _slotTime(column, index, total, current) {
    if (current || index % 4 === 0 || index === total - 1) {
      return this._time(column.start);
    }
    return "·";
  }

  /** Whether this column is the one running now. */
  _isCurrent(column, now) {
    const start = this._date(column.start);
    const end = this._date(column.end);
    if (!start || !end) {
      return false;
    }
    return start <= now && now < end;
  }

  /** The tooltip on a column. */
  _slotTitle(column, banded) {
    const bits = [];
    if (banded) {
      const start = this._time(column.start);
      const end = this._time(column.end);
      bits.push(start && end ? `${start}–${end}` : start || end);
    } else {
      bits.push(this._time(column.start));
    }
    bits.push(`import ${formatPence(column.importP)}`);
    const exportP = toNumber(column.exportP);
    if (exportP !== null) {
      bits.push(`export ${formatPence(exportP)}`);
    }
    const kw = toNumber(column.kw);
    if (kw !== null && kw > 0) {
      bits.push(`${kw.toFixed(1)} kW`);
    }
    const socStart = toNumber(column.socStart);
    const socEnd = toNumber(column.socEnd);
    if (socStart !== null && socEnd !== null) {
      bits.push(`${socStart.toFixed(0)}% → ${socEnd.toFixed(0)}%`);
    }
    bits.push(String(column.action).replace(/_/g, " "));
    return bits.join(" · ");
  }

  /** The name of a day in the timeline. */
  _dayName(day, index) {
    const now = new Date();
    const todayKey = this._dayKey(now);
    const tomorrowKey = this._dayKey(new Date(now.getTime() + 24 * 60 * 60 * 1000));
    if (day.key === todayKey) {
      return "Today";
    }
    if (day.key === tomorrowKey) {
      return "Tomorrow";
    }
    if (index === 0) {
      return "Today";
    }
    return day.date.toLocaleDateString(undefined, { weekday: "long" });
  }

  _renderDump() {
    const decision = this._text(this._entity("dump_decision"));
    const reason = this._attribute(this._entity("dump_decision"), "reason");
    const dumpKwh = toNumber(this._attribute(this._entity("dump_decision"), "dump_kwh"));
    const surplusKwh = toNumber(this._attribute(this._entity("dump_decision"), "surplus_kwh"));
    const confidence = this._number(this._entity("dump_confidence"));

    if (!decision && reason === null) {
      return "";
    }

    const details = [];
    if (dumpKwh !== null) {
      details.push(`${formatNumber(dumpKwh, 2)} kWh into the grid`);
    }
    if (surplusKwh !== null) {
      details.push(`${formatNumber(surplusKwh, 2)} kWh of surplus`);
    }
    if (confidence !== null) {
      details.push(`forecast ${Math.round(confidence)}% trusted`);
    }

    return `
      <div class="agile-dump">
        <div class="agile-dump-head" data-decision="${escapeHtml(decision)}">${escapeHtml(decision || "dump")}</div>
        ${reason ? `<div class="agile-dump-reason">${escapeHtml(reason)}</div>` : ""}
        ${details.length ? `<div class="agile-dump-detail">${escapeHtml(details.join(" · "))}</div>` : ""}
      </div>
    `;
  }

  _renderForecast() {
    const today = this._number(this._entity("pv_today"));
    const tomorrow = this._number(this._entity("pv_tomorrow"));

    return `
      <div class="agile-section-title">Solar</div>
      <div class="agile-forecast">
        <div class="agile-forecast-item">
          <span class="agile-label">Today</span>
          <span class="agile-value">${escapeHtml(formatNumber(today, 2))} kWh</span>
        </div>
        <div class="agile-forecast-item">
          <span class="agile-label">Tomorrow</span>
          <span class="agile-value">${escapeHtml(formatNumber(tomorrow, 2))} kWh</span>
        </div>
      </div>
    `;
  }

  /**
   * The savings: what the plan says it is worth, and what the battery has
   * actually earned.
   *
   * The two are not the same and they are not meant to be.  The projected
   * figure is today's plan against doing nothing, and it moves as the plan
   * moves.  The realised figure is what the battery actually earned, worked
   * out from the meter's own readings a day or two later, and it does not
   * move at all - except when the day it is about has settled.
   */
  _renderPeak() {
    const start = this._attribute(this._entity("peak"), "start");
    const end = this._attribute(this._entity("peak"), "end");
    const price = toNumber(this._attribute(this._entity("peak"), "price_p"));
    const keptClear = this._attribute(this._entity("peak"), "kept_clear");
    const reason = this._attribute(this._entity("peak"), "reason");

    if (!start || !end) {
      return "";
    }

    const window = `${formatClock(start)}–${formatClock(end)}`;
    let note;
    if (keptClear) {
      note = "covered from the battery - the grid is not used";
    } else {
      note = reason || "the grid will make up the difference";
    }

    return `
      <div class="agile-section-title">Peak</div>
      <div class="agile-forecast agile-peak">
        <div class="agile-forecast-item">
          <span class="agile-label">${escapeHtml(window)}</span>
          <span class="agile-value">${escapeHtml(formatNumber(price, 2))}p</span>
        </div>
      </div>
      <div class="agile-note">${escapeHtml(note)}</div>
    `;
  }

  _renderSavings() {
    const projected = this._number(this._entity("estimated_saving"));
    const week = this._number(this._entity("saving_week"));
    const month = this._number(this._entity("saving_month"));
    const year = this._number(this._entity("saving_year"));

    return `
      <div class="agile-section-title">Savings</div>
      <div class="agile-forecast agile-savings">
        <div class="agile-forecast-item">
          <span class="agile-label">Projected</span>
          <span class="agile-value">${escapeHtml(formatPounds(projected))}</span>
        </div>
        <div class="agile-forecast-item">
          <span class="agile-label">This week</span>
          <span class="agile-value">${escapeHtml(formatPounds(week))}</span>
        </div>
        <div class="agile-forecast-item">
          <span class="agile-label">This month</span>
          <span class="agile-value">${escapeHtml(formatPounds(month))}</span>
        </div>
        <div class="agile-forecast-item">
          <span class="agile-label">This year</span>
          <span class="agile-value">${escapeHtml(formatPounds(year))}</span>
        </div>
      </div>
      <div class="agile-note">Realised: what the battery has actually earned, settled once the meter has been read.</div>
    `;
  }

  _renderButtons(mode) {
    // Apply writes to the inverter, so it is only offered when the
    // integration is in a mode where writing is allowed.  A dry run is a
    // promise that nothing is written for seven days, and a button that
    // writes must not sit next to the note that says so.
    const canApply = mode === "auto";
    const note = mode === "dry_run"
      ? "A dry run: the plan is worked out but nothing is written until it has run for seven days."
      : mode === "suggest"
        ? "Suggest only: the plan is worked out and nothing is written."
        : mode === "auto"
          ? "Automatic: the plan is written to the inverter as it changes."
          : "";

    return `
      <div class="agile-buttons">
        <button class="agile-btn" data-action="plan_now">Plan now</button>
        <button class="agile-btn primary" data-action="apply" ${canApply ? "" : "disabled"}>Apply</button>
        <button class="agile-btn" data-action="pause">Pause</button>
      </div>
      ${note ? `<div class="agile-note">${escapeHtml(note)}</div>` : ""}
    `;
  }

  /* ------------------------------------------------------------------ */
  /* The buttons                                                         */
  /* ------------------------------------------------------------------ */

  async _onClick(event) {
    const target = event.target && event.target.closest
      ? event.target.closest("[data-action]")
      : null;
    if (!target || !this._hass) {
      return;
    }
    const action = target.getAttribute("data-action");
    if (action === "plan_now") {
      await this._callService(this._service("plan_now"));
    } else if (action === "apply") {
      await this._callService(this._service("apply"));
    } else if (action === "pause") {
      await this._callService(this._service("set_mode"), { mode: "dry_run" });
    }
  }

  /** Call a service, given as "domain.service". */
  async _callService(service, data) {
    if (!service || !this._hass || typeof this._hass.callService !== "function") {
      return;
    }
    const [domain, name] = service.split(".", 2);
    if (!domain || !name) {
      return;
    }
    try {
      await this._hass.callService(domain, name, data || {}, {});
    } catch (err) {
      console.error(`FoxESS Agile: ${service} failed`, err);
    }
  }

  /* ------------------------------------------------------------------ */
  /* Odds and ends                                                       */
  /* ------------------------------------------------------------------ */

  /** A date from an ISO string, or null. */
  _date(value) {
    if (!value) {
      return null;
    }
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  /** The time of day, in the dashboard's own time zone. */
  _time(value) {
    const date = this._date(value);
    if (!date) {
      return "";
    }
    try {
      return new Intl.DateTimeFormat(this._locale(), {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
        timeZone: this._timeZone(),
      }).format(date);
    } catch (err) {
      return date.toTimeString().slice(0, 5);
    }
  }

  _locale() {
    const hass = this._hass;
    if (hass && hass.locale && hass.locale.language) {
      return hass.locale.language;
    }
    return undefined;
  }

  _timeZone() {
    const hass = this._hass;
    if (hass && hass.config && hass.config.time_zone) {
      return hass.config.time_zone;
    }
    return undefined;
  }

  _isPlainObject(value) {
    return !!value && typeof value === "object" && !Array.isArray(value);
  }

  /**
   * Whether a declared type names this card.
   *
   * Home Assistant resolves the element from the type but hands the card the
   * configuration unchanged, so the type arrives as "custom:foxess-agile-card".
   * Both that and the bare tag are this card.
   */
  _isThisCard(type) {
    const declared = String(type);
    const bare = declared.startsWith("custom:")
      ? declared.slice("custom:".length)
      : declared;
    return bare === CARD_TAG;
  }
}

if (!customElements.get(CARD_TAG)) {
  customElements.define(CARD_TAG, FoxESSAgileCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: CARD_TAG,
  name: "FoxESS Agile Scheduler",
  description: "The plan for the FoxESS inverter against Octopus prices.",
  preview: true,
});
