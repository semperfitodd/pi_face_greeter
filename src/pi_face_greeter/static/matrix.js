"use strict";

/** Falling green characters, like cmatrix. */
const matrix = {
  canvas: document.getElementById("matrix"),
  glyphs: "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789$+-*/=%\"'#&_(),.;:?!\\|{}<>[]^~",
  size: 20,
  stepMs: 55,
  drops: [],
  timer: null,

  start() {
    clearTimeout(this.stopping);
    if (this.timer) return;
    const { canvas, size } = this;
    canvas.width = innerWidth;
    canvas.height = innerHeight;
    const rows = canvas.height / size;
    this.drops = Array.from({ length: Math.ceil(canvas.width / size) }, () => ({
      row: -Math.random() * rows,
      speed: 0.4 + Math.random() * 0.6,
    }));
    this.timer = setInterval(() => this.step(), this.stepMs);
  },

  step() {
    const { canvas, size } = this;
    const ctx = canvas.getContext("2d");
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = "rgba(0, 0, 0, 0.09)";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-over";
    ctx.font = `bold ${size}px ui-monospace, "DejaVu Sans Mono", monospace`;
    this.drops.forEach((drop, column) => {
      const before = Math.floor(drop.row);
      drop.row += drop.speed;
      const row = Math.floor(drop.row);
      if (row === before || row < 0) return;
      this.draw(ctx, column, before, "#22c55e");
      this.draw(ctx, column, row, "#d6ffe3");
      if (row * size > canvas.height && Math.random() > 0.9) drop.row = -Math.random() * 12;
    });
  },

  draw(ctx, column, row, color) {
    const { size, glyphs } = this;
    ctx.clearRect(column * size, row * size, size, size);
    ctx.fillStyle = color;
    ctx.fillText(glyphs[Math.floor(Math.random() * glyphs.length)], column * size, (row + 0.8) * size);
  },

  /** Keeps falling while CSS fades it out. */
  stop() {
    if (!this.timer) return;
    clearTimeout(this.stopping);
    this.stopping = setTimeout(() => {
      clearInterval(this.timer);
      this.timer = null;
      this.canvas.getContext("2d").clearRect(0, 0, this.canvas.width, this.canvas.height);
    }, 1500);
  },
};
