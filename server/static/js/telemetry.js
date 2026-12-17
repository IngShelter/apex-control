/* Right-hand telemetry cluster for the focused driver. */
(function () {
  "use strict";

  var el = {};
  var fuelByCar = {};
  var historyByCar = {};

  function byId(id) {
    return document.getElementById(id);
  }

  function pct(value) {
    return Math.round(Math.min(1, Math.max(0, value || 0)) * 100);
  }

  function fmtLitres(value) {
    if (!value || value <= 0) return "\u2014";
    return value.toFixed(1);
  }

  function fmtLap(ms) {
    if (ms === null || ms === undefined || ms <= 0) return "\u2014";
    var totalSeconds = ms / 1000;
    var minutes = Math.floor(totalSeconds / 60);
    var seconds = totalSeconds - minutes * 60;
    return minutes + ":" + (seconds < 10 ? "0" : "") + seconds.toFixed(3);
  }

  function tyreClass(temp) {
    if (!temp || temp <= 0) return "";
    if (temp < 65) return "is-cold";
    if (temp <= 95) return "is-optimal";
    if (temp <= 105) return "is-hot";
    return "is-critical";
  }

  function setBar(element, ratio) {
    if (element) element.style.width = pct(ratio) + "%";
  }

  /**
   * Fuel-per-lap is measured, not guessed: we sample the tank whenever the lap
   * counter moves and keep a short rolling average.
   */
  function trackConsumption(car) {
    var state = fuelByCar[car.car_id];
    if (!state) {
      state = fuelByCar[car.car_id] = {
        laps: car.laps_completed || 0,
        lastFuel: car.fuel || 0,
        perLap: 0,
      };
      return state.perLap;
    }
    if (car.laps_completed > state.laps && car.fuel > 0 && state.lastFuel > 0) {
      var delta = state.lastFuel - car.fuel;
      var laps = car.laps_completed - state.laps;
      if (delta > 0 && laps > 0) {
        var sample = delta / laps;
        state.perLap = state.perLap > 0 ? state.perLap * 0.7 + sample * 0.3 : sample;
      }
      state.laps = car.laps_completed;
    }
    if (car.fuel > 0) state.lastFuel = car.fuel;
    return state.perLap;
  }

  function renderTyres(temps) {
    ["fl", "fr", "rl", "rr"].forEach(function (corner, index) {
      var node = el.tyres.querySelector('[data-corner="' + corner + '"]');
      if (!node) return;
      var temp = temps && temps[index] ? temps[index] : 0;
      node.className = "tyre " + tyreClass(temp);
      node.querySelector(".temp").textContent = temp > 0 ? temp.toFixed(0) + "\u00b0C" : "\u2014";
    });
  }

  function shorten(value) {
    return value > 999 ? "999" : String(value);
  }

  var Telemetry = {
    init: function () {
      el.speed = byId("t-speed");
      el.gear = byId("t-gear");
      el.rpm = byId("t-rpm-fill");
      el.gas = byId("t-gas");
      el.gasFill = byId("t-gas-fill");
      el.brake = byId("t-brake");
      el.brakeFill = byId("t-brake-fill");
      el.tyres = byId("t-tyres");
      el.fuel = byId("t-fuel");
      el.fuelMax = byId("t-fuel-max");
      el.fuelFill = byId("t-fuel-fill");
      el.fuelLaps = byId("t-fuel-laps");
      el.clientBadge = byId("client-badge");
      el.laps = byId("t-laps");
      Telemetry.clear();
    },

    clear: function () {
      if (!el.speed) return;
      el.speed.textContent = "0";
      el.gear.textContent = "\u2014";
      el.rpm.style.width = "0%";
      el.gas.textContent = "0%";
      el.brake.textContent = "0%";
      setBar(el.gasFill, 0);
      setBar(el.brakeFill, 0);
      renderTyres([0, 0, 0, 0]);
      el.fuel.textContent = "\u2014";
      el.fuelMax.textContent = "L";
      setBar(el.fuelFill, 0);
      el.fuelLaps.textContent = "Laps remaining: \u2014";
      el.clientBadge.hidden = true;
      el.laps.textContent = "\u2014";
      fuelByCar = {};
      historyByCar = {};
    },

    /** @param {object|null} car focused car snapshot from /ws/live or replay frames */
    update: function (car) {
      if (!el.speed) return;
      if (!car) {
        Telemetry.clear();
        return;
      }

      el.speed.textContent = shorten(Math.round(car.speed_kmh || 0));
      el.gear.textContent = car.gear_label || String(car.gear || "\u2014");
      el.rpm.style.width = Math.min(100, ((car.engine_rpm || 0) / 8000) * 100).toFixed(1) + "%";

      var gasRatio = car.has_extended_telemetry ? car.gas : 0;
      var brakeRatio = car.has_extended_telemetry ? car.brake : 0;
      el.gas.textContent = pct(gasRatio) + "%";
      el.brake.textContent = pct(brakeRatio) + "%";
      setBar(el.gasFill, gasRatio);
      setBar(el.brakeFill, brakeRatio);

      renderTyres(car.tyre_temp || [0, 0, 0, 0]);

      var fuel = car.fuel || 0;
      var maxFuel = car.max_fuel || 0;
      el.fuel.textContent = fuel > 0 ? fmtLitres(fuel) : "\u2014";
      el.fuelMax.textContent = maxFuel > 0 ? "/ " + fmtLitres(maxFuel) + " L" : "L";
      setBar(el.fuelFill, maxFuel > 0 ? fuel / maxFuel : 0);

      var perLap = trackConsumption(car);
      if (fuel > 0 && perLap > 0) {
        var laps = Math.floor(fuel / perLap);
        el.fuelLaps.textContent = "Laps remaining: ~" + laps + " (" + perLap.toFixed(2) + " L/lap)";
      } else {
        el.fuelLaps.textContent = "Laps remaining: \u2014";
      }

      el.clientBadge.hidden = !!car.has_extended_telemetry;

      var parts = [];
      if (car.laps_completed) parts.push(car.laps_completed + " laps");
      if (car.best_lap_ms) parts.push("best " + fmtLap(car.best_lap_ms));
      if (car.last_lap_ms) parts.push("last " + fmtLap(car.last_lap_ms));
      el.laps.textContent = parts.length ? parts.join(" \u00b7 ") : "\u2014";

      historyByCar[car.car_id] = car;
    },
  };

  window.Telemetry = Telemetry;
})();
