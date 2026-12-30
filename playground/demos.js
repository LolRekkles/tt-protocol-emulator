// What the playground can show: the programs, the wires on the board, what the
// host processor and any outside device do, and how to read the pins back.
// Decoders only look at the pins, never inside the engines.
"use strict";
(function (root) {
  const bitsOf = (byte) => Array.from({ length: 8 }, (_, i) => byte >> i & 1);
  const hex = (v, n = 2) => "0x" + (v >>> 0).toString(16).padStart(n, "0");
  const printable = (b) => b > 32 && b < 127 ? String.fromCharCode(b) : hex(b);
  const bytesOf = (text, max) => [...new TextEncoder().encode(text)].slice(0, max);

  // ------------------------------------------------------------- decoders
  function uart(tr, pin, bit) {
    const v = (t) => tr.level[Math.min(t, tr.n - 1)] >> pin & 1, out = [];
    for (let t = 1; t < tr.n; t++) {
      if (!v(t - 1) || v(t) || t + 9.5 * bit >= tr.n) continue;
      let b = 0;
      for (let i = 0; i < 8; i++) b |= v(Math.round(t + (i + 1.5) * bit)) << i;
      const ok = v(Math.round(t + 9.5 * bit));
      out.push({ t0: t, t1: Math.round(t + 10 * bit), text: ok ? printable(b) : "no stop bit", value: b, bad: !ok });
      t += Math.round(9.5 * bit);
    }
    return out;
  }

  function i2c(tr, sda, scl) {
    const out = [];
    let n = -1, v = 0, t0 = 0, first = false;
    for (let t = 1; t < tr.n; t++) {
      const a = tr.level[t - 1], b = tr.level[t];
      const c0 = a >> scl & 1, c1 = b >> scl & 1, d0 = a >> sda & 1, d1 = b >> sda & 1;
      if (c0 && c1 && d0 !== d1) {
        out.push({ t0: t, t1: t, text: d1 ? "stop" : "start", mark: true });
        n = d1 ? -1 : 0; first = !d1; v = 0;
      } else if (!c0 && c1 && n >= 0) {
        if (n === 0) t0 = t;
        if (n < 8) v = v << 1 | d1;
        if (++n === 9) {
          const what = first ? `${v & 1 ? "read" : "write"} ${hex(v >> 1)}` : hex(v);
          out.push({ t0, t1: t, text: `${what} ${d1 ? "nack" : "ack"}`, short: what, value: v, address: first, ack: !d1 });
          n = 0; v = 0; first = false;
        }
      }
    }
    return out;
  }

  function spi(tr, sck, cs, data) {
    const out = [];
    let n = 0, v = 0, t0 = 0;
    for (let t = 1; t < tr.n; t++) {
      if (tr.level[t] >> cs & 1) { n = 0; v = 0; continue; }
      if (!(tr.level[t - 1] >> sck & 1) && tr.level[t] >> sck & 1) {
        if (!n) t0 = t;
        v = v << 1 | tr.level[t] >> data & 1;
        if (++n === 8) { out.push({ t0, t1: t, text: printable(v), value: v }); n = 0; v = 0; }
      }
    }
    return out;
  }

  function ws2812(tr, pin, clkNs) {
    const out = [];
    let up = -1, n = 0, v = 0, t0 = 0;
    for (let t = 1; t < tr.n; t++) {
      const a = tr.level[t - 1] >> pin & 1, b = tr.level[t] >> pin & 1;
      if (!a && b) { up = t; if (!n) t0 = t; }
      if (a && !b && up >= 0) {
        v = v << 1 | +((t - up) * clkNs > 600);
        if (++n === 24) {
          const [g, r, bl] = [v >> 16 & 255, v >> 8 & 255, v & 255];
          const css = "#" + [r, g, bl].map((c) => c.toString(16).padStart(2, "0")).join("");
          out.push({ t0, t1: t, text: css, css });
          n = 0; v = 0;
        }
      }
    }
    return out;
  }

  // Low-speed USB. A line is the level of D+ in each bit time (0 = J, idle).
  const PID = { 0x69: "IN", 0xE1: "OUT", 0x2D: "SETUP", 0xC3: "DATA0", 0x4B: "DATA1", 0xD2: "ACK", 0x5A: "NAK", 0x1E: "STALL" };
  function crc(bits, width, poly) {
    const mask = 2 ** width - 1;
    let c = mask;
    for (const b of bits) c = (c << 1 ^ (b ^ c >> width - 1 ? poly : 0)) & mask;
    return Array.from({ length: width }, (_, i) => 1 - (c >> width - 1 - i & 1));
  }
  function usbLine(payload) {
    const out = [];
    let level = 0, ones = 0;
    for (const b of [0, 0, 0, 0, 0, 0, 0, 1, ...payload]) {
      level ^= 1 - b; out.push(level);
      ones = b ? ones + 1 : 0;
      if (ones === 6) { level ^= 1; out.push(level); ones = 0; }
    }
    return out;
  }
  const usbToken = (pid, addr, ep) => {
    const b = [...bitsOf(addr).slice(0, 7), ...bitsOf(ep).slice(0, 4)];
    return usbLine([...bitsOf(pid), ...b, ...crc(b, 5, 0x05)]);
  };
  const usbData = (pid, data) => {
    const b = data.flatMap(bitsOf);
    return usbLine([...bitsOf(pid), ...b, ...crc(b, 16, 0x8005)]);
  };
  function usbWords(line, reply) {
    const bits = [...bitsOf(line.length - 1).slice(0, 7).reverse(), +reply, ...line], out = [];
    for (let i = 0; i < bits.length; i += 32) out.push(bits.slice(i, i + 32).reduce((a, b, j) => (a | b << 31 - j) >>> 0, 0));
    return out;
  }
  function usbDecode(line) {
    const raw = line.map((l, i) => +(l === (i ? line[i - 1] : 0))), out = [];
    let ones = 1;
    for (let i = raw.indexOf(1) + 1; i < raw.length; i++) {
      out.push(raw[i]);
      ones = raw[i] ? ones + 1 : 0;
      if (ones === 6) { i++; ones = 0; }
    }
    const byte = (i) => out.slice(i, i + 8).reduce((a, b, j) => a | b << j, 0), bytes = [];
    for (let i = 0; i + 8 <= out.length; i += 8) bytes.push(byte(i));
    return { name: PID[bytes[0]] || "?", data: bytes.slice(1, -2), addr: bytes[1] & 0x7F };
  }
  function usb(tr, dp, dm, bit) {
    const out = [], p = (t) => tr.level[t] >> dp & 1, m = (t) => tr.level[t] >> dm & 1;
    for (let t = 1; t < tr.n; t++) {
      if (!(p(t) && !m(t))) continue;                   // idle until the first K
      const t0 = t, line = [];
      let next = t + bit / 2;
      for (; t < tr.n && (p(t) || m(t)); t++) {
        if (t > t0 && p(t) !== p(t - 1)) next = t + bit / 2;
        if (t >= next) { line.push(p(t)); next += bit; }
      }
      if (t >= tr.n) break;
      const d = usbDecode(line);
      const text = d.name === "IN" ? `IN, address ${d.addr}` : d.data.length ? `${d.name} ${d.data.map((b) => b.toString(16).padStart(2, "0")).join(" ")}` : d.name;
      out.push({ t0, t1: t, text, name: d.name, data: d.data, addr: d.addr });
      while (t < tr.n && !p(t) && !m(t)) t++;
    }
    return out;
  }

  /** A low-speed keyboard with one key report to give. */
  class Keyboard {
    constructor(chip, dp, dm, bit, report) {
      Object.assign(this, { chip, dp, dm, bit, line: usbData(0xC3, report), se0: 0, state: "listen", t: 0, acked: false });
    }
    clock() {
      const p = this.chip.level >> this.dp & 1, m = this.chip.level >> this.dm & 1;
      this.t++;
      if (this.state === "reply") {
        const i = Math.floor((this.t - 3 * this.bit) / this.bit);
        if (i < 0) return;
        const n = this.line.length;
        const [a, b] = i < n ? [this.line[i], 1 - this.line[i]] : i < n + 2 ? [0, 0] : i < n + 3 ? [0, 1] : [null, null];
        this.chip.drive(this.dp, a); this.chip.drive(this.dm, b);
        if (a === null) this.state = "acknowledge";
        return;
      }
      if (!p && !m) this.se0++;
      else {
        if (this.se0 > this.bit) {                       // end of a packet from the chip
          if (this.state === "listen") { this.state = "reply"; this.t = 0; }
          else { this.state = "done"; this.acked = true; }
        }
        this.se0 = 0;
      }
    }
  }

  /** An LM75-style I2C thermometer at address 0x48: two bytes, sixteenths of a degree. */
  class Thermometer {
    constructor(chip, sda, scl, celsius) {
      const raw = Math.round(celsius * 16) & 0xFFF;
      Object.assign(this, { chip, sda, scl, bytes: [raw >> 4, (raw & 15) << 4], d: 1, c: 1, n: -1, byte: -1, shift: 0, more: true, out: null, wait: 0 });
    }
    set(v) { this.out = v; this.wait = 10; }             // SDA changes 0.3 µs after SCL falls
    clock() {
      const d = this.chip.level >> this.sda & 1, c = this.chip.level >> this.scl & 1;
      if (this.wait && !--this.wait) this.chip.drive(this.sda, this.out);
      if (c && this.c && d !== this.d) {                 // START or STOP
        this.n = d ? -1 : 0; this.byte = -1; this.shift = 0; this.more = true;
        this.chip.drive(this.sda, null); this.wait = 0;
      } else if (c && !this.c && this.n >= 0) {
        if (this.n < 8) this.shift = this.shift << 1 | d;
        else if (this.byte >= 0) this.more = !d;         // the controller's ACK asks for another byte
        this.n++;
      } else if (!c && this.c && this.n >= 0) {
        if (this.n === 9) { this.n = this.more ? 0 : -1; this.byte++; }
        if (this.n < 0) this.set(null);
        else if (this.n === 8) {
          const mine = this.byte < 0 && this.shift === (0x48 << 1 | 1);
          if (this.byte < 0 && !mine) this.n = -1;
          this.set(mine ? 0 : null);
        } else this.set(this.byte >= 0 && !(this.bytes[this.byte % 2] >> 7 - this.n & 1) ? 0 : null);
      }
      this.d = d; this.c = c;
    }
  }

  // Key codes (USB HID usage tables) for what can be typed
  const KEYS = {};
  "abcdefghijklmnopqrstuvwxyz1234567890".split("").forEach((c, i) => { KEYS[c] = 4 + i; });
  const report = (ch) => {
    const low = ch.toLowerCase();
    return [ch !== low ? 2 : 0, 0, KEYS[low] || 0, 0, 0, 0, 0, 0];
  };
  const keyOf = (d) => {
    const c = Object.keys(KEYS).find((k) => KEYS[k] === d[2]);
    return c ? (d[0] & 0x22 ? c.toUpperCase() : c) : "nothing";
  };

  /** Keeps an engine's TX FIFO full from a list and collects what it pushes. */
  class Host {
    constructor(chip, e, words) { this.eng = chip.e[e]; this.words = words.slice(); this.got = []; }
    clock() {
      if (this.eng.rx.length) this.got.push(this.eng.pop());
      if (this.words.length && this.eng.tx.length < 4) this.eng.write(0x2B, this.words.shift());
    }
  }

  // The clock the layout is checked at. USB needs a multiple of 15 MHz, so it runs at 30.
  const MHZ = 100 / 3, UART_BIT = 290;
  const UART_TX = { CLKDIV: 145 }, UART_RX = { CLKDIV: 36 }, LEDS = { CLKDIV: 4 };

  const COLD_TO_HOT = ["#0067ff", "#00a3c8", "#00a35a", "#7fbf00", "#ffd000", "#ffa000", "#ff6a00", "#ff2d00"];
  /** A colour as the word the WS2812 program wants: green, red, blue from the top. */
  const grb = (css) => {
    const c = parseInt(css.slice(1), 16);
    return ((c >> 8 & 255) * 2 ** 24 + (c >> 16 & 255) * 2 ** 16 + (c & 255) * 2 ** 8) >>> 0;
  };

  const demos = [
    {
      id: "three", name: "Three at once", clockMHz: MHZ, device: "the thermometer",
      about: "Three engines, three protocols. Engine 0 reads a thermometer over I2C. While it takes the next reading, engine 1 sends the first one as text and engine 2 shows it on a strip of eight lights.",
      programs: ["i2c_ctrl", "uart_tx", "ws2812"], defines: [{ CLKDIV: 17, D: 9 }, UART_TX, LEDS],
      nets: [], pullUps: [0, 1],
      input: { label: "Temperature at the sensor, °C", kind: "number", value: "23.5", min: -40, max: 125, step: 0.5 },
      pins: [[0, "SDA"], [1, "SCL"], [8, "Serial out"], [12, "Light data"]],
      setup(chip, value) {
        const celsius = Math.max(-40, Math.min(125, parseFloat(value) || 0));
        const sensor = new Thermometer(chip, 0, 1, celsius);
        const read = [0x80000000, ((~0x91 & 0xFF) << 1) * 2 ** 22, 1 << 22, 0, 0xC0000000];
        const i2c = new Host(chip, 0, read), serial = new Host(chip, 1, []), lights = new Host(chip, 2, []);
        let told = false, idle = 0;
        return {
          clock() {
            sensor.clock(); i2c.clock(); serial.clock(); lights.clock();
            if (!told && i2c.got.length === 3) {         // the first reading is in: pass it on, take another
              told = true;
              const raw = ((i2c.got[1] >> 1 & 255) << 8 | i2c.got[2] >> 1 & 255) << 16 >> 20, t = raw / 16;
              serial.words.push(...bytesOf(t.toFixed(1) + "C", 8));
              const lit = Math.max(0, Math.min(8, Math.round(t / 5)));
              lights.words.push(...COLD_TO_HOT.map((c, k) => k < lit ? grb(c) : 0));
              i2c.words.push(...read);
            }
            const busy = !told || i2c.got.length < 6 || [i2c, serial, lights].some((h) => h.words.length || h.eng.tx.length || !h.eng.stalled);
            idle = busy ? 0 : idle + 1;
          },
          done: () => idle > 400, tail: 0, max: 60000,
        };
      },
      decode: (tr) => [{ name: "I2C bytes", spans: i2c(tr, 0, 1) }, { name: "Characters", spans: uart(tr, 8, UART_BIT) },
        { name: "Colours", spans: ws2812(tr, 12, 1000 / MHZ) }],
      result([bus, text, strip]) {
        const [a, b] = bus.spans.filter((s) => s.value !== undefined && !s.address);
        if (!b) return "The sensor was never read.";
        const t = ((a.value << 8 | b.value) << 16 >> 20) / 16, on = strip.spans.filter((s) => s.css !== "#000000").length;
        return `The sensor reads ${t.toFixed(1)} °C. The serial line sent “${text.spans.map((s) => s.text).join("")}”, and ${on} of ${strip.spans.length} lights are on.`;
      },
    },
    {
      id: "usb", name: "USB keyboard", clockMHz: 30, device: "the keyboard",
      about: "The chip has no USB hardware. One engine asks a keyboard for a key press, receives the answer and acknowledges it before the deadline, all in 31 instructions.",
      programs: ["usb_ls_host"], nets: [], pullUps: [7],
      input: { label: "Key pressed on the keyboard", value: "J", max: 1 },
      pins: [[6, "D+"], [7, "D-"]],
      setup(chip, value) {
        const kb = new Keyboard(chip, 6, 7, 20, report(value || " "));
        const h = new Host(chip, 0, [...usbWords(usbToken(0x69, 5, 1), true), ...usbWords(usbLine(bitsOf(0xD2)), false)]);
        return { clock() { h.clock(); kb.clock(); }, done: () => kb.acked, tail: 120, max: 12000 };
      },
      decode: (tr) => [{ name: "USB packets", spans: usb(tr, 6, 7, 20) }],
      result([d]) {
        const data = d.spans.find((s) => s.name === "DATA0"), ack = d.spans.some((s) => s.name === "ACK");
        return data ? `The keyboard sent “${keyOf(data.data)}”, and the engine ${ack ? "acknowledged it" : "did not acknowledge it"}.`
          : "The keyboard never answered.";
      },
    },
    {
      id: "i2c", name: "I2C, both ends", clockMHz: MHZ,
      about: "Two engines share one bus. Engine 0 is the controller; engine 1 is a memory chip that recognises its own address and holds the clock when it needs time.",
      programs: ["i2c_ctrl", "i2c_target"], defines: [{ CLKDIV: 4, D: 10 }, {}],
      nets: [[0, 2], [1, 3]], pullUps: [0, 1],
      input: { label: "Two characters to store and read back", value: "Hi", max: 2 },
      pins: [[0, "SDA", [2]], [1, "SCL", [3]]],
      setup(chip, value) {
        const data = bytesOf(value, 2), wr = (b) => ((~b & 0xFF) << 1) * 2 ** 22, rd = (ack) => +ack << 22;
        const START = 0x80000000, STOP = 0xC0000000;
        const words = [START, wr(0xA0), wr(0x10), ...data.map(wr), START, wr(0xA0), wr(0x10), START, wr(0xA1),
          ...data.map((_, i) => rd(i < data.length - 1)), STOP];
        const c = new Host(chip, 0, words), t = new Host(chip, 1, []);
        const mem = {};
        let ptr = 0, mode = "", first = false, set = false, idle = 0;
        const send = (b) => (((~b & 0xFF) << 1) * 2 ** 23) >>> 0;
        return {
          clock() {
            if (!set && chip.e[1].sleeping) { chip.e[1].write(0x27, (0x50 * 2 ** 25 + 2) >>> 0); set = true; }
            c.clock(); t.clock();
            idle = chip.level & 1 && chip.level >> 1 & 1 ? idle + 1 : 0;
            while (t.got.length) {                       // one reply for every event
              const w = t.got.shift();
              if (w & 0x200) { mode = w & 1 ? "read" : "write"; first = true; t.words.push(w & 1 ? send(mem[ptr++] || 0) : 1 << 23); }
              else if (mode === "write") { if (first) { ptr = w >> 1 & 255; first = false; } else mem[ptr++] = w >> 1 & 255; t.words.push(1 << 23); }
              else t.words.push(w & 1 ? 0 : send(mem[ptr++] || 0));
            }
          },
          done: () => c.got.length === 5 + 2 * data.length && idle > 250, tail: 0, max: 60000,
        };
      },
      decode: (tr) => [{ name: "I2C bytes", spans: i2c(tr, 0, 1) }],
      result([d]) {
        const s = d.spans, i = s.findIndex((x) => x.address && x.value & 1);
        const got = i < 0 ? [] : s.slice(i + 1).filter((x) => x.value !== undefined).map((x) => printable(x.value));
        return got.length ? `Read back from address 0x50: ${got.join(" ")}` : "Nothing was read back.";
      },
    },
    {
      id: "uart", name: "UART", clockMHz: MHZ,
      about: "Engine 0 sends text at 115200 baud, and engine 1 receives it over a wire. Engine 1 sleeps between characters until the line moves.",
      programs: ["uart_tx", "uart_rx"], defines: [UART_TX, UART_RX], nets: [[8, 15]], pullUps: [],
      input: { label: "Text to send", value: "Hello", max: 16 },
      pins: [[8, "TX to RX", [15]]],
      setup(chip, value) {
        const data = bytesOf(value, 16), tx = new Host(chip, 0, data), rx = new Host(chip, 1, []);
        this.rx = rx;
        return { clock() { tx.clock(); rx.clock(); }, done: () => rx.got.length >= data.length, tail: 600, max: 200000 };
      },
      decode: (tr) => [{ name: "Characters", spans: uart(tr, 8, UART_BIT) }],
      result() {
        const b = Uint8Array.from(this.rx.got, (w) => w >>> 24);
        return b.length ? `Engine 1 received “${new TextDecoder().decode(b)}”.` : "Engine 1 received nothing.";
      },
    },
    {
      id: "spi", name: "SPI, both ends", clockMHz: MHZ,
      about: "Engine 0 is the controller and engine 1 the peripheral. Each sends while it receives.",
      programs: ["spi_ctrl", "spi_target"], defines: [{ CLKDIV: 5 }, {}],
      nets: [[9, 17], [10, 18], [11, 19], [13, 16]], pullUps: [],
      input: { label: "Text from the controller (the peripheral answers in capitals)", value: "chip", max: 8 },
      pins: [[10, "CS"], [9, "SCK"], [11, "MOSI"], [13, "MISO"]],
      setup(chip, value) {
        const data = bytesOf(value, 8), up = bytesOf(value.toUpperCase(), 8);
        const c = new Host(chip, 0, []), t = new Host(chip, 1, up.map((b) => (b << 24) >>> 0));
        let n = 0;
        return {
          clock() {
            if (++n === 20) c.words.push(data.length * 8 - 1, ...data.map((b) => (b << 24) >>> 0));
            c.clock(); t.clock();
          },
          done: () => c.got.length >= data.length, tail: 100, max: 60000,
        };
      },
      decode: (tr) => [{ name: "Controller says", spans: spi(tr, 9, 10, 11) }, { name: "Peripheral says", spans: spi(tr, 9, 10, 13) }],
      result: ([a, b]) => `Sent “${a.spans.map((s) => s.text).join("")}” and got “${b.spans.map((s) => s.text).join("")}” back.`,
    },
    {
      id: "ws2812", name: "LED strip", clockMHz: MHZ,
      about: "WS2812 lights read a bit from how long each pulse lasts: 0.4 µs is a 0 and 0.8 µs is a 1. The colours below are measured from the wire.",
      programs: ["ws2812"], defines: [LEDS], nets: [], pullUps: [],
      input: { label: "Colours", kind: "colours", value: "#ff2d00 #ffb000 #00a35a #0067ff #a000ff" },
      pins: [[12, "DIN"]],
      setup(chip, value) {
        const px = value.split(" ");
        const h = new Host(chip, 0, px.map(grb));
        let quiet = 0;
        return {
          clock() { h.clock(); quiet = chip.level >> 12 & 1 || h.words.length ? 0 : quiet + 1; },
          done: () => quiet > 300, tail: 0, max: 60000,
        };
      },
      decode: (tr) => [{ name: "Colours", spans: ws2812(tr, 12, 1000 / MHZ) }],
      result: ([d]) => `${d.spans.length} lights lit.`,
    },
    {
      id: "own", name: "Your own", clockMHz: MHZ,
      about: "Start from a square wave and make your own signal. Pins P8 to P14 are outputs; the full instruction set is in docs/reference.md.",
      programs: ["square_wave"], nets: [], pullUps: [],
      pins: [[8, "P8"], [9, "P9"], [10, "P10"], [11, "P11"], [12, "P12"]],
      setup: () => ({ clock() {}, done: () => false, tail: 0, max: 400 }),
      decode: () => [],
      result: () => "",
    },
  ];

  const SQUARE = `; A square wave on P8 and a slower one on P9.
.program square_wave
.clkdiv 1
.set_pins P8 2           ; set writes P8 and P9 together
.own P8-P9
.wrap_target
    set pins, 1 [4]      ; [n] waits n more ticks
    set pins, 0 [4]
    set pins, 3 [4]
    set pins, 2 [4]
.wrap
`;

  /** Each engine's program as the page shows it, with this demo's settings written in. */
  function sources(demo) {
    return demo.programs.map((name, i) => Object.entries((demo.defines || [])[i] || {}).reduce((text, [k, v]) => {
      const line = new RegExp(`^\\.define ${k}\\s.*$`, "m");
      if (!line.test(text)) throw new Error(`${name} has no setting ${k}`);
      return text.replace(line, `.define ${k} ${v}`.padEnd(32) + ` ; set for ${demo.clockMHz.toFixed(1)} MHz`);
    }, root.programs[name]));
  }

  /** Run a demo from reset. texts: the text of each engine's program. */
  function simulate(demo, texts, value) {
    const images = texts.map((text, i) => {
      try { return root.pasm.assemble(text); }
      catch (e) { e.engine = i; throw e; }
    });
    const chip = new root.Chip(demo);
    images.forEach((img, i) => chip.load(i, img));
    chip.clock();
    for (let i = 0; i < 3; i++) chip.clock();
    images.forEach((_, i) => chip.start(i));
    chip.clock();
    const io = demo.setup(chip, value);
    const cap = io.max + io.tail + 1, U = () => new Uint32Array(cap);
    const tr = { n: 0, level: U(), oe: U(), val: U(), ext: U(), extVal: U(), finished: false,
      eng: images.map(() => ({ pc: U(), x: U(), y: U(), isr: U(), osr: U() })) };
    let left = -1;
    while (tr.n < cap && left !== 0) {
      const t = tr.n++;
      tr.level[t] = chip.level; tr.oe[t] = chip.oe; tr.val[t] = chip.val; tr.ext[t] = chip.extEn; tr.extVal[t] = chip.extVal;
      tr.eng.forEach((s, i) => {
        const e = chip.e[i];
        s.pc[t] = e.pc | e.sleeping << 5 | e.stalled << 6; s.x[t] = e.x; s.y[t] = e.y; s.isr[t] = e.isr; s.osr[t] = e.osr;
      });
      io.clock();
      chip.clock();
      if (left > 0) left--;
      else if (left < 0 && io.done()) { left = io.tail; tr.finished = true; if (!left) break; }
    }
    tr.images = images;
    tr.rows = demo.decode(tr);
    tr.result = demo.result(tr.rows);
    return tr;
  }

  root.demos = demos;
  root.simulate = simulate;
  root.sources = sources;
  root.SQUARE = SQUARE;
})(typeof module !== "undefined" ? (module.exports = Object.assign(module.exports, require("./engine.js"), require("./programs.js"))) : (window.PE = window.PE || {}));
