/* Apex Timing Sheet dashboard: live pitwall, comparison, strategy, history. */
(function () {
  "use strict";

  var CORNERS = ["fl", "fr", "rl", "rr"];
  var COLORS = ["#b7c4ff", "#f59e0b", "#4ade80", "#f472b6", "#38bdf8", "#c084fc", "#fb923c", "#a3e635"];

  var state = {
    view: "live",
    snapshot: null,
    focusId: null,
    showAi: true,
    names: { tracks: {}, cars: {} },
    trackKey: null,
    ws: null,
    retryDelay: 1000,
    traces: [],
    tracesSession: null,
    lastTraceFetch: 0,
    sessions: [],
    historySessionId: null,
    history: { session: null, laps: [] },
    historyFilter: "all",
    historyLoadedAt: 0,
    strategyDriverId: null,
    strategyTouched: false,
    race: {
      loaded: false,
      loading: false,
      options: null,
      selectedCars: {},
      lastError: "",
    },
  };

  var RACE_TOKEN_KEY = "acRaceAdminToken";

  function byId(id) { return document.getElementById(id); }

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function clamp(v, lo, hi) { return Math.min(hi, Math.max(lo, v)); }

  function fmtLap(ms) {
    if (!ms || ms <= 0) return "--:--.---";
    var total = Math.round(ms);
    var m = Math.floor(total / 60000);
    var s = Math.floor((total % 60000) / 1000);
    var milli = total % 1000;
    return m + ":" + (s < 10 ? "0" : "") + s + "." + String(milli).padStart(3, "0");
  }

  function fmtSector(ms) {
    if (!ms || ms <= 0) return "--.---";
    return (ms / 1000).toFixed(3);
  }

  function fmtNum(v, digits) {
    if (v === null || v === undefined || !isFinite(v)) return "—";
    return Number(v).toFixed(digits === undefined ? 1 : digits);
  }

  function tempClass(value, kind) {
    if (!value || value <= 0) return "";
    if (kind === "brake") {
      if (value >= 650) return "temp-critical";
      if (value >= 500) return "temp-hot";
      if (value >= 350) return "temp-warm";
      return "temp-optimal";
    }
    if (value >= 104) return "temp-critical";
    if (value >= 97) return "temp-hot";
    if (value >= 89) return "temp-warm";
    if (value >= 75) return "temp-optimal";
    return "muted";
  }

  var FALLBACK_TRACKS = {
    magione: { name: "Magione", country: "Italy" },
    ks_nordschleife: { name: "Nordschleife", country: "Germany" },
    ks_monza66: { name: "Monza 1966", country: "Italy" },
    ks_barcelona: { name: "Barcelona-Catalunya", country: "Spain" },
  };
  var FALLBACK_CARS = {
    a3dr_viper_rt10: "Dodge Viper SR RT/10 '93",
    ks_mazda_miata: "Mazda Miata NA",
    ks_nissan_skyline_r34: "Nissan Skyline GT-R R34",
  };

  function normalizeTrackKey(name) {
    var value = String(name || "").replace(/\\/g, "/");
    if (value.indexOf("..") !== -1) value = value.split("..").pop();
    value = value.replace(/^\/+|\/+$/g, "");
    if (value.indexOf("/") !== -1) value = value.split("/").pop();
    return value.toLowerCase();
  }

  function trackInfo(name) {
    var key = normalizeTrackKey(name);
    var tracks = state.names.tracks || {};
    if (tracks[key] && tracks[key].name) return tracks[key];
    var keys = Object.keys(tracks);
    for (var i = 0; i < keys.length; i += 1) {
      if (keys[i].toLowerCase() === key) return tracks[keys[i]];
    }
    return FALLBACK_TRACKS[key] || null;
  }

  function prettyTrack(name) {
    if (!name) return "Pitwall";
    var info = trackInfo(name);
    if (info && info.name) return info.name;
    return String(name).replace(/^ks_/, "").replace(/_/g, " ").replace(/\b\w/g, function (c) { return c.toUpperCase(); });
  }

  function trackTitleHtml(name) {
    var info = trackInfo(name);
    var label = info && info.name ? info.name : prettyTrack(name);
    var country = info && info.country ? info.country : "";
    return "<strong>" + esc(label) + "</strong>" +
      (country ? '<span class="track-country">' + esc(country) + "</span>" : "");
  }

  function formatCarName(name, year) {
    var clean = String(name || "").replace(/\s+I\s+/g, " ").replace(/\s+/g, " ").trim();
    if (year) {
      var yy = String(year % 100).padStart(2, "0");
      clean += " '" + yy;
    }
    return clean;
  }

  function carDisplay(model) {
    var raw = String(model || "");
    if (!raw) return "";
    var cars = state.names.cars || {};
    var key = raw.toLowerCase();
    if (cars[key] && cars[key].name) return formatCarName(cars[key].name, cars[key].year);
    if (cars[raw] && cars[raw].name) return formatCarName(cars[raw].name, cars[raw].year);
    if (FALLBACK_CARS[key]) return FALLBACK_CARS[key];
    return formatCarName(raw.replace(/^ks_|^a3dr_/, "").replace(/_/g, " ").replace(/\b\w/g, function (c) { return c.toUpperCase(); }));
  }

  function loadServerInfo() {
    return fetch("/api/server").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      if (!data) return;
      var btn = byId("join-server-btn");
      if (btn) {
        if (data.join_url) btn.href = data.join_url;
        if (data.address) btn.title = "Join " + data.address + " via Content Manager";
      }
      var discord = byId("discord-btn");
      if (discord) {
        if (data.discord_url) {
          discord.href = data.discord_url;
          discord.hidden = false;
        } else {
          discord.hidden = true;
        }
      }
    }).catch(function () { /* static fallback links remain */ });
  }

  function loadNames() {
    return fetch("/api/content/names").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      if (!data) return;
      state.names = data;
      if (state.snapshot) {
        renderHeader(state.snapshot);
        if (state.view === "live") {
          renderDrivers(connectedCars());
          renderInspector();
          ensureTrack(state.snapshot.session);
        }
        syncDriverSelects(connectedCars());
      }
    }).catch(function () { /* fallback names still work */ });
  }

  function connectedCars() {
    var snap = state.snapshot;
    if (!snap || !snap.cars) return [];
    return snap.cars.filter(function (car) { return car.is_connected !== false; });
  }

  function visibleCars() {
    return connectedCars().filter(function (car) { return state.showAi || !car.is_ai; });
  }

  function findCar(carId) {
    var cars = connectedCars();
    for (var i = 0; i < cars.length; i += 1) {
      if (String(cars[i].car_id) === String(carId)) return cars[i];
    }
    return null;
  }

  function carLabel(car) {
    var pos = car.position ? "P" + car.position + " — " : "";
    return pos + (car.driver_name || "car " + car.car_id) + (car.is_ai ? " [AI]" : "");
  }

  // ---------------------------------------------------------------- websocket

  function connect() {
    var proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    var ws = new WebSocket(proto + "//" + window.location.host + "/ws/live");
    state.ws = ws;
    ws.onopen = function () {
      state.retryDelay = 1000;
      byId("conn-dot").classList.add("is-live");
    };
    ws.onmessage = function (event) {
      try {
        var payload = JSON.parse(event.data);
        if (payload && payload.type === "state") onSnapshot(payload);
      } catch (err) { /* ignore malformed frame */ }
    };
    ws.onclose = function () {
      byId("conn-dot").classList.remove("is-live");
      byId("live-badge").classList.remove("is-live");
      byId("live-badge-text").textContent = "RECONNECTING";
      setTimeout(connect, state.retryDelay);
      state.retryDelay = Math.min(8000, state.retryDelay * 1.6);
    };
    ws.onerror = function () { try { ws.close(); } catch (err) { /* ignore */ } };
  }

  function onSnapshot(snapshot) {
    state.snapshot = snapshot;
    var cars = connectedCars();
    // Keep focus on a connected car; default to the first human.
    if (!state.focusId || !findCar(state.focusId)) {
      var human = cars.filter(function (c) { return !c.is_ai; })[0];
      state.focusId = human ? human.car_id : (cars.length ? cars[0].car_id : null);
    }
    renderHeader(snapshot);
    ensureTrack(snapshot.session);
    renderDrivers(cars);
    renderInspector();
    syncDriverSelects(cars);
    if (state.view === "compare") maybeFetchTraces(false);
    if (state.view === "strategy") renderStrategyFromSnapshot();
  }

  function renderHeader(snapshot) {
    var session = snapshot.session || {};
    var counts = snapshot.counts || { human: 0, ai: 0 };
    var total = counts.human + counts.ai;
    var tInfo = trackInfo(session.track);
    byId("track-title").innerHTML = trackTitleHtml(session.track);
    byId("map-track-name").textContent = prettyTrack(session.track) +
      (tInfo && tInfo.country ? " · " + tInfo.country : "") +
      (session.track_config ? " · " + session.track_config : "");
    byId("header-track-info").textContent =
      "TRACK " + (session.ambient_temp || 0) + "°C" +
      (session.road_temp ? " · ROAD " + session.road_temp + "°C" : "") +
      (session.name ? " · " + session.name : "");
    byId("live-badge-text").textContent = "LIVE TELEMETRY · " + counts.human + " HUMAN / " + counts.ai + " AI";
    byId("live-badge").className = "badge-status" + (total > 0 ? " is-live" : "");
    byId("slots-line").textContent = counts.human + " HUMAN · " + counts.ai + " AI";
    var clock = document.getElementById("map-clock");
    if (clock) {
      var elapsed = session.elapsed_ms || 0;
      var totalSec = Math.floor(elapsed / 1000);
      clock.textContent = "SESSION " + Math.floor(totalSec / 60) + ":" + String(totalSec % 60).padStart(2, "0");
    }
    document.title = prettyTrack(session.track) +
      (tInfo && tInfo.country ? " (" + tInfo.country + ")" : "") + " — AC Pitwall";
  }

  // --------------------------------------------------------------- track map

  function ensureTrack(session) {
    if (!session || !session.track || !window.TrackMap) return;
    var key = session.track + "|" + (session.track_config || "");
    if (key === state.trackKey) return;
    state.trackKey = key;
    var base = "/api/track/" + encodeURIComponent(session.track);
    var query = session.track_config ? "?config=" + encodeURIComponent(session.track_config) : "";
    var metaUrl = base + "/meta" + query;
    fetch(metaUrl).then(function (r) { return r.ok ? r.json() : null; }).then(function (meta) {
      if (!meta) return;
      var imageUrl = base + "/map.png?" +
        (session.track_config ? "config=" + encodeURIComponent(session.track_config) + "&" : "") +
        "t=" + Date.now();
      TrackMap.setTrack(meta, imageUrl);
    }).catch(function () { /* map is optional */ });
  }

  // ----------------------------------------------------------------- drivers

  function renderDrivers(cars) {
    var tbody = byId("drivers-tbody");
    var rows = cars.filter(function (car) { return state.showAi || !car.is_ai; });
    rows.sort(function (a, b) {
      var pa = a.position || 999, pb = b.position || 999;
      if (pa !== pb) return pa - pb;
      return (a.is_ai ? 1 : 0) - (b.is_ai ? 1 : 0);
    });
    if (window.TrackMap) {
      TrackMap.render(cars, state.focusId, true);
    }
    byId("map-empty").hidden = rows.length > 0;
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-row">No drivers connected</td></tr>';
      byId("session-best-line").textContent = "SESSION BEST: —";
      return;
    }
    var best = null;
    rows.forEach(function (car) {
      if (car.best_lap_ms && (!best || car.best_lap_ms < best.ms)) best = { ms: car.best_lap_ms, name: car.driver_name };
    });
    var html = "";
    rows.forEach(function (car) {
      var focus = String(car.car_id) === String(state.focusId);
      html +=
        '<tr data-car-id="' + car.car_id + '" class="' + (focus ? "is-focus " : "") + (car.is_ai ? "is-ai" : "") + '">' +
        '<td class="num">' + (car.position ? "P" + car.position : "—") + "</td>" +
        "<td>" + esc(car.driver_name || "car " + car.car_id) + (car.has_extended_telemetry ? ' <span class="mono-sm temp-optimal" title="LiveDashBridge telemetry">●</span>' : "") + "</td>" +
        '<td class="muted">' + esc(carDisplay(car.car_model)) + "</td>" +
        '<td class="num">' + Math.round(car.speed_kmh || 0) + " km/h</td>" +
        '<td class="num">' + Math.round(car.engine_rpm || 0) + "</td>" +
        '<td class="num">' + fmtLap(car.best_lap_ms) + "</td>" +
        "</tr>";
    });
    tbody.innerHTML = html;
    Array.prototype.forEach.call(tbody.querySelectorAll("tr[data-car-id]"), function (tr) {
      tr.addEventListener("click", function () {
        state.focusId = Number(tr.getAttribute("data-car-id"));
        renderDrivers(connectedCars());
        renderInspector();
        syncDriverSelects(connectedCars());
      });
    });
    byId("session-best-line").textContent = best
      ? "SESSION BEST: " + fmtLap(best.ms) + " (" + best.name + ")"
      : "SESSION BEST: —";
  }

  // --------------------------------------------------------------- inspector

  function setText(id, text) {
    var el = byId(id);
    if (el) el.textContent = text;
  }

  function wearClass(life) {
    if (life === null) return "";
    return life >= 86 ? " is-optimal" : life >= 50 ? " is-warm" : " is-critical";
  }

  function setPedals(car, ext) {
    var gas = ext ? clamp(car.gas || 0, 0, 1) : 0;
    var brake = ext ? clamp(car.brake || 0, 0, 1) : 0;
    byId("ins-gas-bar").style.height = (gas * 100) + "%";
    byId("ins-brake-bar").style.height = (brake * 100) + "%";
    setText("ins-gas-val", ext ? Math.round(gas * 100) + "%" : "—");
    setText("ins-brake-val", ext ? Math.round(brake * 100) + "%" : "—");
  }

  function setWheel(corner, life) {
    setText(corner + "-wear", life === null ? "—" : life.toFixed(0) + "%");
    var box = byId(corner + "-wear-box");
    if (box) box.className = "wheel-box wheel-" + corner + wearClass(life);
  }

  function renderInspector() {
    var car = findCar(state.focusId);
    if (!car) {
      setText("inspector-pos", "P—");
      setText("inspector-name", "No driver selected");
      setText("inspector-car", "");
      setText("inspector-source", "OFFLINE");
      byId("inspector-source").className = "badge-chip";
      setText("inspector-note", "Waiting for drivers on the server.");
      CORNERS.forEach(function (corner) {
        ["-surface", "-core", "-brake"].forEach(function (suffix) {
          var el = byId(corner + suffix);
          el.textContent = "—";
          el.className = "mono-md muted";
        });
        setWheel(corner, null);
        byId(corner + "-wear-box").className = "wheel-box wheel-" + corner;
      });
      setText("car-center-temp", "—");
      byId("car-center-temp").className = "mono-md muted";
      setPedals(car || {}, false);
      setText("ins-fuel", "—");
      setText("ins-fuel-max", "");
      byId("ins-fuel-bar").style.height = "0%";
      setText("ins-fuel-per-lap", "—");
      setText("ins-fuel-laps", "—");
      setText("ins-sectors", "—");
      return;
    }
    var ext = !!car.has_extended_telemetry;
    setText("inspector-pos", "P" + (car.position || "—"));
    setText("inspector-name", car.driver_name || "car " + car.car_id);
    setText("inspector-car", carDisplay(car.car_model));
    var src = byId("inspector-source");
    src.textContent = ext ? "BRIDGE LIVE" : (car.is_ai ? "AI · ACSP ONLY" : "ACSP ONLY");
    src.className = "badge-chip" + (ext ? " is-live" : "");
    setText("ins-speed", Math.round(car.speed_kmh || 0));
    setText("ins-gear", car.gear_label || "N");
    setText("ins-rpm", Math.round(car.engine_rpm || 0));
    setText("ins-laps", String(car.laps_completed || 0));
    setText("ins-last", fmtLap(car.last_lap_ms));
    setText("ins-engine", car.water_temp > 0 ? Math.round(car.water_temp) + " °C water" + (car.oil_temp > 0 ? " · " + Math.round(car.oil_temp) + " °C oil" : "") : "N/A");

    var coreSum = 0, coreCount = 0;
    CORNERS.forEach(function (corner, i) {
      var surface = ext && car.tyre_surface ? car.tyre_surface[i] : 0;
      var core = ext && car.tyre_temp ? car.tyre_temp[i] : 0;
      var brake = ext && car.brake_temp ? car.brake_temp[i] : 0;
      // AC's physics channel is remaining tyre condition: 100 = new, falling to 0.
      var wear = ext && car.tyre_wear ? car.tyre_wear[i] : null;
      var life = wear === null ? null : clamp(wear, 0, 100);
      var sEl = byId(corner + "-surface");
      sEl.textContent = surface > 0 ? fmtNum(surface, 0) + "°C" : "—";
      sEl.className = "mono-md " + tempClass(surface, "tyre");
      var cEl = byId(corner + "-core");
      cEl.textContent = core > 0 ? fmtNum(core, 0) + "°C" : "—";
      cEl.className = "mono-md " + tempClass(core, "tyre");
      var bEl = byId(corner + "-brake");
      bEl.textContent = brake > 0 ? fmtNum(brake, 0) + "°C" : "—";
      bEl.className = "mono-md " + tempClass(brake, "brake");
      setWheel(corner, life);
      if (core > 0) { coreSum += core; coreCount += 1; }
    });
    var avgCore = coreCount ? coreSum / coreCount : 0;
    setText("car-center-temp", avgCore > 0 ? fmtNum(avgCore, 0) + "°C" : "—");
    byId("car-center-temp").className = "mono-md " + (avgCore > 0 ? tempClass(avgCore, "tyre") : "muted");

    setPedals(car, ext);

    if (ext) {
      var fuel = car.fuel || 0;
      var maxFuel = car.max_fuel || 0;
      setText("ins-fuel", fmtNum(fuel, 1) + " L");
      setText("ins-fuel-max", maxFuel > 0 ? "/ " + fmtNum(maxFuel, 1) + " L" : "");
      byId("ins-fuel-bar").style.height = (maxFuel > 0 ? clamp(fuel / maxFuel * 100, 0, 100) : 0) + "%";
      setText("ins-fuel-per-lap", car.fuel_per_lap > 0 ? fmtNum(car.fuel_per_lap, 2) + " L" : "—");
      setText("ins-fuel-laps", car.fuel_per_lap > 0 ? fmtNum(fuel / car.fuel_per_lap, 1) : "—");
      var secs = (car.last_lap_sectors && car.last_lap_sectors.length) ? car.last_lap_sectors : (car.sectors || []);
      setText("ins-sectors", secs.length ? secs.map(function (ms) { return fmtSector(ms); }).join(" / ") : "—");
      setText("inspector-note", "");
    } else {
      setText("ins-fuel", "—");
      setText("ins-fuel-max", "");
      byId("ins-fuel-bar").style.height = "0%";
      setText("ins-fuel-per-lap", "—");
      setText("ins-fuel-laps", "—");
      setText("ins-sectors", "—");
      setText("inspector-note", car.is_ai
        ? "AI car: ACSP supplies position, speed, RPM, gear and lap times only — no tyre, fuel, pedal or sector telemetry."
        : "No LiveDashBridge telemetry from this driver. Basic ACSP timing is shown; run LiveDashBridge in-game for tyre, fuel and trace data.");
    }
  }

  // ----------------------------------------------------------------- selects

  function buildOptions(select, cars, selectedId) {
    var signature = cars.map(function (c) { return c.car_id + ":" + (c.driver_name || "") + ":" + (c.position || 0); }).join("|");
    if (select._sig !== signature) {
      select._sig = signature;
      var html = "";
      cars.forEach(function (car) {
        html += '<option value="' + car.car_id + '">' + esc(carLabel(car)) + "</option>";
      });
      if (!html) html = '<option value="">no drivers</option>';
      select.innerHTML = html;
    }
    if (selectedId !== null && selectedId !== undefined && findCar(selectedId)) {
      select.value = String(selectedId);
    }
  }

  function syncDriverSelects(cars) {
    var sorted = cars.slice().sort(function (a, b) { return (a.position || 999) - (b.position || 999); });
    // Comparison A/B
    var aSel = byId("driver-a-select");
    var bSel = byId("driver-b-select");
    var aSig = sorted.map(function (c) { return c.car_id + ":" + (c.driver_name || "") + ":" + (c.position || 0); }).join("|");
    if (aSel._sig !== aSig) {
      aSel._sig = aSig;
      var opts = sorted.map(function (c) {
        return '<option value="' + c.car_id + '">' + esc(carLabel(c)) + " (" + fmtLap(c.best_lap_ms) + ")</option>";
      }).join("") || '<option value="">no drivers</option>';
      aSel.innerHTML = opts;
      bSel.innerHTML = opts;
      var humans = sorted.filter(function (c) { return !c.is_ai; });
      var pool = humans.length >= 2 ? humans : sorted;
      aSel.value = pool[0] ? String(pool[0].car_id) : "";
      bSel.value = pool[1] ? String(pool[1].car_id) : (pool[0] ? String(pool[0].car_id) : "");
    }
    renderCompare();
    // Strategy driver
    var calc = byId("calc-driver");
    var oldVal = calc.value;
    buildOptions(calc, sorted, oldVal);
    if (!oldVal && sorted.length) calc.value = String(sorted[0].car_id);
    if (String(state.strategyDriverId) !== String(calc.value)) {
      state.strategyDriverId = calc.value ? Number(calc.value) : null;
      prefillStrategy();
    }
    renderStrategy();
  }

  // ---------------------------------------------------------------- compare

  function maybeFetchTraces(force) {
    var now = Date.now();
    if (!force && now - state.lastTraceFetch < 2500) { renderCompare(); return; }
    state.lastTraceFetch = now;
    fetch("/api/live/traces").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      if (!data) return;
      state.traces = data.traces || [];
      state.tracesSession = data.session_id;
      renderCompare();
    }).catch(function () { /* keep previous */ });
  }

  function traceFor(carId) {
    if (carId === null || carId === undefined || carId === "") return null;
    for (var i = 0; i < state.traces.length; i += 1) {
      if (String(state.traces[i].car_id) === String(carId)) return state.traces[i];
    }
    return null;
  }

  function traceMaxSpeed(trace, car) {
    var max = car && car.max_speed_kmh ? car.max_speed_kmh : 0;
    (trace || []).forEach(function (p) { if (p[2] > max) max = p[2]; });
    return max;
  }

  function polyline(points, cssClass, dashed) {
    if (!points.length) return "";
    var d = points.map(function (p, i) { return (i === 0 ? "M" : "L") + p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" ");
    return '<path d="' + d + '" fill="none" stroke="' + cssClass + '" stroke-width="2" vector-effect="non-scaling-stroke"' + (dashed ? ' stroke-dasharray="5 4"' : "") + "/>";
  }

  function chartGrid(width, height, rows, labels) {
    var out = "";
    for (var i = 0; i <= rows; i += 1) {
      var y = 12 + (height - 24) * i / rows;
      out += '<line x1="44" y1="' + y + '" x2="' + (width - 12) + '" y2="' + y + '" stroke="#24292c" stroke-width="1" vector-effect="non-scaling-stroke"/>';
      if (labels && labels[i] !== undefined) {
        out += '<text x="38" y="' + (y + 4) + '" text-anchor="end" font-size="10" fill="#9aa0ac" font-family="monospace">' + labels[i] + "</text>";
      }
    }
    return out;
  }

  function renderCompare() {
    if (state.view !== "compare") return;
    var aId = byId("driver-a-select").value;
    var bId = byId("driver-b-select").value;
    var carA = findCar(aId);
    var carB = findCar(bId);
    var trA = traceFor(aId);
    var trB = traceFor(bId);
    var traceA = trA ? trA.trace || [] : [];
    var traceB = trB ? trB.trace || [] : [];

    setText("legend-a", carA ? carA.driver_name || "A" : "A");
    setText("legend-b", carB ? carB.driver_name || "B" : "B");
    setText("col-a", carA ? (carA.driver_name || "A").split(" ")[0] : "A");
    setText("col-b", carB ? (carB.driver_name || "B").split(" ")[0] : "B");

    var lapA = carA ? (carA.best_lap_ms || carA.last_lap_ms || 0) : 0;
    var lapB = carB ? (carB.best_lap_ms || carB.last_lap_ms || 0) : 0;
    if (lapA && lapB) {
      var delta = (lapA - lapB) / 1000;
      setText("summary-delta", (delta > 0 ? "+" : "") + delta.toFixed(3) + " s");
    } else {
      setText("summary-delta", "—");
    }
    var topA = traceMaxSpeed(traceA, carA);
    var topB = traceMaxSpeed(traceB, carB);
    setText("summary-speed", (topA ? Math.round(topA) : "—") + " vs " + (topB ? Math.round(topB) : "—") + " km/h");
    setText("summary-trace", "A " + traceA.length + " pts · B " + traceB.length + " pts (live lap)");

    var maxDist = 0;
    traceA.concat(traceB).forEach(function (p) { if (p[1] > maxDist) maxDist = p[1]; });
    setText("compare-subtitle", maxDist > 0 ? "Lap distance 0 – " + Math.round(maxDist) + " m (live lap traces)" : "Waiting for distance-indexed lap traces from LiveDashBridge");

    // Speed chart
    var W = 900, H = 240;
    var maxSpeed = Math.max(60, topA, topB) * 1.05;
    var minSpeed = 0;
    function speedPts(trace) {
      return trace.map(function (p) {
        var x = 44 + clamp(p[1] / (maxDist || 1), 0, 1) * (W - 56);
        var y = 12 + (H - 24) * (1 - clamp((p[2] - minSpeed) / (maxSpeed - minSpeed), 0, 1));
        return [x, y];
      });
    }
    var speedSvg = chartGrid(W, H, 4, [Math.round(maxSpeed), Math.round(maxSpeed * 0.66), Math.round(maxSpeed * 0.33), "0"].reverse());
    speedSvg += polyline(speedPts(traceA), "#b7c4ff", false);
    speedSvg += polyline(speedPts(traceB), "#f59e0b", false);
    byId("speed-chart").innerHTML = speedSvg;
    setText("speed-range", Math.round(minSpeed) + " – " + Math.round(maxSpeed) + " km/h");

    // Input chart
    var IH = 200;
    function inputPts(trace, index) {
      return trace.map(function (p) {
        var x = 44 + clamp(p[1] / (maxDist || 1), 0, 1) * (W - 56);
        var y = 12 + (IH - 24) * (1 - clamp(p[index], 0, 1));
        return [x, y];
      });
    }
    var inputSvg = chartGrid(W, IH, 4, ["100", "75", "50", "25"].reverse());
    inputSvg += polyline(inputPts(traceA, 3), "#b7c4ff", false);
    inputSvg += polyline(inputPts(traceA, 4), "#7c8bb8", true);
    inputSvg += polyline(inputPts(traceB, 3), "#f59e0b", false);
    inputSvg += polyline(inputPts(traceB, 4), "#b45309", true);
    byId("input-chart").innerHTML = inputSvg;

    // Sector table
    var secA = (trA && trA.last_lap_sectors && trA.last_lap_sectors.length) ? trA.last_lap_sectors : (carA ? carA.last_lap_sectors || [] : []);
    var secB = (trB && trB.last_lap_sectors && trB.last_lap_sectors.length) ? trB.last_lap_sectors : (carB ? carB.last_lap_sectors || [] : []);
    var sbody = "";
    var bestSectorDelta = null;
    for (var i = 0; i < 3; i += 1) {
      var sa = secA[i] || 0;
      var sb = secB[i] || 0;
      var d = sa && sb ? (sa - sb) / 1000 : null;
      if (d !== null && (bestSectorDelta === null || Math.abs(d) > Math.abs(bestSectorDelta.d))) {
        bestSectorDelta = { index: i, d: d };
      }
      sbody +=
        "<tr><td>S" + (i + 1) + "</td>" +
        '<td class="num">' + fmtSector(sa) + "</td>" +
        '<td class="num">' + fmtSector(sb) + "</td>" +
        '<td class="num ' + (d === null ? "muted" : d < 0 ? "temp-optimal" : d > 0 ? "temp-critical" : "") + '">' + (d === null ? "—" : (d > 0 ? "+" : "") + d.toFixed(3)) + "</td></tr>";
    }
    byId("sector-tbody").innerHTML = sbody;

    var note;
    if (!carA || !carB) {
      note = "Select two drivers to compare.";
    } else if (!traceA.length || !traceB.length) {
      note = "Live lap traces need both drivers running LiveDashBridge and completing a lap. AI and non-bridge cars have timing only.";
    } else if (bestSectorDelta) {
      var faster = bestSectorDelta.d < 0 ? (carA.driver_name || "A") : (carB.driver_name || "B");
      var slower = bestSectorDelta.d < 0 ? (carB.driver_name || "B") : (carA.driver_name || "A");
      note = faster + " gains " + Math.abs(bestSectorDelta.d).toFixed(3) + " s on " + slower + " in Sector " + (bestSectorDelta.index + 1) + ". Top speed: " + Math.round(topA) + " vs " + Math.round(topB) + " km/h.";
    } else if (lapA && lapB) {
      note = "Lap delta " + ((lapA - lapB) / 1000).toFixed(3) + " s; sector splits appear once a lap completes with LiveDashBridge running.";
    } else {
      note = "Waiting for completed laps.";
    }
    setText("engineer-note", note);
  }

  // --------------------------------------------------------------- strategy

  function prefillStrategy() {
    var car = findCar(state.strategyDriverId);
    if (!car) return;
    var session = (state.snapshot && state.snapshot.session) || {};
    if (session.laps > 0) byId("calc-laps").value = session.laps;
    byId("calc-burn").value = car.fuel_per_lap > 0 ? Number(car.fuel_per_lap).toFixed(2) : "1.85";
    byId("calc-current").value = car.fuel > 0 ? Number(car.fuel).toFixed(1) : "22";
    byId("calc-lap-done").value = car.laps_completed || 0;
    state.strategyTouched = false;
  }

  function renderStrategyFromSnapshot() {
    var calc = byId("calc-driver");
    var car = findCar(calc.value || state.strategyDriverId);
    if (car && !state.strategyTouched) {
      // Live updates while the user has not overridden the fuel inputs.
      if (car.fuel > 0) byId("calc-current").value = Number(car.fuel).toFixed(1);
      byId("calc-lap-done").value = car.laps_completed || 0;
      if (car.fuel_per_lap > 0) byId("calc-burn").value = Number(car.fuel_per_lap).toFixed(2);
    }
    renderStrategy();
  }

  function renderStrategy() {
    if (state.view !== "strategy") return;
    var car = findCar(state.strategyDriverId);
    var total = Math.max(1, Number(byId("calc-laps").value) || 25);
    var burn = Math.max(0.01, Number(byId("calc-burn").value) || 1.85);
    var current = Math.max(0, Number(byId("calc-current").value) || 0);
    var done = clamp(Math.floor(Number(byId("calc-lap-done").value) || 0), 0, total);
    var pitLoss = Math.max(0, Number(byId("calc-pit-loss").value) || 18.5);
    var tank = car && car.max_fuel > 0 ? car.max_fuel : 45;
    var remaining = Math.max(0, total - done);
    var needed = burn * remaining;
    var add = Math.max(0, needed - current);
    var range = current / burn;
    var tankLaps = Math.max(1, Math.floor(tank / burn));
    var windowText = add > 0 ? "Lap " + Math.max(done + 1, Math.min(total, Math.ceil(range * 0.75) + done)) + " – " + Math.min(total, done + Math.floor(range)) : "No stop needed";

    setText("strategy-car", car ? (car.driver_name || "Driver") + " — " + carDisplay(car.car_model) + " · " + fmtNum(tank, 0) + " L tank" : "Select a driver");
    setText("out-needed", fmtNum(needed, 1) + " L");
    setText("out-add", (add > 0 ? "+" : "") + fmtNum(add, 1) + " L");
    setText("out-range", fmtNum(range, 1) + " laps");
    setText("out-window", windowText);
    setText("out-tank", fmtNum(tank, 0) + " L (" + tankLaps + " laps @ burn)");
    var wearValues = car && car.has_extended_telemetry && car.tyre_wear ? car.tyre_wear : [];
    var worstLife = wearValues.length && Math.max.apply(null, wearValues) > 0
      ? clamp(Math.min.apply(null, wearValues), 0, 100)
      : null;
    setText("out-wear", worstLife === null ? "—" : fmtNum(worstLife, 0) + " %");

    // Estimate average lap time from the driver's best/last lap or a default.
    var avgLapMs = car && (car.best_lap_ms || car.last_lap_ms) ? (car.best_lap_ms || car.last_lap_ms) : 80000;
    var wearPerLap = worstLife !== null && done > 0 ? Math.max(0.2, (100 - worstLife) / done) : 1.5;

    function totalTime(stops, boxLap) {
      var ms = avgLapMs * total + stops * pitLoss * 1000;
      // Running dry forces a slow lap; keep the comparison honest.
      return fmtLap(ms);
    }

    var strategies = [];
    if (add > 0 && done < total - 1) {
      var boxMid = clamp(Math.round(total * 0.55), done + 1, total - 1);
      var boxEarly = clamp(Math.floor(tankLaps * 0.8), done + 1, total - 1);
      var boxLate = clamp(Math.ceil(tankLaps * 0.95), done + 1, total - 1);
      var fuelAfterBox = function (boxLap) { return Math.max(0, burn * (total - boxLap)); };
      strategies.push({ name: "1-Stop Optimal", box: boxMid, add: fuelAfterBox(boxMid), life: Math.max(0, 100 - wearPerLap * (total - boxMid)), time: totalTime(1, boxMid) });
      strategies.push({ name: "1-Stop Undercut", box: boxEarly, add: fuelAfterBox(boxEarly), life: Math.max(0, 100 - wearPerLap * (total - boxEarly)), time: totalTime(1, boxEarly) });
      strategies.push({ name: "1-Stop Overcut", box: boxLate, add: fuelAfterBox(boxLate), life: Math.max(0, 100 - wearPerLap * (total - boxLate)), time: totalTime(1, boxLate) });
    }
    strategies.push({ name: "No Stop", box: null, add: 0, life: worstLife !== null ? Math.max(0, worstLife - wearPerLap * remaining) : null, time: totalTime(0, null) });
    var bestIdx = 0;
    strategies.forEach(function (s, idx) {
      if (s.name === "1-Stop Optimal") bestIdx = idx;
      if (add <= 0 && s.name === "No Stop") bestIdx = idx;
    });
    var chosen = strategies[bestIdx];
    setText("strategy-verdict", (chosen.name === "No Stop" ? "NO STOP" : "1-STOP OPTIMAL") + " · " + chosen.time);
    setText("strategy-subtitle", "Computed from current fuel, burn rate and tyre wear" + (worstLife !== null ? " (live bridge wear)" : " (assumed wear)"));
    setText("stint-label", "Race Stint Split (" + total + " Laps)");
    setText("stint-summary", chosen.box
      ? "Box Lap " + chosen.box + " · +" + fmtNum(chosen.add, 1) + " L + 4 Tires"
      : "No pit stop · " + fmtNum(needed, 1) + " L needed · " + fmtNum(current, 1) + " L onboard");

    var tbody = "";
    strategies.forEach(function (s) {
      tbody +=
        '<tr><td class="title-md">' + s.name + '</td><td class="num">' + (s.box ? "Lap " + s.box : "—") + '</td><td class="num">+' + fmtNum(s.add, 1) + ' L</td><td class="num">' + (s.life === null ? "—" : fmtNum(s.life, 0) + "%") + '</td><td class="num">' + s.time + "</td></tr>";
    });
    byId("strategy-tbody").innerHTML = tbody;

    var bar = byId("stint-bar");
    if (chosen.box) {
      var first = Math.max(1, chosen.box);
      var second = Math.max(0, total - first);
      bar.innerHTML =
        '<div class="stint-seg stint" style="flex:' + first + '">Stint 1 (L1–L' + first + ")</div>" +
        '<div class="stint-seg pit" style="flex:0 0 56px">PIT</div>' +
        '<div class="stint-seg stint" style="flex:' + Math.max(1, second) + '">Stint 2 (L' + (first + 1) + "–L" + total + ")</div>";
    } else {
      bar.innerHTML = '<div class="stint-seg stint" style="flex:1">No pit stop — full race on one set of tyres</div>';
    }
  }

  // ---------------------------------------------------------------- history

  function loadSessions(force) {
    return fetch("/api/sessions?limit=100").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      if (!data) return;
      state.sessions = data.sessions || [];
      var select = byId("session-select");
      var sig = state.sessions.map(function (s) { return s.id + ":" + s.lap_count; }).join("|");
      if (force || select._sig !== sig) {
        select._sig = sig;
        var current = state.historySessionId;
        select.innerHTML = state.sessions.map(function (s) {
          return '<option value="' + s.id + '">#' + s.id + " — " + esc(prettyTrack(s.track)) + " · " + new Date(s.started_at * 1000).toLocaleString() + (s.active ? " (live)" : "") + " · " + s.lap_count + " laps</option>";
        }).join("") || '<option value="">no sessions</option>';
        var exists = state.sessions.some(function (s) { return String(s.id) === String(current); });
        if (!exists && state.sessions.length) current = state.sessions[0].id;
        state.historySessionId = current;
        select.value = current === null ? "" : String(current);
      }
    }).catch(function () { /* ignore */ });
  }

  function loadHistory(sessionId) {
    if (!sessionId && sessionId !== 0) return Promise.resolve();
    return fetch("/api/sessions/" + sessionId + "/laps").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      if (!data) return;
      state.history = data;
      state.historyLoadedAt = Date.now();
      renderHistory();
    }).catch(function () { /* ignore */ });
  }

  function renderHistory() {
    if (state.view !== "history") return;
    var laps = (state.history && state.history.laps) || [];
    var session = state.history && state.history.session;
    setText("history-subtitle", session ? prettyTrack(session.track) + " · " + laps.length + " completed laps" : "Lap times by driver");
    if (!laps.length) {
      setText("hist-fastest", "—");
      setText("hist-clean", "—");
      setText("hist-total", "0");
      byId("lap-chart").innerHTML = "";
      byId("lap-log-tbody").innerHTML = '<tr><td colspan="7" class="empty-row">No completed laps in this session yet</td></tr>';
      byId("history-legend").innerHTML = "";
      return;
    }
    var fastest = null;
    var clean = 0;
    var drivers = [];
    laps.forEach(function (lap) {
      if (!fastest || lap.lap_time_ms < fastest.lap_time_ms) fastest = lap;
      if (!lap.cuts) clean += 1;
      if (drivers.indexOf(lap.driver_name) === -1) drivers.push(lap.driver_name);
    });
    setText("hist-fastest", fmtLap(fastest.lap_time_ms) + " (" + (fastest.driver_name || "—") + ")");
    setText("hist-clean", Math.round(clean / laps.length * 100) + "%");
    setText("hist-total", String(laps.length));

    // Driver filter
    var filter = byId("driver-filter");
    var sig = drivers.join("|");
    if (filter._sig !== sig) {
      filter._sig = sig;
      filter.innerHTML = '<option value="all">All Drivers</option>' + drivers.map(function (d) {
        return '<option value="' + esc(d) + '">' + esc(d) + "</option>";
      }).join("");
    }
    if (filter.value !== "all" && drivers.indexOf(filter.value) === -1) filter.value = "all";
    state.historyFilter = filter.value;

    // Progression chart
    var W = 900, H = 280;
    var series = {};
    var lapCounter = {};
    laps.forEach(function (lap) {
      var name = lap.driver_name || "Driver " + lap.car_id;
      lapCounter[name] = (lapCounter[name] || 0) + 1;
      if (!series[name]) series[name] = [];
      series[name].push({ lap: lapCounter[name], ms: lap.lap_time_ms, cuts: lap.cuts });
    });
    var vals = laps.map(function (l) { return l.lap_time_ms; });
    var minV = Math.min.apply(null, vals), maxV = Math.max.apply(null, vals);
    var pad = Math.max(300, (maxV - minV) * 0.15);
    var lo = Math.max(0, minV - pad), hi = maxV + pad;
    var maxLap = 1;
    Object.keys(series).forEach(function (name) {
      series[name].forEach(function (pt) { if (pt.lap > maxLap) maxLap = pt.lap; });
    });
    var svg = chartGrid(W, H, 4, [fmtLap(hi), fmtLap(lo + (hi - lo) * 0.66), fmtLap(lo + (hi - lo) * 0.33), fmtLap(lo)]);
    var legend = "";
    Object.keys(series).forEach(function (name, idx) {
      var color = COLORS[idx % COLORS.length];
      var pts = series[name].map(function (pt) {
        var x = 54 + (maxLap > 1 ? (pt.lap - 1) / (maxLap - 1) : 0.5) * (W - 70);
        var y = 16 + (H - 32) * (1 - clamp((pt.ms - lo) / (hi - lo || 1), 0, 1));
        return [x, y, pt.cuts];
      });
      svg += polyline(pts, color, false);
      pts.forEach(function (p) {
        if (p[2]) {
          svg += '<circle cx="' + p[0].toFixed(1) + '" cy="' + p[1].toFixed(1) + '" r="4" fill="#f87171" stroke="#101416" stroke-width="1"/>';
        }
      });
      legend += '<span class="label-sm"><span class="swatch" style="background:' + color + '"></span>' + esc(name) + "</span>";
    });
    byId("lap-chart").innerHTML = svg;
    byId("history-legend").innerHTML = legend;

    // Lap log
    var logRows = laps.slice().reverse().filter(function (lap) {
      return state.historyFilter === "all" || lap.driver_name === state.historyFilter;
    });
    if (logRows.length > 120) logRows = logRows.slice(0, 120);
    // Number laps per driver in chronological order.
    var numbers = {};
    laps.forEach(function (lap) {
      var key = (lap.driver_name || "car" + lap.car_id) + ":" + lap.created_at + ":" + lap.lap_time_ms;
      numbers[key] = (numbers[(lap.driver_name || "car" + lap.car_id)] || 0) + 1;
      numbers[(lap.driver_name || "car" + lap.car_id)] = numbers[key];
    });
    var html = "";
    logRows.forEach(function (lap) {
      var secs = lap.sectors || [];
      html +=
        "<tr>" +
        '<td class="num">' + (numbers[(lap.driver_name || "car" + lap.car_id) + ":" + lap.created_at + ":" + lap.lap_time_ms] || "—") + "</td>" +
        "<td>" + esc(lap.driver_name || "—") + "</td>" +
        '<td class="num">' + fmtLap(lap.lap_time_ms) + "</td>" +
        '<td class="num">' + (secs[0] ? fmtSector(secs[0]) : "—") + "</td>" +
        '<td class="num">' + (secs[1] ? fmtSector(secs[1]) : "—") + "</td>" +
        '<td class="num">' + (secs[2] ? fmtSector(secs[2]) : "—") + "</td>" +
        '<td class="' + (lap.cuts ? "temp-critical" : "temp-optimal") + '">' + (lap.cuts ? "Cut ×" + lap.cuts : "Clean") + "</td>" +
        "</tr>";
    });
    byId("lap-log-tbody").innerHTML = html || '<tr><td colspan="7" class="empty-row">No laps for this filter</td></tr>';
  }

  // ------------------------------------------------------------------- race control

  function raceStatus(message, cls) {
    var el = byId("race-status");
    if (!el) return;
    el.textContent = message;
    el.classList.toggle("is-error", cls === "is-error");
    el.classList.toggle("is-ok", cls === "is-ok");
  }

  function raceSelectedIds() {
    var out = [];
    Object.keys(state.race.selectedCars).forEach(function (id) {
      if (state.race.selectedCars[id]) out.push(id);
    });
    return out;
  }

  function raceTrack() {
    if (!state.race.options) return null;
    var index = Number(byId("race-track").value);
    return state.race.options.tracks[index] || null;
  }

  function racePitboxes() {
    var t = raceTrack();
    return t && t.pitboxes ? Number(t.pitboxes) : 24;
  }

  function filterRaceCars() {
    var q = String(byId("race-car-search").value || "").trim().toLowerCase();
    Array.prototype.forEach.call(document.querySelectorAll("#race-car-list .race-car-item"), function (el) {
      var hay = String(el.getAttribute("data-search") || "").toLowerCase();
      el.classList.toggle("is-hidden", q !== "" && hay.indexOf(q) === -1);
    });
  }

  function renderRaceCars() {
    var opt = state.race.options;
    var list = byId("race-car-list");
    if (!opt || !list) return;
    var pitboxes = racePitboxes();
    var ids = raceSelectedIds();
    while (ids.length > pitboxes) {
      delete state.race.selectedCars[ids.pop()];
    }
    ids = raceSelectedIds();
    var html = "";
    opt.cars.forEach(function (car) {
      var checked = !!state.race.selectedCars[car.id];
      var search = (car.name + " " + car.id + " " + (car.brand || "")).toLowerCase();
      html +=
        '<label class="race-car-item' + (checked ? " is-selected" : "") + '" data-car-id="' + esc(car.id) + '" data-search="' + esc(search) + '">' +
        '<input type="checkbox" value="' + esc(car.id) + '"' + (checked ? " checked" : "") +
        ((ids.length >= pitboxes && !checked) ? " disabled" : "") + ">" +
        '<span class="race-car-text"><span class="race-car-name">' + esc(car.name) + '</span><span class="race-car-id">' + esc(car.id) + "</span></span>" +
        "</label>";
    });
    list.innerHTML = html;
    byId("race-car-count").textContent = String(ids.length);
    byId("race-car-note").textContent = ids.length + " of " + opt.cars.length + " cars selected · " +
      pitboxes + " pit boxes available on this layout (at most " + pitboxes + " cars selectable).";
    filterRaceCars();
  }

  function raceTrackChanged(initial) {
    var opt = state.race.options;
    if (!opt) return;
    var t = raceTrack();
    if (!t) return;
    var maxEl = byId("race-max-players");
    maxEl.max = String(t.pitboxes);
    var current = opt.current || {};
    var value = initial
      ? Math.min(current.max_clients || 6, t.pitboxes)
      : Number(maxEl.value || 1);
    value = clamp(Math.round(value || 1), 1, t.pitboxes);
    maxEl.value = String(value);
    byId("race-pit-note").textContent = t.pitboxes + " pit boxes on this layout";
    byId("race-track-meta").textContent =
      t.name + (t.country ? " · " + t.country : "") + (t.length ? " · " + t.length + " m" : "") +
      " · " + t.pitboxes + " pit boxes";
    renderRaceCars();
  }

  function updateRaceSessionStyles() {
    [["practice", "race-practice-on"], ["qualify", "race-qualify-on"], ["race", "race-race-on"]].forEach(function (pair) {
      var on = byId(pair[1]).checked;
      var box = document.querySelector('.race-session[data-session="' + pair[0] + '"]');
      if (!box) return;
      box.classList.toggle("is-disabled", !on);
      Array.prototype.forEach.call(box.querySelectorAll('input[type="number"]'), function (input) {
        input.disabled = !on;
      });
    });
  }

  function renderRaceOptions() {
    var opt = state.race.options;
    if (!opt) return;
    var current = opt.current || {};
    var select = byId("race-track");
    select.innerHTML = "";
    var chosen = 0;
    opt.tracks.forEach(function (t, index) {
      var option = document.createElement("option");
      option.value = String(index);
      option.textContent = t.name + (t.country ? " — " + t.country : "") + " · " + t.pitboxes + " pits";
      select.appendChild(option);
      if (t.track === current.track && t.config === (current.track_config || "")) chosen = index;
    });
    select.value = String(chosen);

    var selected = {};
    (current.cars || []).forEach(function (id) {
      if (opt.cars.some(function (car) { return car.id === id; })) selected[id] = true;
    });
    if (!Object.keys(selected).length && opt.cars.length) selected[opt.cars[0].id] = true;
    state.race.selectedCars = selected;

    var defaults = opt.defaults || {};
    if (defaults.practice) {
      byId("race-practice-minutes").value = String(defaults.practice.minutes || 3);
    }
    if (defaults.qualify) {
      byId("race-qualify-minutes").value = String(defaults.qualify.minutes || 3);
    }
    if (defaults.race) {
      byId("race-race-laps").value = String(defaults.race.laps || 5);
      byId("race-race-wait").value = String(defaults.race.wait_time === undefined ? 60 : defaults.race.wait_time);
    }
    byId("race-current").textContent = current.track
      ? ("LIVE: " + current.track + (current.track_config ? " / " + current.track_config : "") + " · " + (current.cars || []).join(", "))
      : "No active server configuration";
    raceTrackChanged(true);
    updateRaceSessionStyles();
    raceStatus("Ready", "");
  }

  function loadRaceOptions(force) {
    if (state.race.loading) return;
    if (state.race.options && !force) return;
    state.race.loading = true;
    raceStatus("Loading track and car list…", "");
    fetch("/api/race/options")
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (data) {
        state.race.options = data;
        state.race.loaded = true;
        state.race.loading = false;
        renderRaceOptions();
      })
      .catch(function (err) {
        state.race.loading = false;
        raceStatus("Could not load options: " + err.message, "is-error");
      });
  }

  function racePayload() {
    var opt = state.race.options;
    var t = raceTrack();
    return {
      track: t ? t.track : "",
      track_config: t ? t.config : "",
      cars: raceSelectedIds(),
      max_players: Number(byId("race-max-players").value || 0),
      sessions: {
        practice: {
          enabled: byId("race-practice-on").checked,
          minutes: Number(byId("race-practice-minutes").value || 0),
        },
        qualify: {
          enabled: byId("race-qualify-on").checked,
          minutes: Number(byId("race-qualify-minutes").value || 0),
        },
        race: {
          enabled: byId("race-race-on").checked,
          laps: Number(byId("race-race-laps").value || 0),
          wait_time: Number(byId("race-race-wait").value || 0),
        },
      },
    };
  }

  function launchRace(force) {
    if (!state.race.options) {
      raceStatus("Options are still loading…", "is-error");
      return;
    }
    var token = String(byId("race-token").value || "").trim();
    if (!token) {
      raceStatus("Enter the admin token first.", "is-error");
      byId("race-token").focus();
      return;
    }
    var payload = racePayload();
    if (!payload.cars.length) {
      raceStatus("Select at least one car.", "is-error");
      return;
    }
    if (!payload.sessions.practice.enabled && !payload.sessions.qualify.enabled && !payload.sessions.race.enabled) {
      raceStatus("Enable at least one session.", "is-error");
      return;
    }
    try { localStorage.setItem(RACE_TOKEN_KEY, token); } catch (e) { /* ignore */ }
    var button = byId("race-launch-btn");
    button.disabled = true;
    raceStatus(force ? "Restarting server anyway…" : "Stopping server, writing config, starting…", "");
    var url = "/api/race/launch" + (force ? "?force=true" : "");
    fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Race-Token": token },
      body: JSON.stringify(payload),
    })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (body) {
          return { ok: response.ok, status: response.status, body: body };
        });
      })
      .then(function (result) {
        if (result.ok) {
          raceStatus("Launched. Opening Live Pitwall…", "is-ok");
          window.setTimeout(function () { window.location.assign("/"); }, 700);
          return;
        }
        var detail = result.body && result.body.detail ? result.body.detail : ("HTTP " + result.status);
        if (result.status === 409 && !force) {
          button.disabled = false;
          if (window.confirm(detail + "\n\nLaunch anyway?")) {
            launchRace(true);
          } else {
            raceStatus("Cancelled — server left running.", "");
          }
          return;
        }
        button.disabled = false;
        raceStatus(detail, "is-error");
      })
      .catch(function (err) {
        button.disabled = false;
        raceStatus("Launch failed: " + err.message, "is-error");
      });
  }

  // ------------------------------------------------------------------- views

  function setView(view) {
    state.view = view;
    Array.prototype.forEach.call(document.querySelectorAll(".view-tab"), function (tab) {
      tab.classList.toggle("is-active", tab.getAttribute("data-view") === view);
    });
    ["live", "race", "compare", "strategy", "history"].forEach(function (name) {
      byId("view-" + name).hidden = name !== view;
    });
    if (view === "race") loadRaceOptions(false);
    if (view === "compare") maybeFetchTraces(true);
    if (view === "strategy") { renderStrategy(); }
    if (view === "history") { loadSessions(true).then(function () { loadHistory(state.historySessionId); }); }
  }

  // -------------------------------------------------------------------- init

  function init() {
    // View tabs
    Array.prototype.forEach.call(document.querySelectorAll(".view-tab"), function (tab) {
      tab.addEventListener("click", function () { setView(tab.getAttribute("data-view")); });
    });
    byId("show-ai").addEventListener("change", function () {
      state.showAi = this.checked;
      renderDrivers(connectedCars());
    });
    byId("driver-a-select").addEventListener("change", renderCompare);
    byId("driver-b-select").addEventListener("change", renderCompare);
    byId("calc-driver").addEventListener("change", function () {
      state.strategyDriverId = this.value ? Number(this.value) : null;
      prefillStrategy();
      renderStrategy();
    });
    ["calc-laps", "calc-burn", "calc-current", "calc-lap-done", "calc-pit-loss"].forEach(function (id) {
      byId(id).addEventListener("input", function () {
        state.strategyTouched = true;
        renderStrategy();
      });
    });
    byId("session-select").addEventListener("change", function () {
      state.historySessionId = this.value ? Number(this.value) : null;
      loadHistory(state.historySessionId);
    });
    byId("history-refresh").addEventListener("click", function () {
      loadSessions(true).then(function () { loadHistory(state.historySessionId); });
    });
    byId("driver-filter").addEventListener("change", function () {
      state.historyFilter = this.value;
      renderHistory();
    });

    // Race Control
    try {
      var savedToken = localStorage.getItem(RACE_TOKEN_KEY);
      if (savedToken) byId("race-token").value = savedToken;
    } catch (e) { /* ignore */ }
    byId("race-track").addEventListener("change", function () { raceTrackChanged(false); });
    byId("race-max-players").addEventListener("change", function () {
      var t = raceTrack();
      if (!t) return;
      this.value = String(clamp(Math.round(Number(this.value) || 1), 1, t.pitboxes));
    });
    byId("race-cars-clear").addEventListener("click", function () {
      state.race.selectedCars = {};
      renderRaceCars();
    });
    byId("race-car-search").addEventListener("input", filterRaceCars);
    byId("race-car-list").addEventListener("change", function (ev) {
      var target = ev.target;
      if (!target || target.type !== "checkbox") return;
      var item = target.parentElement;
      var id = item ? item.getAttribute("data-car-id") : "";
      if (!id) return;
      if (target.checked) {
        if (raceSelectedIds().length >= racePitboxes()) {
          target.checked = false;
          raceStatus("This layout has room for at most " + racePitboxes() + " cars.", "is-error");
          return;
        }
        state.race.selectedCars[id] = true;
      } else {
        delete state.race.selectedCars[id];
      }
      renderRaceCars();
    });
    ["race-practice-on", "race-qualify-on", "race-race-on"].forEach(function (id) {
      byId(id).addEventListener("change", updateRaceSessionStyles);
    });
    byId("race-launch-btn").addEventListener("click", function () { launchRace(false); });
    updateRaceSessionStyles();

    if (window.TrackMap) TrackMap.init(byId("track-canvas"));

    // Keyboard row navigation.
    document.addEventListener("keydown", function (ev) {
      if (state.view !== "live") return;
      if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
      var rows = visibleCars();
      if (!rows.length) return;
      var idx = -1;
      for (var i = 0; i < rows.length; i += 1) {
        if (String(rows[i].car_id) === String(state.focusId)) { idx = i; break; }
      }
      idx += ev.key === "ArrowDown" ? 1 : -1;
      idx = (idx + rows.length) % rows.length;
      state.focusId = rows[idx].car_id;
      renderDrivers(connectedCars());
      renderInspector();
      ev.preventDefault();
    });

    // Periodic refresh for the comparison traces while visible.
    setInterval(function () {
      if (state.view === "compare") maybeFetchTraces(false);
    }, 3000);
    // Periodic history refresh: follow the active session.
    setInterval(function () {
      if (state.view !== "history") return;
      if (Date.now() - state.historyLoadedAt < 4000) return;
      loadSessions(false).then(function () { loadHistory(state.historySessionId); });
    }, 5000);

    loadServerInfo();
    loadNames();
    connect();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
