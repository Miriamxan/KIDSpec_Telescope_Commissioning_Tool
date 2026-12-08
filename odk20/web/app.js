// ODK20 Commissioning Tool - browser side.
// All coordinates sent to / received from the server are full-frame,
// unbinned sensor pixels (0-based, pixel centres at integer values).
"use strict";

const ROLES = [
  { id: "fibre", title: "Fibre camera" },
  { id: "guide", title: "Guide camera" },
];
const POLL_MS = 400;

let STATE = null;
const panels = {};

// ------------------------------------------------------------------ utils
async function api(path, data) {
  const opt = data === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  };
  const r = await fetch(path, opt);
  let j = {};
  try { j = await r.json(); } catch (e) { /* empty body */ }
  if (!r.ok || j.ok === false) throw new Error(j.error || r.statusText);
  return j;
}
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v)) ? "–" : Number(v).toFixed(d);
function fmtTime(s) {
  s = Math.max(0, s);
  if (s < 10) return s.toFixed(1) + " s";
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  return m ? `${m}:${String(r).padStart(2, "0")}` : `${r} s`;
}

// ------------------------------------------------------------------ panel
class Panel {
  constructor(role, title) {
    this.role = role;
    const node = document.getElementById("panelTpl").content.firstElementChild.cloneNode(true);
    document.querySelector(".panels").appendChild(node);
    this.el = node;
    this.q = (sel) => node.querySelector(sel);
    this.q(".title").textContent = title;
    this.canvas = this.q(".canvas");
    this.ctx = this.canvas.getContext("2d");
    this.plot = this.q(".plot");
    this.img = null;
    this.seq = -1;
    this.sensor = [1608, 1104];
    this.view = null; // {cx, cy, zoom}: full-frame px at canvas centre, canvas px per sensor px
    this.tool = "star";
    this.status = null;
    this.dirtyInputs = new Set();

    if (role === "fibre") {
      this.q(".tool-fibre").hidden = false;
      this.q(".btn-zoom-fibre").hidden = false;
      this.q(".fibre-box").hidden = false;
      this.q(".fibre-only").hidden = false;
    } else {
      this.q(".guide-only").hidden = false;
    }
    this.bind();
    this.resize();
    new ResizeObserver(() => this.resize()).observe(this.q(".viewer"));
  }

  msg(text, err = false) {
    const m = this.q(".message");
    m.textContent = text || "";
    m.classList.toggle("err", !!err);
  }

  async act(path, data) {
    try {
      const r = await api(`/api/${this.role}/${path}`, data === undefined ? {} : data);
      return r;
    } catch (e) {
      this.msg(e.message, true);
      throw e;
    }
  }

  bind() {
    const q = this.q;
    q(".btn-refresh").onclick = () => loadCameraList();
    q(".btn-connect").onclick = async () => {
      this.msg("Connecting…");
      try { await this.act("connect", { source: q(".source").value }); this.msg(""); this.view = null; } catch (e) {}
    };
    q(".btn-disconnect").onclick = () => this.act("disconnect");
    q(".btn-live").onclick = () => this.act("start");
    q(".btn-stop").onclick = () => this.act("stop");
    q(".btn-snap").onclick = () => this.act("snap");
    q(".btn-abort").onclick = () => this.act("abort");
    q(".btn-save").onclick = async () => {
      try { const r = await this.act("save"); this.msg("Saved " + r.path); } catch (e) {}
    };
    q(".btn-ref").onclick = () => this.act("reference");

    // settings: send on change, remember which inputs the user is editing
    const settingInputs = {
      ".exposure": "exposure_s", ".gain": "gain", ".binning": "binning",
      ".usb": "usb_bandwidth", ".platescale": "plate_scale_arcsec",
    };
    for (const [sel, key] of Object.entries(settingInputs)) {
      const inp = q(sel);
      inp.addEventListener("focus", () => this.dirtyInputs.add(sel));
      inp.addEventListener("blur", () => this.dirtyInputs.delete(sel));
      inp.addEventListener("change", async () => {
        let v = inp.value === "" ? 0 : Number(inp.value);
        if (key === "exposure_s") {
          if (!(v > 0) || v > 600) { this.msg("Exposure must be between 0.001 and 600 s", true); return; }
        }
        try { await this.act("settings", { [key]: v }); this.msg(""); } catch (e) {}
      });
    }

    // tools
    this.el.querySelectorAll(".tool").forEach((b) => {
      b.onclick = () => {
        this.tool = b.dataset.tool;
        this.el.querySelectorAll(".tool").forEach((x) => x.classList.toggle("active", x === b));
        this.q(".viewer").classList.toggle("pan", this.tool === "pan");
      };
    });
    q(".btn-zoom-fit").onclick = () => { this.view = null; this.draw(); };
    q(".btn-zoom-star").onclick = () => {
      const s = this.status && this.status.star;
      if (s) this.zoomTo(s[0], s[1], 6);
    };
    q(".btn-zoom-fibre").onclick = () => {
      const f = STATE && STATE.fibre;
      if (f && f.x !== null) this.zoomTo(f.x, f.y, Math.min(12, 120 / Math.max(f.radius_px, 1)));
    };
    q(".show-overlay").onchange = () => this.draw();

    // fibre box
    if (this.role === "fibre") {
      ["fx", "fy", "fr"].forEach((c) => {
        const inp = q("." + c);
        inp.addEventListener("focus", () => this.dirtyInputs.add("." + c));
        inp.addEventListener("blur", () => this.dirtyInputs.delete("." + c));
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter") q(".btn-fibre-apply").click(); });
      });
      q(".btn-fibre-apply").onclick = async () => {
        const x = q(".fx").value, y = q(".fy").value, r = q(".fr").value;
        try {
          await api("/api/fibre", {
            x: x === "" ? null : Number(x), y: y === "" ? null : Number(y),
            radius_px: r === "" ? null : Number(r), force: true,
          });
          this.msg("Fibre target updated");
        } catch (e) { this.msg(e.message, true); }
      };
      q(".btn-fibre-detect").onclick = async () => {
        try {
          const r = await api("/api/fibre/detect", {});
          this.msg(`Fibre found at ${fmt(r.x)}, ${fmt(r.y)} px, radius ${fmt(r.radius_px)} px`);
        } catch (e) { this.msg(e.message, true); }
      };
      q(".flock").onchange = (e) => api("/api/fibre", { locked: e.target.checked }).catch((er) => this.msg(er.message, true));
    }

    // canvas interaction: wheel zoom, drag pan, click tool
    const c = this.canvas;
    c.addEventListener("wheel", (e) => {
      e.preventDefault();
      const v = this.getView();
      const p = this.toSensor(e.offsetX, e.offsetY);
      const f = Math.exp(-e.deltaY * 0.0015);
      const zoom = Math.min(40, Math.max(this.fitZoom() * 0.5, v.zoom * f));
      // keep the point under the mouse fixed
      const dpr = window.devicePixelRatio || 1;
      const ox = e.offsetX * dpr - this.canvas.width / 2, oy = e.offsetY * dpr - this.canvas.height / 2;
      this.view = { zoom, cx: p[0] - ox / zoom, cy: p[1] - oy / zoom };
      this.draw();
    }, { passive: false });
    let drag = null;
    c.addEventListener("pointerdown", (e) => {
      drag = { x: e.clientX, y: e.clientY, view: { ...this.getView() }, moved: false };
      c.setPointerCapture(e.pointerId);
    });
    c.addEventListener("pointermove", (e) => {
      const p = this.toSensor(e.offsetX, e.offsetY);
      this.q(".cursor").textContent = `${p[0].toFixed(1)}, ${p[1].toFixed(1)} px`;
      if (!drag) return;
      const dpr = window.devicePixelRatio || 1;
      const dx = (e.clientX - drag.x) * dpr, dy = (e.clientY - drag.y) * dpr;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) {
        this.view = { zoom: drag.view.zoom, cx: drag.view.cx - dx / drag.view.zoom, cy: drag.view.cy - dy / drag.view.zoom };
        this.draw();
      }
    });
    c.addEventListener("pointerup", async (e) => {
      const d = drag; drag = null;
      if (!d || d.moved || this.tool === "pan") return;
      const [x, y] = this.toSensor(e.offsetX, e.offsetY);
      if (this.tool === "star") {
        try { await this.act("star", { x, y }); } catch (er) {}
      } else if (this.tool === "fibre") {
        if (STATE && STATE.fibre.locked) { this.msg("Fibre position is locked. Untick 'Lock position' to move it.", true); return; }
        try { await api("/api/fibre", { x, y }); this.msg(`Fibre centre set to ${x.toFixed(1)}, ${y.toFixed(1)} px`); } catch (er) { this.msg(er.message, true); }
      }
    });
    c.addEventListener("pointerleave", () => { this.q(".cursor").textContent = ""; });
  }

  // ------------------------------------------------------------- view
  resize() {
    const dpr = window.devicePixelRatio || 1;
    const r = this.q(".viewer").getBoundingClientRect();
    this.canvas.width = Math.max(10, Math.round(r.width * dpr));
    this.canvas.height = Math.max(10, Math.round(r.height * dpr));
    const pr = this.plot.getBoundingClientRect();
    this.plot.width = Math.max(10, Math.round(pr.width * dpr));
    this.plot.height = Math.round(110 * dpr);
    this.draw();
    this.drawPlot();
  }
  fitZoom() { return Math.min(this.canvas.width / this.sensor[0], this.canvas.height / this.sensor[1]); }
  getView() { return this.view || { zoom: this.fitZoom(), cx: this.sensor[0] / 2 - 0.5, cy: this.sensor[1] / 2 - 0.5 }; }
  zoomTo(x, y, zoomFactor) { this.view = { cx: x, cy: y, zoom: this.fitZoom() * zoomFactor }; this.draw(); }
  toSensor(ox, oy) {
    const dpr = window.devicePixelRatio || 1, v = this.getView();
    return [v.cx + (ox * dpr - this.canvas.width / 2) / v.zoom, v.cy + (oy * dpr - this.canvas.height / 2) / v.zoom];
  }

  draw() {
    const ctx = this.ctx, c = this.canvas, v = this.getView();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#0b0b0b";
    ctx.fillRect(0, 0, c.width, c.height);
    // sensor px -> canvas px: X = (x - cx) * zoom + w/2 ; pixel i covers [i-0.5, i+0.5]
    ctx.setTransform(v.zoom, 0, 0, v.zoom, c.width / 2 - v.cx * v.zoom, c.height / 2 - v.cy * v.zoom);
    if (this.img) {
      ctx.imageSmoothingEnabled = v.zoom < 2;
      ctx.drawImage(this.img, -0.5, -0.5, this.img.width * this.factor, this.img.height * this.factor);
    }
    this.q(".empty").hidden = !!this.img;
    if (this.q(".show-overlay").checked) this.drawOverlay(v.zoom);
  }

  drawOverlay(zoom) {
    const ctx = this.ctx, lw = 1.5 / zoom * (window.devicePixelRatio || 1);
    const st = this.status, m = st && st.measurement;
    // fibre target
    if (this.role === "fibre" && STATE && STATE.fibre.x !== null) {
      const f = STATE.fibre;
      const inside = m && m.inside_fibre;
      ctx.strokeStyle = inside ? "#5dcaa5" : "#ef9f27";
      ctx.lineWidth = 2 * lw;
      ctx.beginPath(); ctx.arc(f.x, f.y, f.radius_px, 0, Math.PI * 2); ctx.stroke();
      const r = f.radius_px, g = Math.max(3 * lw, r * 0.25);
      ctx.lineWidth = lw;
      ctx.strokeStyle = "rgba(93,202,165,0.8)";
      ctx.beginPath();
      ctx.moveTo(f.x - r - 3 * g, f.y); ctx.lineTo(f.x - g, f.y);
      ctx.moveTo(f.x + g, f.y); ctx.lineTo(f.x + r + 3 * g, f.y);
      ctx.moveTo(f.x, f.y - r - 3 * g); ctx.lineTo(f.x, f.y - g);
      ctx.moveTo(f.x, f.y + g); ctx.lineTo(f.x, f.y + r + 3 * g);
      ctx.stroke();
      if (f.locked) {
        ctx.fillStyle = ctx.strokeStyle;
        ctx.font = `${12 * (window.devicePixelRatio || 1) / zoom}px system-ui`;
        ctx.fillText("locked", f.x + r + 4 * lw, f.y - r);
      }
      if (m && m.ok) {
        ctx.strokeStyle = "#85b7eb"; ctx.setLineDash([4 * lw, 4 * lw]);
        ctx.beginPath(); ctx.moveTo(m.x, m.y); ctx.lineTo(f.x, f.y); ctx.stroke(); ctx.setLineDash([]);
      }
    }
    // star box + centroid
    if (st && st.star) {
      const box = st.settings.star_box, [sx, sy] = st.star;
      ctx.lineWidth = lw;
      ctx.strokeStyle = m && m.ok ? "#85b7eb" : "#e24b4a";
      ctx.strokeRect(sx - box / 2, sy - box / 2, box, box);
      if (m && m.ok) {
        const t = Math.max(4 * lw, 3);
        ctx.beginPath();
        ctx.moveTo(m.x - t, m.y); ctx.lineTo(m.x + t, m.y);
        ctx.moveTo(m.x, m.y - t); ctx.lineTo(m.x, m.y + t);
        ctx.stroke();
        if (m.fwhm_px) { ctx.beginPath(); ctx.arc(m.x, m.y, m.fwhm_px / 2, 0, Math.PI * 2); ctx.stroke(); }
      }
    }
    // guide reference
    if (this.role === "guide" && st && st.reference) {
      const [rx, ry] = st.reference, t = 6 * lw;
      ctx.strokeStyle = "#5dcaa5"; ctx.lineWidth = lw;
      ctx.beginPath(); ctx.moveTo(rx - t, ry - t); ctx.lineTo(rx + t, ry + t); ctx.moveTo(rx - t, ry + t); ctx.lineTo(rx + t, ry - t); ctx.stroke();
    }
  }

  drawPlot() {
    const ctx = this.plot.getContext("2d"), W = this.plot.width, H = this.plot.height;
    ctx.clearRect(0, 0, W, H);
    const hist = (this.status && this.status.history) || [];
    ctx.strokeStyle = "#dfe3ea"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(0, H / 2); ctx.lineTo(W, H / 2); ctx.stroke();
    if (hist.length < 2) return;
    const t0 = hist[0][0], t1 = hist[hist.length - 1][0] || t0 + 1;
    let lim = 1;
    hist.forEach((h) => { lim = Math.max(lim, Math.abs(h[1]), Math.abs(h[2])); });
    lim *= 1.15;
    const X = (t) => (t - t0) / Math.max(t1 - t0, 1e-6) * (W - 4) + 2;
    const Y = (v) => H / 2 - v / lim * (H / 2 - 4);
    const dpr = window.devicePixelRatio || 1;
    [[1, "#185fa5"], [2, "#d85a30"]].forEach(([i, col]) => {
      ctx.strokeStyle = col; ctx.lineWidth = 1.5 * dpr; ctx.beginPath();
      hist.forEach((h, k) => { k ? ctx.lineTo(X(h[0]), Y(h[i])) : ctx.moveTo(X(h[0]), Y(h[i])); });
      ctx.stroke();
    });
    ctx.fillStyle = "#646a75"; ctx.font = `${11 * dpr}px system-ui`;
    ctx.fillText(`±${lim.toFixed(1)} px`, 4, 12 * dpr);
    ctx.fillText(`${Math.round(t1 - t0)} s`, W - 40 * dpr, H - 4);
  }

  // ----------------------------------------------------------- update
  setInput(sel, value) {
    if (this.dirtyInputs.has(sel)) return;
    const el = this.q(sel);
    const v = value === null || value === undefined ? "" : String(value);
    if (el.value !== v) el.value = v;
  }

  update(st) {
    this.status = st;
    const q = this.q;
    if (st.sensor) this.sensor = st.sensor;
    const badge = q(".state");
    badge.textContent = st.live ? (st.state === "exposing" ? "live · exposing" : "live") : st.state;
    badge.className = "badge state " + st.state;

    const connected = st.state !== "disconnected";
    const busy = st.state === "exposing";
    q(".btn-connect").disabled = busy;
    q(".btn-disconnect").disabled = !connected;
    q(".btn-live").disabled = !connected || busy || st.state === "error" && !st.camera;
    q(".btn-snap").disabled = !connected || busy;
    q(".btn-stop").disabled = !st.live;
    q(".btn-abort").disabled = !busy;
    q(".btn-save").disabled = !st.frame.seq;
    if (st.source && !this.dirtyInputs.has(".source")) {
      const sel = q(".source");
      if ([...sel.options].some((o) => o.value === st.source)) sel.value = st.source;
    }

    const s = st.settings;
    this.setInput(".exposure", s.exposure_s);
    this.setInput(".gain", s.gain);
    this.setInput(".binning", s.binning);
    this.setInput(".usb", s.usb_bandwidth);
    this.setInput(".platescale", s.plate_scale_arcsec || "");
    const bins = st.bins || [1];
    [...q(".binning").options].forEach((o) => { o.disabled = !bins.includes(Number(o.value)); });

    // progress for exposures longer than ~1.5 s
    const pr = q(".progress");
    if (busy && st.exposure.total >= 1.5) {
      pr.hidden = false;
      const frac = Math.min(1, st.exposure.elapsed / st.exposure.total);
      q(".fill").style.width = (frac * 100).toFixed(1) + "%";
      q(".ptext").textContent = `${fmtTime(st.exposure.elapsed)} / ${fmtTime(st.exposure.total)}`;
    } else pr.hidden = true;

    if (st.message) this.msg(st.message, st.state === "error");

    // measurements
    const m = st.measurement, ps = s.plate_scale_arcsec;
    const asec = (px) => (ps ? ` · ${fmt(px * ps, 2)}″` : "");
    if (m && m.ok) {
      q(".m-xy").textContent = `${fmt(m.x)}, ${fmt(m.y)}`;
      q(".m-fwhm").textContent = m.fwhm_px ? `${fmt(m.fwhm_px, 2)} px${asec(m.fwhm_px)}` : "–";
      q(".m-peak").textContent = `${Math.round(m.peak)} / ${fmt(m.snr, 0)}${m.saturated ? " (sat.)" : ""}`;
    } else {
      ["m-xy", "m-fwhm", "m-peak"].forEach((k) => (q("." + k).textContent = "–"));
    }
    const sl = q(".status-line");
    if (this.role === "fibre") {
      const f = STATE.fibre;
      this.setInput(".fx", f.x === null ? "" : f.x.toFixed(1));
      this.setInput(".fy", f.y === null ? "" : f.y.toFixed(1));
      this.setInput(".fr", fmt(f.radius_px, 1));
      q(".fdia").value = ps ? (2 * f.radius_px * ps).toFixed(2) : "set plate scale";
      q(".flock").checked = !!f.locked;
      q(".fx").disabled = q(".fy").disabled = !!f.locked;
      if (m && m.ok && m.fibre_dist !== undefined) {
        q(".m-fib").textContent = `${fmt(m.fibre_dist)} px${asec(m.fibre_dist)}`;
        sl.className = "status-line " + (m.inside_fibre ? "in" : "out");
        sl.textContent = m.inside_fibre
          ? "Star is inside the fibre"
          : `Star is outside the fibre: dx ${fmt(m.fibre_dx)} px, dy ${fmt(m.fibre_dy)} px${asec(m.fibre_dist)}`;
      } else {
        q(".m-fib").textContent = "–";
        if (st.star && m && !m.ok) { sl.className = "status-line lost"; sl.textContent = "Star not found in the box"; }
        else { sl.className = "status-line"; sl.textContent = ""; }
      }
    } else {
      const h = st.history, last = h.length ? h[h.length - 1] : null;
      q(".m-drift").textContent = last ? `${fmt(last[1], 2)}, ${fmt(last[2], 2)} px` : "–";
      if (st.star && m && !m.ok) { sl.className = "status-line lost"; sl.textContent = "Star not found in the box"; }
      else { sl.className = "status-line"; sl.textContent = ""; }
    }

    // new frame?
    if (st.frame.seq !== this.seq && st.frame.seq > 0) {
      const seq = st.frame.seq;
      const im = new Image();
      im.onload = () => {
        if (seq < this.seq) return;
        this.img = im; this.factor = st.frame.preview_factor; this.seq = seq; this.draw();
      };
      im.src = `/api/${this.role}/preview.jpg?seq=${seq}`;
      this.seq = seq; // avoid re-requesting while loading
    }
    this.draw();
    this.drawPlot();
  }
}

// -------------------------------------------------------------------- main
async function loadCameraList() {
  try {
    const { cameras } = await api("/api/cameras");
    for (const p of Object.values(panels)) {
      const sel = p.q(".source");
      const keep = sel.value;
      sel.innerHTML = "";
      cameras.forEach((c) => {
        const o = document.createElement("option");
        o.value = c.source;
        o.textContent = c.name;
        o.disabled = !c.available;
        sel.appendChild(o);
      });
      const want = (STATE && STATE.cameras[p.role].source) || keep ||
        (cameras.find((c) => c.available && c.source === `sim:${p.role}`) || {}).source;
      if (want) sel.value = want;
    }
  } catch (e) {
    console.error(e);
  }
}

async function poll() {
  try {
    STATE = await api("/api/state");
    document.getElementById("version").textContent = "v" + STATE.version;
    document.getElementById("dataDir").textContent = "FITS folder: " + STATE.data_dir;
    for (const r of ROLES) panels[r.id].update(STATE.cameras[r.id]);
  } catch (e) {
    for (const p of Object.values(panels)) p.msg("Lost connection to the program: " + e.message, true);
  }
  setTimeout(poll, POLL_MS);
}

ROLES.forEach((r) => (panels[r.id] = new Panel(r.id, r.title)));
loadCameraList().then(poll);
