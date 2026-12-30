"use strict";
(function () {
  const PE = window.PE, $ = (id) => document.getElementById(id);
  PE.programs.square_wave = PE.SQUARE;
  const el = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props || {}); e.append(...kids); return e; };

  let demo, value, sources, tr = null, panes = [], view = [0, 1], cursor = 0, segs = [];
  const canvas = $("wave"), g = canvas.getContext("2d");
  const LEFT = 96, ROW = 46, SPAN = 34, STRIP = 24, AXIS = 26;

  // ------------------------------------------------------------- choosing
  for (const d of PE.demos) {
    $("demos").append(el("button", { type: "button", textContent: d.name, onclick: () => choose(d) }));
  }

  function choose(d) {
    demo = d;
    value = d.input ? d.input.value : "";
    sources = PE.sources(d);
    [...$("demos").children].forEach((b, i) => b.setAttribute("aria-pressed", String(PE.demos[i] === d)));
    $("about").textContent = d.about;
    const form = $("input");
    form.replaceChildren();
    if (d.input && d.input.kind === "colours") {
      const picks = d.input.value.split(" ").map((c, i) => el("input", {
        type: "color", value: c, ariaLabel: `Light ${i + 1}`,
        oninput() { value = picks.map((p) => p.value).join(" "); run(true); },
      }));
      form.append(el("label", { textContent: d.input.label }), ...picks);
    } else if (d.input) {
      form.append(el("label", { textContent: d.input.label, htmlFor: "value" }), el("input", {
        id: "value", value, spellcheck: false,
        ...(d.input.kind === "number" ? { type: "number", min: d.input.min, max: d.input.max, step: d.input.step } : { type: "text", maxLength: d.input.max }),
        oninput(e) { if (e.target.value) { value = e.target.value; run(); } },
      }));
    }
    panes = d.programs.map((name, i) => pane(name, i));
    $("engines").replaceChildren(...panes.map((p) => p.root));
    run();
  }
  $("input").addEventListener("submit", (e) => e.preventDefault());

  function pane(name, i) {
    const p = { mark: el("div", { className: "mark" }), error: el("p", { className: "error", role: "alert" }), doing: el("p", { className: "doing" }), regs: {} };
    const regs = el("dl", { className: "regs" });
    for (const r of ["X", "Y", "ISR", "OSR"]) regs.append(el("dt", { textContent: r }), p.regs[r] = el("dd"));
    let timer;
    p.text = el("textarea", {
      value: sources[i], spellcheck: false, wrap: "off", ariaLabel: `Program of engine ${i}`,
      oninput() { sources[i] = p.text.value; p.mark.style.display = "none"; clearTimeout(timer); timer = setTimeout(() => run(true), 200); },
      onscroll() { place(p); },
    });
    const restore = el("button", { type: "button", textContent: "Restore the program", onclick() { sources[i] = p.text.value = PE.sources(demo)[i]; run(true); } });
    p.root = el("article", { className: "engine" },
      el("div", { className: "bar" }, el("h2", { textContent: `Engine ${i}: ${name}` }), restore),
      p.doing, regs, el("div", { className: "edit" }, p.mark, p.text), p.error);
    p.root.style.setProperty("--c", `var(--e${i})`);
    return p;
  }

  // -------------------------------------------------------------- running
  function run(keepView) {
    panes.forEach((p) => { p.error.textContent = ""; });
    let next;
    try { next = PE.simulate(demo, sources, value); }
    catch (e) {
      if (!(e instanceof PE.pasm.AsmError)) throw e;
      panes[e.engine].error.textContent = `Line ${e.line}: ${e.message}. The waveform shows the last program that worked.`;
      return;
    }
    const old = tr;
    tr = next;
    $("result").textContent = tr.result + (tr.finished || demo.id === "own" ? "" : " The transfer never finished.");
    if (!keepView || !old || view[1] > tr.n) { view = [0, tr.n]; cursor = Math.min(firstEvent(), tr.n - 1); }
    segments();
    layout();
    show(true);
  }

  function firstEvent() {
    for (let t = 1; t < tr.n; t++) if (tr.level[t] !== tr.level[t - 1]) return t;
    return 0;
  }

  /** Who sets this wire at time t? 0-2: that engine, 3: the outside device, -1: nobody (the pull-up). */
  function driver(pins, t) {
    const lv = tr.level[t] >> pins[0] & 1;
    for (const p of pins) {
      for (let e = tr.images.length - 1; e >= 0; e--) {
        if (!(tr.images[e].mask >> p & 1)) continue;
        if (tr.oe[t] >> p & 1 && (tr.val[t] >> p & 1) === lv) return e;
        break;
      }
    }
    return pins.some((p) => tr.ext[t] >> p & 1 && (tr.extVal[t] >> p & 1) === lv) ? 3 : -1;
  }

  function segments() {
    segs = demo.pins.map(([p, , more]) => {
      const pins = [p, ...(more || [])], out = [];
      for (let t = 0; t < tr.n; t++) {
        const lv = tr.level[t] >> p & 1, d = driver(pins, t), last = out[out.length - 1];
        if (!last || last[1] !== lv || last[2] !== d) out.push([t, lv, d]);
      }
      return out;
    });
    tr.busy = tr.eng.map((s) => {
      const out = [];
      for (let t = 0; t < tr.n; t++) {
        const k = s.pc[t] & 32 ? 0 : s.pc[t] & 64 ? 1 : 2, last = out[out.length - 1];
        if (!last || last[1] !== k) out.push([t, k]);
      }
      return out;
    });
  }

  // -------------------------------------------------------------- drawing
  let W = 0, H = 0;
  function layout() {
    const dpr = window.devicePixelRatio || 1;
    W = canvas.clientWidth;
    H = demo.pins.length * ROW + tr.rows.length * SPAN + tr.eng.length * STRIP + AXIS + 8;
    canvas.style.height = H + "px";
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  const X = (t) => LEFT + (t - view[0]) / (view[1] - view[0]) * (W - LEFT - 4);
  const T = (x) => Math.round(view[0] + (x - LEFT) / (W - LEFT - 4) * (view[1] - view[0]));
  const us = (t) => t / demo.clockMHz;

  function draw() {
    const css = getComputedStyle(document.documentElement), c = (n) => css.getPropertyValue(n).trim();
    const colour = [c("--e0"), c("--e1"), c("--e2"), c("--device")], idle = c("--idle"), ink = c("--ink"), soft = c("--soft");
    const font = getComputedStyle(document.body).fontFamily;
    g.clearRect(0, 0, W, H);
    g.textBaseline = "middle";
    let y = 6;
    const label = (text, yy, col) => { g.fillStyle = col || ink; g.font = `14px ${font}`; g.fillText(text, 0, yy, LEFT - 10); };
    const visible = (list) => {                         // index of the segment at the left edge
      let lo = 0, hi = list.length - 1;
      while (lo < hi) { const m = lo + hi + 1 >> 1; if (list[m][0] <= view[0]) lo = m; else hi = m - 1; }
      return lo;
    };
    g.save();
    demo.pins.forEach(([, name], r) => {
      label(name, y + ROW / 2);
      const hi = y + 9, lo = y + ROW - 9, list = segs[r];
      let px = -1;
      for (let i = visible(list); i < list.length && list[i][0] < view[1]; i++) {
        const [t, lv, d] = list[i], x0 = Math.max(LEFT, X(t)), x1 = Math.min(W - 4, X(i + 1 < list.length ? list[i + 1][0] : tr.n));
        g.fillStyle = d < 0 ? idle : colour[d];
        const yy = lv ? hi : lo;
        g.fillRect(x0, yy - 1, Math.max(x1 - x0, 1), d < 0 ? 1.5 : 3);
        if (i && list[i - 1][1] !== lv && t >= view[0] && Math.floor(x0) !== px) {
          g.fillRect(x0 - .75, hi, 1.5, lo - hi);
          px = Math.floor(x0);
        }
      }
      y += ROW;
    });
    for (const row of tr.rows) {
      label(row.name, y + SPAN / 2 - 2, soft);
      for (const s of row.spans) {
        if (s.t1 < view[0] || s.t0 > view[1]) continue;
        const x0 = Math.max(LEFT, X(s.t0)), x1 = Math.min(W - 4, X(s.t1)), w = Math.max(x1 - x0, 2);
        if (s.mark) { g.fillStyle = soft; g.fillRect(x0 - 1, y + 3, 2, SPAN - 10); continue; }
        g.fillStyle = s.css || c("--page");
        g.fillRect(x0, y + 2, w, SPAN - 8);
        g.font = `13px ${font}`;
        g.fillStyle = s.bad ? c("--bad") : ink;
        if (s.css) { const v = parseInt(s.css.slice(1), 16); g.fillStyle = (v >> 16) * .3 + (v >> 8 & 255) * .59 + (v & 255) * .11 > 140 ? "#15233b" : "#fff"; }
        const text = [s.text, s.short].find((x) => x && g.measureText(x).width + 8 <= w), tw = text && g.measureText(text).width;
        if (text) g.fillText(text, x0 + (w - tw) / 2, y + SPAN / 2 - 2);
      }
      y += SPAN;
    }
    tr.busy.forEach((list, e) => {
      label(`Engine ${e}`, y + STRIP / 2, colour[e]);
      let x = LEFT, sum = [0, 0, 0];
      const flush = (x1) => {                           // one pixel may cover many clocks: mix them
        const n = sum[0] + sum[1] + sum[2];
        if (n) { g.globalAlpha = (sum[2] + sum[1] * .3) / n; g.fillStyle = colour[e]; g.fillRect(x, y + 7, x1 - x, STRIP - 14); g.globalAlpha = 1; }
        x = x1; sum = [0, 0, 0];
      };
      for (let i = visible(list); i < list.length && list[i][0] < view[1]; i++) {
        let t = Math.max(list[i][0], view[0]);
        const end = Math.min(i + 1 < list.length ? list[i + 1][0] : tr.n, view[1]);
        while (t < end) {
          const edge = Math.min(end, Math.max(t + 1, view[0] + Math.ceil((x + 1 - LEFT) / (W - LEFT - 4) * (view[1] - view[0]))));
          const whole = X(end) - x > 2 && sum[0] + sum[1] + sum[2] === 0 ? end : edge;
          sum[list[i][1]] += whole - t;
          t = whole;
          if (X(t) - x >= 1) flush(X(t));
        }
      }
      flush(Math.min(W - 4, X(Math.min(view[1], tr.n))));
      g.fillStyle = c("--line"); g.fillRect(LEFT, y + STRIP - 7, W - LEFT - 4, 1);
      y += STRIP;
    });
    // time axis
    const spanUs = us(view[1] - view[0]), step = [1, 2, 5].flatMap((k) => [-2, -1, 0, 1, 2, 3].map((p) => k * 10 ** p)).sort((a, b) => a - b)
      .find((s) => s / spanUs * (W - LEFT) > 90) || spanUs;
    g.font = `13px ${font}`; g.fillStyle = soft;
    for (let u = Math.ceil(us(view[0]) / step) * step; u <= us(view[1]); u += step) {
      const x = X(u * demo.clockMHz), text = `${+u.toFixed(2)} µs`;
      g.fillRect(x, y + 4, 1, 5);
      if (x + g.measureText(text).width / 2 < W) g.fillText(text, Math.max(LEFT, x - g.measureText(text).width / 2), y + 18);
    }
    // the marker
    const mx = X(cursor + .5);
    if (mx >= LEFT && mx <= W) { g.fillStyle = c("--marker"); g.fillRect(mx - .75, 2, 1.5, y + 2); g.beginPath(); g.moveTo(mx - 6, 0); g.lineTo(mx + 6, 0); g.lineTo(mx, 8); g.fill(); }
    g.restore();
  }

  // ------------------------------------------------------------ the marker
  function place(p) {
    if (p.line === undefined) { p.mark.style.display = "none"; return; }
    p.mark.style.display = "block";
    p.mark.style.transform = `translateY(${8 + (p.line - 1) * 20 - p.text.scrollTop}px)`;
  }

  function show(scroll) {
    cursor = Math.max(0, Math.min(tr.n - 1, cursor));
    const wires = demo.pins.map(([p, name, more]) => {
      const d = driver([p, ...(more || [])], cursor), lv = tr.level[cursor] >> p & 1 ? "high" : "low";
      return `${name} is ${lv}${d < 0 ? " (pull-up)" : d === 3 ? `, driven by ${demo.device}` : `, driven by engine ${d}`}`;
    });
    $("moment").textContent = `At ${us(cursor).toFixed(2)} µs: ${wires.join("; ")}.`;
    panes.forEach((p, i) => {
      const s = tr.eng[i], pc = s.pc[cursor] & 31, asleep = s.pc[cursor] & 32, stalled = s.pc[cursor] & 64;
      const hx = (v) => "0x" + v.toString(16).padStart(8, "0");
      p.regs.X.textContent = hx(s.x[cursor]); p.regs.Y.textContent = hx(s.y[cursor]);
      p.regs.ISR.textContent = hx(s.isr[cursor]); p.regs.OSR.textContent = hx(s.osr[cursor]);
      p.doing.textContent = asleep ? `Asleep at instruction ${pc}, using almost no power` : stalled ? `Waiting at instruction ${pc}` : `At instruction ${pc}`;
      p.line = tr.images[i].lines[pc];
      if (scroll && p.line !== undefined && document.activeElement !== p.text) {
        const at = (p.line - 1) * 20, top = p.text.scrollTop;
        if (at < top + 40 || at > top + p.text.clientHeight - 60) p.text.scrollTop = Math.max(0, at - p.text.clientHeight / 2);
      }
      place(p);
    });
    draw();
  }

  function zoom(f, at) {
    const w = Math.max(30, Math.min(tr.n, (view[1] - view[0]) * f)), k = (at - view[0]) / (view[1] - view[0]);
    let a = Math.round(at - w * k);
    a = Math.max(0, Math.min(tr.n - w, a));
    view = [a, a + w];
    draw();
  }
  const inView = () => cursor >= view[0] && cursor <= view[1] ? cursor : (view[0] + view[1]) / 2;
  $("in").onclick = () => zoom(.4, inView());
  $("out").onclick = () => zoom(2.5, inView());
  $("all").onclick = () => { view = [0, tr.n]; draw(); };

  let drag = null;
  canvas.addEventListener("pointerdown", (e) => { drag = { x: e.offsetX, view: view.slice(), moved: false }; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener("pointermove", (e) => {
    if (drag && Math.abs(e.offsetX - drag.x) > 4 && drag.view[1] - drag.view[0] < tr.n) {
      drag.moved = true;
      const w = drag.view[1] - drag.view[0], a = Math.max(0, Math.min(tr.n - w, drag.view[0] - (e.offsetX - drag.x) / (W - LEFT) * w));
      view = [a, a + w];
      draw();
    } else if (!drag && e.pointerType === "mouse" && e.offsetX >= LEFT) { cursor = T(e.offsetX); show(true); }
  });
  canvas.addEventListener("pointerup", (e) => { if (drag && !drag.moved && e.offsetX >= LEFT) { cursor = T(e.offsetX); show(true); } drag = null; });
  canvas.addEventListener("pointercancel", () => { drag = null; });
  canvas.addEventListener("wheel", (e) => {
    if (!e.ctrlKey && !e.metaKey) return;               // plain scrolling still scrolls the page
    e.preventDefault();
    zoom(e.deltaY > 0 ? 1.25 : .8, T(Math.max(LEFT, e.offsetX)));
  }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!d) return;
    e.preventDefault();
    cursor += d * (e.shiftKey ? 100 : 1);
    if (cursor < view[0] || cursor > view[1]) { const w = view[1] - view[0], a = Math.max(0, Math.min(tr.n - w, cursor - w / 2)); view = [a, a + w]; }
    show(true);
  });
  new ResizeObserver(() => { if (tr && canvas.clientWidth !== W) { layout(); draw(); } }).observe(canvas);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => draw());

  choose(PE.demos.find((d) => d.id === location.hash.slice(1)) || PE.demos[0]);
})();
