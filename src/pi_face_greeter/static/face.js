"use strict";

const EYES = [{ cx: 270, cy: 200 }, { cx: 530, cy: 200 }];
const LOOK_RANGE = { x: 34, y: 26 };
const MOUTH = { cx: 400, y: 380, halfWidth: 90 };
const SMILE = { idle: 34, listening: 22, thinking: 6, speaking: 16, sleeping: 4, waking: 12, glitching: 0, shaking: 8, happy: 56 };
const WAKING = [
  { at: 0.0, lid: 1, mouth: 0, x: 0, y: 0 },
  { at: 0.9, lid: 1, mouth: 0, x: 0, y: 0.6 },
  { at: 1.8, lid: 0.62, mouth: 0, x: 0, y: 0.6 },
  { at: 2.3, lid: 0.78, mouth: 0, x: 0, y: 0.6 },
  { at: 2.9, lid: 0.55, mouth: 0.1, x: 0, y: 0.4 },
  { at: 3.5, lid: 1, mouth: 0.9, x: 0, y: 0 },
  { at: 4.5, lid: 1, mouth: 1, x: 0, y: 0 },
  { at: 5.0, lid: 0.6, mouth: 0, x: 0, y: 0 },
  { at: 5.4, lid: 0.3, mouth: 0, x: 0, y: 0 },
  { at: 5.6, lid: 1, mouth: 0, x: 0, y: 0 },
  { at: 5.8, lid: 0.15, mouth: 0, x: 0, y: 0 },
  { at: 6.4, lid: 0.15, mouth: 0, x: -0.9, y: 0 },
  { at: 7.0, lid: 0.1, mouth: 0, x: 0.9, y: 0 },
  { at: 7.6, lid: 0, mouth: 0, x: 0, y: 0 },
  { at: 9.0, lid: 1, mouth: 0, x: 0, y: 0.6 },
];
/** Eyes creep open, a yawn, a blink, a look around; then she nods off again and it repeats. */
const WAKING_LOOP_FROM = 0.9;
const CAPTION_SECONDS = 8;

const body = document.body;
const faceSvg = document.getElementById("face");
const consoleBox = document.getElementById("console");
const pupils = [...document.querySelectorAll(".pupil")];
const lids = [...document.querySelectorAll(".lid")];
const mouthPath = document.getElementById("mouth");
const heard = document.getElementById("heard");
const said = document.getElementById("said");
const statusLine = document.getElementById("status");

const face = {
  state: "sleeping",
  stateSince: performance.now(),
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
  if (event.state !== face.state) face.stateSince = performance.now();
  face.state = event.state;
  body.dataset.state = event.state;
  statusLine.textContent = event.detail || "";
  if (event.state === "matrix" || event.state === "updating") matrix.start();
  else matrix.stop();
  if (event.state === "sleeping") dreams.start();
  else dreams.stop();
  if (event.state === "glitching") consoleBox.textContent = "Updating…";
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
    case "console": consoleBox.textContent = event.lines.join("\n"); break;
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

function wakingPose(t) {
  const end = WAKING[WAKING.length - 1].at;
  if (t > end) t = WAKING_LOOP_FROM + ((t - end) % (end - WAKING_LOOP_FROM));
  const next = Math.max(1, WAKING.findIndex((pose) => pose.at >= t));
  const [a, b] = [WAKING[next - 1], WAKING[next]];
  const k = Math.min(1, Math.max(0, (t - a.at) / (b.at - a.at)));
  const eased = k * k * (3 - 2 * k);
  const mix = (key) => a[key] + (b[key] - a[key]) * eased;
  return { lid: mix("lid"), mouth: mix("mouth"), x: mix("x"), y: mix("y") };
}

const POSES = { waking: wakingPose, glitching: glitchingPose, shaking: shakingPose };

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

function mouthShape(open, smile, yawn) {
  const { cx, y, halfWidth } = MOUTH;
  const half = halfWidth - yawn * 48;
  const left = cx - half;
  const right = cx + half;
  const lower = y + smile + open * 70;
  const upper = y + smile * 0.4 - open * 6 - yawn * 72;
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
  const pose = POSES[face.state]?.((now - face.stateSince) / 1000);
  if (pose) {
    face.mouthTarget = pose.mouth;
    face.look.x = pose.x;
    face.look.y = pose.y;
  }
  const { shiftX = 0, shiftY = 0, tilt = 0 } = pose ?? {};
  const transform = `translate(${shiftX.toFixed(1)}px, ${shiftY.toFixed(1)}px) rotate(${tilt.toFixed(2)}deg)`;
  if (faceSvg.style.transform !== transform) faceSvg.style.transform = transform;
  face.mouth += (face.mouthTarget - face.mouth) * 0.45;
  if (!pose) {
    face.look.x += (face.lookTarget.x - face.look.x) * 0.12;
    face.look.y += (face.lookTarget.y - face.look.y) * 0.12;
  }
  const lookY = face.state === "thinking" ? -0.8 : face.look.y;

  pupils.forEach((pupil, i) => {
    const x = Math.round(EYES[i].cx + face.look.x * LOOK_RANGE.x);
    const y = Math.round(EYES[i].cy + lookY * LOOK_RANGE.y);
    setAttr(pupil, "transform", `translate(${x} ${y})`);
  });

  const lid = pose ? pose.lid : blink(now);
  body.classList.toggle("eyes-shut", Boolean(pose) && lid > 0.97);
  const lidHeight = Math.round(180 * lid);
  lids.forEach((lid) => setAttr(lid, "height", lidHeight));

  const open = Math.round(face.mouth * 50) / 50;
  setAttr(mouthPath, "d", mouthShape(open, SMILE[face.state] ?? SMILE.idle, face.state === "waking" ? open : 0));
  requestAnimationFrame(frame);
}

document.addEventListener("pointerdown", () => {
  fetch("/api/talk", { method: "POST" }).catch(() => {});
});

connect();
requestAnimationFrame(frame);
