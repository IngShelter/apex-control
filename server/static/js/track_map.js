/* Track minimap: map.png (or the generated SVG) plus live car markers. */
(function () {
  "use strict";

  var HUMAN_COLORS = ["#22d3ee", "#f5d90a", "#ff7ab6", "#7cf5a0", "#a98bff", "#ff9f43"];

  var TrackMap = {
    canvas: null,
    ctx: null,
    meta: null,
    image: null,
    imageUrl: null,
    cars: [],
    focusId: null,
    showAi: true,
    dpr: 1,
    _raf: 0,
  };

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function colorFor(cars, carId) {
    var index = 0;
    for (var i = 0; i < cars.length; i += 1) {
      if (cars[i].is_ai) continue;
      if (cars[i].car_id === carId) return HUMAN_COLORS[index % HUMAN_COLORS.length];
      index += 1;
    }
    return "#8592a8";
  }

  function resize() {
    if (!TrackMap.canvas) return;
    var rect = TrackMap.canvas.getBoundingClientRect();
    var dpr = window.devicePixelRatio || 1;
    TrackMap.dpr = dpr;
    var width = Math.max(1, Math.round(rect.width * dpr));
    var height = Math.max(1, Math.round(rect.height * dpr));
    if (TrackMap.canvas.width !== width || TrackMap.canvas.height !== height) {
      TrackMap.canvas.width = width;
      TrackMap.canvas.height = height;
    }
    draw();
  }

  function fitRect(canvasW, canvasH, mapW, mapH) {
    var scale = Math.min(canvasW / mapW, canvasH / mapH) * 0.94;
    var drawW = mapW * scale;
    var drawH = mapH * scale;
    return {
      x: (canvasW - drawW) / 2,
      y: (canvasH - drawH) / 2,
      w: drawW,
      h: drawH,
      scale: scale,
    };
  }

  function worldToCanvas(car, rect) {
    if (!TrackMap.meta) return null;
    var meta = TrackMap.meta;
    var scale = meta.scale_factor || 1;
    var px = (car.pos[0] + meta.x_offset) / scale;
    var py = (car.pos[2] + meta.z_offset) / scale;
    return {
      x: rect.x + (px / meta.width) * rect.w,
      y: rect.y + (py / meta.height) * rect.h,
    };
  }

  function draw() {
    var canvas = TrackMap.canvas;
    if (!canvas) return;
    var ctx = TrackMap.ctx;
    var width = canvas.width;
    var height = canvas.height;

    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = "#0b0e14";
    ctx.fillRect(0, 0, width, height);

    if (!TrackMap.meta) return;

    var rect = fitRect(width, height, TrackMap.meta.width, TrackMap.meta.height);

    if (TrackMap.image && TrackMap.image.complete && TrackMap.image.naturalWidth > 0) {
      ctx.globalAlpha = TrackMap.meta.fallback ? 0.85 : 1;
      ctx.drawImage(TrackMap.image, rect.x, rect.y, rect.w, rect.h);
      ctx.globalAlpha = 1;
    } else {
      ctx.strokeStyle = "#1d2636";
      ctx.lineWidth = 2 * TrackMap.dpr;
      ctx.strokeRect(rect.x, rect.y, rect.w, rect.h);
    }

    var pulse = 0.55 + 0.45 * Math.sin(performance.now() / 320);
    var cars = TrackMap.cars || [];

    cars.forEach(function (car) {
      if (car.is_ai && !TrackMap.showAi) return;
      if (!car.is_connected) return;
      var point = worldToCanvas(car, rect);
      if (!point) return;
      if (
        point.x < rect.x - rect.w ||
        point.x > rect.x + rect.w * 2 ||
        point.y < rect.y - rect.h ||
        point.y > rect.y + rect.h * 2
      ) {
        return;
      }

      var isFocus = car.car_id === TrackMap.focusId;

      if (car.is_ai) {
        ctx.beginPath();
        ctx.arc(point.x, point.y, 3.2 * TrackMap.dpr, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(133, 146, 168, 0.55)";
        ctx.fill();
        return;
      }

      var color = colorFor(cars, car.car_id);

      if (isFocus) {
        ctx.beginPath();
        ctx.arc(point.x, point.y, (11 + 9 * pulse) * TrackMap.dpr, 0, Math.PI * 2);
        ctx.fillStyle = "rgba(34, 211, 238, 0.14)";
        ctx.fill();

        ctx.beginPath();
        ctx.arc(point.x, point.y, 6.4 * TrackMap.dpr, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        ctx.lineWidth = 2 * TrackMap.dpr;
        ctx.strokeStyle = "rgba(245, 217, 10, 0.95)";
        ctx.stroke();
      } else {
        ctx.beginPath();
        ctx.arc(point.x, point.y, 4.6 * TrackMap.dpr, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
      }

      var label = (car.driver_name || "CAR " + car.car_id).slice(0, 16);
      ctx.font = "600 " + (11 * TrackMap.dpr) + 'px ui-monospace, "SFMono-Regular", Consolas, monospace';
      ctx.textBaseline = "middle";
      var labelWidth = ctx.measureText(label).width;
      var lx = point.x + 10 * TrackMap.dpr;
      var ly = point.y - 12 * TrackMap.dpr;

      ctx.fillStyle = "rgba(11, 14, 20, 0.82)";
      ctx.fillRect(lx - 4 * TrackMap.dpr, ly - 9 * TrackMap.dpr, labelWidth + 8 * TrackMap.dpr, 18 * TrackMap.dpr);
      ctx.fillStyle = isFocus ? "#eafcff" : color;
      ctx.fillText(label, lx, ly + 0.5 * TrackMap.dpr);
    });
  }

  function loop() {
    draw();
    TrackMap._raf = window.requestAnimationFrame(loop);
  }

  TrackMap.init = function (canvas) {
    TrackMap.canvas = canvas;
    TrackMap.ctx = canvas.getContext("2d");
    if (window.ResizeObserver) {
      new ResizeObserver(resize).observe(canvas);
    } else {
      window.addEventListener("resize", resize);
    }
    resize();
    if (!TrackMap._raf) loop();
  };

  TrackMap.setTrack = function (meta, imageUrl) {
    TrackMap.meta = meta;
    if (TrackMap.imageUrl === imageUrl && TrackMap.image) return;

    TrackMap.imageUrl = imageUrl;
    var image = new Image();
    image.decoding = "async";
    image.onload = function () {
      TrackMap.image = image;
      draw();
    };
    image.onerror = function () {
      TrackMap.image = null;
      draw();
    };
    image.src = imageUrl;
  };

  TrackMap.render = function (cars, focusId, showAi) {
    TrackMap.cars = cars || [];
    TrackMap.focusId = focusId;
    TrackMap.showAi = showAi !== false;
    draw();
  };

  TrackMap.updateLegend = function (cars, focusId, element) {
    if (!element) return;
    var html = "";
    var index = 0;
    (cars || []).forEach(function (car) {
      if (car.is_ai || !car.is_connected) return;
      var color = HUMAN_COLORS[index % HUMAN_COLORS.length];
      index += 1;
      var name = (car.driver_name || "car " + car.car_id).slice(0, 14);
      var focus = car.car_id === focusId ? " · focus" : "";
      html +=
        '<span class="key"><span class="swatch" style="background:' + color + '"></span>' +
        escapeHtml(name) + focus + "</span>";
    });
    if (!html) {
      html = '<span class="key"><span class="swatch"></span>no drivers connected</span>';
    }
    element.innerHTML = html;
  };

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  window.TrackMap = TrackMap;
})();
