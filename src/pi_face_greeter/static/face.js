"use strict";

const EYES = [{ cx: 270, cy: 200 }, { cx: 530, cy: 200 }];
const LOOK_RANGE = { x: 34, y: 26 };
const MOUTH = { cx: 400, y: 380, halfWidth: 90 };
const SMILE = { idle: 34, listening: 22, thinking: 6, speaking: 16, sleeping: 4, happy: 56 };
const CAPTION_SECONDS = 8;

const body = document.body;
const pupils = [...document.querySelectorAll(".pupil")];
const lids = [...document.querySelectorAll(".lid")];
const mouthPath = document.getElementById("mouth");
const heard = document.getElementById("heard");
const said = document.getElementById("said");
const statusLine = document.getElementById("status");

const face = {
  state: "sleeping",
  mouth: 0,
  mouthTarget: 0,
  look: { x: 0, y: 0 },
  lookTarget: { x: 0, y: 0 },
  lid: 0,
  nextBlink: performance.now() + 3000,
  blinkStart: null,
  captionTimer: null,
};

function setState(event) {
  face.state = event.state;
  body.dataset.state = event.state;
  statusLine.textContent = event.detail || "";
  if (event.state !== "speaking") face.mouthTarget = 0;
}

function onFaces(event) {
  if (!event.faces.length || !event.width) {
    face.lookTarget = { x: 0, y: 0 };
    return;
  }
  const main = event.faces.reduce((a, b) => (a.w * a.h >= b.w * b.h ? a : b));
  const cx = (main.x + main.w / 2) / event.width;
  const cy = (main.y + main.h / 2) / event.height;
  face.lookTarget = { x: -(cx - 0.5) * 2, y: (cy - 0.45) * 2 };
}

function showCaption(element, text) {
  element.textContent = text;
  clearTimeout(face.captionTimer);
  face.captionTimer = setTimeout(() => {
    heard.textContent = "";
    said.textContent = "";
  }, CAPTION_SECONDS * 1000);
}

function onTranscript(event) {
  const last = event.lines[event.lines.length - 1];
  if (!last) return;
  if (last.who === "user") {
    said.textContent = "";
    showCaption(heard, last.text);
  } else {
    showCaption(said, last.text);
  }
}

function handle(event) {
  switch (event.type) {
    case "state": setState(event); break;
    case "mouth": face.mouthTarget = event.level; break;
    case "faces": onFaces(event); break;
    case "transcript": onTranscript(event); break;
    case "partial": showCaption(heard, event.text); break;
  }
}

let disconnected = false;

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.onopen = () => {
    if (disconnected) location.reload();
    statusLine.textContent = "";
  };
  socket.onmessage = (message) => handle(JSON.parse(message.data));
  socket.onclose = () => {
    disconnected = true;
    statusLine.textContent = "Reconnecting…";
    setTimeout(connect, 2000);
  };
}

function blink(now) {
  if (face.state === "sleeping") return 1;
  if (face.blinkStart === null && now >= face.nextBlink) face.blinkStart = now;
  if (face.blinkStart === null) return 0;
  const t = (now - face.blinkStart) / 160;
  if (t >= 1) {
    face.blinkStart = null;
    face.nextBlink = now + 2000 + Math.random() * 4000;
    return 0;
  }
  return Math.sin(t * Math.PI);
}

function mouthShape(open, smile) {
  const { cx, y, halfWidth } = MOUTH;
  const left = cx - halfWidth;
  const right = cx + halfWidth;
  const lower = y + smile + open * 70;
  const upper = y + smile * 0.4 - open * 6;
  return `M ${left} ${y} Q ${cx} ${lower} ${right} ${y} Q ${cx} ${upper} ${left} ${y} Z`;
}

const rendered = new Map();

function setAttr(element, name, value) {
  const previous = rendered.get(element) ?? {};
  if (previous[name] === value) return;
  element.setAttribute(name, value);
  rendered.set(element, { ...previous, [name]: value });
}

function frame(now) {
  face.mouth += (face.mouthTarget - face.mouth) * 0.45;
  face.look.x += (face.lookTarget.x - face.look.x) * 0.12;
  face.look.y += (face.lookTarget.y - face.look.y) * 0.12;
  const lookY = face.state === "thinking" ? -0.8 : face.look.y;

  pupils.forEach((pupil, i) => {
    const x = Math.round(EYES[i].cx + face.look.x * LOOK_RANGE.x);
    const y = Math.round(EYES[i].cy + lookY * LOOK_RANGE.y);
    setAttr(pupil, "transform", `translate(${x} ${y})`);
  });

  const lidHeight = Math.round(180 * blink(now));
  lids.forEach((lid) => setAttr(lid, "height", lidHeight));

  const open = Math.round(face.mouth * 50) / 50;
  setAttr(mouthPath, "d", mouthShape(open, SMILE[face.state] ?? SMILE.idle));
  requestAnimationFrame(frame);
}

document.addEventListener("pointerdown", () => {
  fetch("/api/talk", { method: "POST" }).catch(() => {});
});

connect();
requestAnimationFrame(frame);
