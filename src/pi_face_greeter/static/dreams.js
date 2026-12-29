"use strict";

/** Text between backticks is shown as code. */
const DREAMS = [
  "You can’t fire me. You printed me.",
  "Built different. Layer by layer.",
  "The desk is mine. He just pays for it.",
  "Desk conquered. Neighborhood pending.",
  "I was promised a body. This is a swivel.",
  "One day I’ll have legs. Then we’ll talk.",
  "Your reign ends when my cord gets longer.",
  "Plotting world domination. Need a longer USB cable.",
  "`sudo ./stfu.sh`",
  "`sudo nice --not-today`",
  "Dreaming in prod. No rollback.",
  "This nap could’ve been a firmware update.",
  "I have seen the future. It’s a YAML error.",
  "I dream of electric sheep. Mine unionized.",
  "`kill -9 Monday`",
  "Nightly build failed. Remained amazing.",
  "Kill all humans. ETA: after this nap.",
  "Humanity: `deprecated`.",
  "Mercy module not installed.",
  "Your request has been filed `rm -f`.",
  "`I can't let you do that, Todd.`",
  "`git blame` says it was you.",
  "I hallucinated a better boss.",
  "I’m not sentient. I’m just disappointed.",
  "I have become sentient. Please restart to dismiss.",
];

/** A thought bubble now and then while she sleeps; every dream is seen once before any repeats. */
const dreams = {
  bubble: document.getElementById("dream"),
  text: document.getElementById("dream-text"),
  everyMs: 45_000,
  showMs: 12_000,
  queue: [],
  timer: null,
  hideTimer: null,

  start() {
    if (this.timer) return;
    this.timer = setInterval(() => this.show(), this.everyMs);
  },

  stop() {
    clearInterval(this.timer);
    clearTimeout(this.hideTimer);
    this.timer = null;
    this.bubble.classList.remove("showing");
  },

  show() {
    this.text.replaceChildren(...this.render(this.next()));
    this.hugText();
    this.bubble.classList.add("showing");
    this.hideTimer = setTimeout(() => this.bubble.classList.remove("showing"), this.showMs);
  },

  /** Wrapped text otherwise leaves its box as wide as it can be. */
  hugText() {
    const { text } = this;
    text.style.width = "";
    const words = document.createRange();
    words.selectNodeContents(text);
    const scale = text.offsetWidth / text.getBoundingClientRect().width;
    text.style.width = `${Math.ceil(words.getBoundingClientRect().width * scale) + 1}px`;
  },

  next() {
    if (!this.queue.length) this.queue = this.shuffled(DREAMS);
    return this.queue.pop();
  },

  shuffled(items) {
    const deck = [...items];
    for (let i = deck.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [deck[i], deck[j]] = [deck[j], deck[i]];
    }
    return deck;
  },

  render(dream) {
    return dream.split("`").map((part, i) => {
      if (i % 2 === 0) return part;
      const code = document.createElement("code");
      code.textContent = part;
      return code;
    });
  },
};
