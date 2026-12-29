"use strict";

/** The conversation as text messages: the person on the right, the robot on the left, newest at the bottom. */
const chat = {
  box: document.getElementById("chat"),
  talking: new Set(["listening", "thinking", "speaking"]),
  lingerMs: 8_000,
  lines: [],
  hearing: "",
  active: false,
  clearTimer: null,

  onState(state) {
    this.active = this.talking.has(state);
    this.scheduleClear();
  },

  onTranscript(lines) {
    this.lines = lines;
    this.hearing = "";
    this.draw();
  },

  onPartial(text) {
    this.hearing = text;
    this.draw();
  },

  draw() {
    const messages = this.lines.map(({ who, text }) => this.message(who, text));
    if (this.hearing) messages.push(this.message("user hearing", this.hearing));
    this.box.replaceChildren(...messages);
    this.scheduleClear();
  },

  message(kind, text) {
    const bubble = document.createElement("p");
    bubble.className = kind;
    bubble.textContent = text;
    return bubble;
  },

  scheduleClear() {
    clearTimeout(this.clearTimer);
    if (this.active) return;
    this.clearTimer = setTimeout(() => {
      this.lines = [];
      this.hearing = "";
      this.box.replaceChildren();
    }, this.lingerMs);
  },
};
