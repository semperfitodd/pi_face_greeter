"use strict";

const $ = (id) => document.getElementById(id);
const ENROLL_POLL_MS = 400;
const STATUS_POLL_MS = 3000;
const LOGS_POLL_MS = 5000;
const RESTART_WAIT_MS = 2000;
const TOAST_MS = 3500;
const PAGES = {
  status: ["Dashboard", "Health of the robot and the Pi she runs on"],
  live: ["Live", "What she sees and hears right now"],
  owner: ["Owner", "You, your office, and the connectors only your face unlocks"],
  people: ["People", "Family, friends, and visitors she knows"],
  visits: ["Visits", "Who stopped by and when"],
  logs: ["Logs", "The robot's activity log"],
  settings: ["Settings", "How she looks, sounds, and behaves"],
};
const STATE_TEXT = {
  waking: "Waking up",
  glitching: "Updating",
  matrix: "Updating",
  updating: "Updating",
  shaking: "Coming back",
  sleeping: "Asleep · say Hey Freyja",
  listening: "Listening",
  thinking: "Thinking",
  speaking: "Talking",
  happy: "Saying hi",
  offline: "Can't reach the robot",
};

let polling = null;
let socket = null;
let faces = null;
let settings = null;
const edits = {};

async function api(path, options = {}) {
  const init = { ...options, headers: { "Content-Type": "application/json" } };
  if (options.body !== undefined) init.body = JSON.stringify(options.body);
  const response = await fetch(`/api/${path}`, init);
  if (response.status === 401 && path !== "login") {
    showLogin();
    throw new Error("Log in first");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    const detail =
      typeof problem.detail === "string"
        ? problem.detail
        : Array.isArray(problem.detail)
          ? problem.detail.map((item) => `${item.loc.at(-1).replace("_", " ")}: ${item.msg}`).join("; ")
          : response.statusText;
    throw new Error(detail);
  }
  return response.status === 204 || response.status === 202 ? null : response.json();
}

function toast(message, kind = "ok") {
  const item = document.createElement("div");
  item.className = `toast ${kind}`;
  item.innerHTML = `<svg class="icon"><use href="#i-${kind === "error" ? "alert" : "check"}"/></svg>`;
  item.append(message);
  $("toasts").append(item);
  setTimeout(() => item.remove(), TOAST_MS);
}

function guard(action) {
  return async (event) => {
    event?.preventDefault?.();
    try {
      await action(event);
    } catch (error) {
      toast(error.message, "error");
    }
  };
}

function quietly(action) {
  return () => action().catch((error) => console.warn(error));
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never";
}

function bytes(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  return `${n.toFixed(n < 10 && i ? 1 : 0)} ${units[i]}`;
}

function duration(seconds) {
  if (seconds == null) return "–";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

function level(element, value, warnAt, badAt) {
  element.classList.remove("good", "warn", "bad");
  if (value == null) return;
  element.classList.add(value >= badAt ? "bad" : value >= warnAt ? "warn" : "good");
}

function setList(element, entries) {
  element.replaceChildren(
    ...entries.flatMap(([term, value]) => {
      const dt = document.createElement("dt");
      dt.textContent = term;
      const dd = document.createElement("dd");
      dd.textContent = value ?? "–";
      return [dt, dd];
    }),
  );
}

function showLogin(message = "") {
  $("login").hidden = false;
  $("app").hidden = true;
  $("login-error").textContent = message;
  stopPolling();
  socket?.close();
  setTimeout(() => $("pin").focus(), 0);
}

async function showApp() {
  $("login").hidden = true;
  $("app").hidden = false;
  connect();
  quietly(loadPendingCount)();
  quietly(loadSettings)();
  await openPage();
}

// Navigation

function currentPage() {
  const name = location.hash.slice(1);
  return name in PAGES ? name : "status";
}

function stopPolling() {
  clearInterval(polling);
  polling = null;
  $("camera").removeAttribute("src");
}

function every(ms, action) {
  const run = quietly(action);
  polling = setInterval(run, ms);
  return run();
}

async function openPage() {
  stopPolling();
  const page = currentPage();
  const [title, sub] = PAGES[page];
  $("page-title").textContent = title;
  $("page-sub").textContent = sub;
  document.title = `${title} · ${$("brand-name").textContent} admin`;
  for (const name of Object.keys(PAGES)) {
    $(`page-${name}`).classList.toggle("active", name === page);
  }
  for (const link of document.querySelectorAll("[data-page]")) {
    link.classList.toggle("active", link.dataset.page === page);
  }
  $("savebar").hidden = page !== "settings" || !Object.keys(edits).length;
  switch (page) {
    case "status":
      await Promise.all([every(STATUS_POLL_MS, loadSystem), quietly(loadRobot)(), quietly(loadSetup)()]);
      break;
    case "live":
      $("camera").src = `/api/camera.mjpg?t=${Date.now()}`;
      drawFaces();
      break;
    case "owner":
      await loadOwner();
      break;
    case "people":
      await loadPeople();
      break;
    case "visits":
      await loadVisits();
      break;
    case "logs":
      await every(LOGS_POLL_MS, loadLogs);
      break;
    case "settings":
      await Promise.all([loadKeys(), loadVolume(), loadSettings()]);
      break;
  }
}

window.addEventListener("hashchange", guard(openPage));

// Dashboard

async function loadSystem() {
  const s = await api("system");

  $("temp").textContent = s.temperature_c == null ? "–" : `${s.temperature_c.toFixed(1)}°C`;
  level($("temp"), s.temperature_c, 70, 80);
  $("fan").textContent = s.fan_rpm == null ? "No fan reading" : `Fan ${Math.round(s.fan_rpm).toLocaleString()} rpm`;

  $("cpu").textContent = s.cpu_percent == null ? "–" : `${Math.round(s.cpu_percent)}%`;
  level($("cpu"), s.cpu_percent, 70, 90);
  const parts = [`${s.cores} cores`];
  if (s.cpu_mhz) parts.push(`${(s.cpu_mhz / 1000).toFixed(1)} GHz`);
  if (s.load) parts.push(`load ${s.load[0]}`);
  $("load").textContent = parts.join(" · ");

  for (const key of ["memory", "disk"]) {
    const part = s[key];
    if (!part) continue;
    const share = (100 * part.used) / part.total;
    $(key).textContent = `${Math.round(share)}%`;
    level($(key), share, 80, 92);
    $(`${key}-bar`).style.width = `${share}%`;
    $(`${key}-bar`).style.background = share >= 92 ? "var(--danger)" : share >= 80 ? "var(--warn)" : "";
    $(`${key}-sub`).textContent = `${bytes(part.used)} of ${bytes(part.total)}`;
  }

  $("power").textContent = s.supply_volts == null ? "–" : `${s.supply_volts.toFixed(2)} V`;
  level($("power"), s.supply_volts == null ? null : 5.2 - s.supply_volts, 0.35, 0.45);
  const throttle = s.throttling;
  $("throttle").textContent = !throttle
    ? "No power reading"
    : throttle.now.length
      ? `Now: ${throttle.now.join(", ")}`
      : throttle.since_boot.length
        ? `Dipped since boot (${throttle.since_boot.join(", ")})`
        : "Steady since boot";

  $("wifi").textContent = s.wifi_dbm == null ? "–" : s.wifi_dbm >= -60 ? "Strong" : s.wifi_dbm >= -70 ? "Fair" : "Weak";
  level($("wifi"), s.wifi_dbm == null ? null : -s.wifi_dbm, 67, 75);
  $("ip").textContent = [s.wifi_dbm != null && `${s.wifi_dbm} dBm`, s.ip].filter(Boolean).join(" · ");

  setList($("system-facts"), [
    ["Device", s.model],
    ["Name", s.hostname],
    ["Operating system", s.os],
    ["Kernel", s.kernel],
    ["Pi up for", duration(s.uptime_seconds)],
    ["Robot up for", duration(s.app.uptime_seconds)],
    ["Robot memory", s.app.memory ? bytes(s.app.memory) : null],
  ]);

  const alerts = [];
  if (s.temperature_c >= 80) alerts.push(["bad", `Running hot at ${s.temperature_c.toFixed(0)}°C. Check the fan and airflow.`]);
  if (throttle?.now.includes("under-voltage")) alerts.push(["bad", "Under-voltage right now: the power supply isn't keeping up."]);
  else if (throttle?.since_boot.includes("under-voltage")) alerts.push(["warn", "The power supply dipped too low since the Pi started. The official 27 W Pi 5 supply avoids this."]);
  if (s.disk && s.disk.used / s.disk.total > 0.9) alerts.push(["bad", "Storage is over 90% full."]);
  $("alerts").replaceChildren(
    ...alerts.map(([kind, text]) => {
      const card = document.createElement("div");
      card.className = `alert ${kind}`;
      card.innerHTML = `<svg class="icon ${kind}"><use href="#i-alert"/></svg>`;
      const span = document.createElement("span");
      span.textContent = text;
      card.append(span);
      return card;
    }),
  );
}

async function loadRobot() {
  const r = await api("robot");
  $("brand-name").textContent = r.assistant;
  const on = (value) => (value ? "On" : "Off");
  setList($("robot-facts"), [
    ["Owner", r.owner ?? "Not set"],
    ["Brain", r.claude_key ? r.claude_model : "No Claude API key"],
    ["Voice", r.voice],
    ["Wake word", r.wake_word ? r.wake_word.replace(/\.onnx$/, "").replaceAll("_", " ") : "Off"],
    ["Microphone", r.microphone ? "Connected" : "Not connected"],
    ["Camera", on(r.camera)],
    ["Weather", r.weather ? "On" : "Off (no location set)"],
    ["Calendar", r.calendar ? "Signed in" : "Not signed in"],
  ]);
}

async function loadPendingCount() {
  const people = await api("people");
  const pending = people.filter((p) => p.status === "pending").length;
  $("pending-count").hidden = !pending;
  $("pending-count").textContent = pending;
}

// Live

function connect() {
  if (socket && socket.readyState <= WebSocket.OPEN) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.onmessage = (message) => onEvent(JSON.parse(message.data));
  socket.onclose = () => {
    showState("offline");
    if (!$("app").hidden) setTimeout(connect, 2000);
  };
}

function showState(state) {
  $("state-dot").className = `dot ${state}`;
  $("robot-state").textContent = state;
  $("robot-detail").textContent = STATE_TEXT[state] ?? "";
}

function onEvent(event) {
  switch (event.type) {
    case "state":
      showState(event.state);
      if (event.state !== "listening") $("partial").textContent = "";
      break;
    case "faces":
      faces = event;
      drawFaces();
      break;
    case "transcript":
      renderTranscript(event.lines);
      break;
    case "partial":
      $("partial").textContent = event.text ? `Hearing: “${event.text}”` : "";
      break;
  }
}

function drawFaces() {
  const canvas = $("boxes");
  const rect = canvas.getBoundingClientRect();
  if (!rect.width) return;
  canvas.width = rect.width * devicePixelRatio;
  canvas.height = rect.height * devicePixelRatio;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!faces) return;
  const sx = canvas.width / faces.width;
  const sy = canvas.height / faces.height;
  const px = devicePixelRatio;
  ctx.lineWidth = 2.5 * px;
  ctx.font = `600 ${12.5 * px}px system-ui, sans-serif`;
  for (const face of faces.faces) {
    const color = face.name ? "#34d399" : "#fbbf24";
    const [x, y, w, h] = [face.x * sx, face.y * sy, face.w * sx, face.h * sy];
    ctx.strokeStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, 10 * px);
    ctx.stroke();
    const label = face.name ?? "Unknown";
    const pad = 7 * px;
    const height = 22 * px;
    const top = Math.max(0, y - height - 6 * px);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.roundRect(x, top, ctx.measureText(label).width + pad * 2, height, 6 * px);
    ctx.fill();
    ctx.fillStyle = "#04122a";
    ctx.fillText(label, x + pad, top + height - 7 * px);
  }
}

window.addEventListener("resize", drawFaces);

function renderTranscript(lines) {
  $("transcript-empty").hidden = lines.length > 0;
  $("transcript").replaceChildren(
    ...lines.map((line) => {
      const item = document.createElement("li");
      item.className = line.who;
      const who = document.createElement("span");
      who.className = "who";
      who.textContent = line.who === "user" ? "Heard" : $("brand-name").textContent;
      item.append(who, line.text);
      return item;
    }),
  );
  $("transcript").scrollTop = $("transcript").scrollHeight;
}

$("camera").onerror = () => {
  if ($("camera").getAttribute("src")) $("camera-note").textContent = "The camera isn't available right now.";
};

$("talk").onclick = guard(async () => {
  await api("talk", { method: "POST" });
  toast("She's listening.");
});

// People

async function loadFacts(personId, list, onCount) {
  const facts = await api(`people/${personId}/facts`);
  onCount(facts.length);
  list.replaceChildren(
    ...facts.map((fact) => {
      const item = document.createElement("li");
      const text = document.createElement("span");
      text.textContent = fact.text;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "✕";
      remove.title = "Forget this";
      remove.onclick = guard(async () => {
        await api(`facts/${fact.id}`, { method: "DELETE" });
        await loadFacts(personId, list, onCount);
      });
      item.append(text, remove);
      return item;
    }),
  );
}

function things(count) {
  return `${count} ${count === 1 ? "thing" : "things"}`;
}

function addFact(personId, form, reload) {
  form.onsubmit = guard(async () => {
    const input = form.querySelector("input");
    await api(`people/${personId()}/facts`, { method: "POST", body: { text: input.value } });
    input.value = "";
    await reload();
  });
}

function renderPerson(person) {
  const card = $("person-template").content.firstElementChild.cloneNode(true);
  const q = (selector) => card.querySelector(selector);
  const update = (changes) => api(`people/${person.id}`, { method: "PATCH", body: changes });

  if (person.has_photo) q(".avatar").src = `/api/people/${person.id}/photo?t=${Date.now()}`;
  q(".name").value = person.name;
  q(".name").onchange = guard(async (event) => {
    await update({ name: event.target.value });
    toast(`Renamed to ${event.target.value}.`);
    await loadPeople();
  });
  q(".tag").textContent = person.status === "pending" ? "Needs approval" : "Active";
  q(".tag").classList.add(person.status);
  q(".meta").textContent = `${person.samples} face samples · last seen ${when(person.last_seen)}`;
  q(".greeting").value = person.greeting ?? "";
  q(".greeting").onchange = guard(async (event) => {
    await update({ greeting: event.target.value });
    toast("Greeting saved.");
  });

  const list = q(".facts ul");
  const summary = q(".facts summary");
  const count = (n) => (summary.textContent = `Remembers ${things(n)}`);
  const reload = () => loadFacts(person.id, list, count);
  count(person.facts);
  q(".facts").ontoggle = guard(reload);
  addFact(() => person.id, q(".fact-form"), reload);

  q(".approve").hidden = person.status !== "pending";
  q(".approve").onclick = guard(async () => {
    await update({ status: "active" });
    toast(`${person.name} approved. She'll greet them by name.`);
    await loadPeople();
  });
  q(".delete").onclick = guard(async () => {
    if (!confirm(`Forget ${person.name}? Their face samples, facts, visits, and photo are deleted.`)) return;
    await api(`people/${person.id}`, { method: "DELETE" });
    toast(`Forgot ${person.name}.`);
    await loadPeople();
  });
  return card;
}

async function loadPeople() {
  const people = (await api("people")).filter((p) => !p.owner);
  const container = $("people");
  const pending = people.filter((p) => p.status === "pending").length;
  $("pending-count").hidden = !pending;
  $("pending-count").textContent = pending;
  if (!people.length) {
    container.innerHTML = '<p class="empty">Nobody yet. Add someone above.</p>';
    return;
  }
  const pendingFirst = [...people].sort((a, b) => (b.status === "pending") - (a.status === "pending"));
  container.replaceChildren(...pendingFirst.map(renderPerson));
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function capture(name, replace = false) {
  await api("enroll", { method: "POST", body: { name, replace } });
  const dialog = $("capture");
  $("capture-title").textContent = `Capturing ${name}`;
  $("capture-progress").value = 0;
  $("capture-message").textContent = "Starting the camera…";
  $("capture-preview").src = `/api/camera.mjpg?t=${Date.now()}`;
  dialog.showModal();
  try {
    for (;;) {
      await sleep(ENROLL_POLL_MS);
      const status = await api("enroll");
      $("capture-progress").max = status.target;
      $("capture-progress").value = status.captured;
      $("capture-message").textContent = status.message;
      if (status.running) continue;
      if (status.error) throw new Error(`Capture failed: ${status.error}`);
      return status;
    }
  } finally {
    $("capture-preview").removeAttribute("src");
    dialog.close();
  }
}

$("capture").oncancel = (event) => event.preventDefault();

$("enroll-form").onsubmit = guard(async () => {
  const status = await capture($("enroll-name").value.trim(), $("enroll-replace").checked);
  toast(`Added ${status.name} with ${status.saved} face samples.`);
  $("enroll-name").value = "";
  await loadPeople();
});

// Owner

let owner = null;

function showRestartNeeded(needed) {
  $("restart-banner").hidden = !needed;
}

function renderConnectors(connectors) {
  $("connectors").replaceChildren(
    ...connectors.map((connector) => {
      const item = document.createElement("li");
      item.className = "connector";
      const icon = connector.id === "calendar" ? "i-calendar" : "i-cloud";
      item.innerHTML = `
        <div class="connector-icon"><svg class="icon"><use href="#${icon}"/></svg></div>
        <div class="connector-body">
          <div class="connector-name"><span></span><span class="tag"></span></div>
          <div class="connector-detail"></div>
        </div>
        <span class="connector-state"></span>`;
      item.querySelector(".connector-icon").classList.toggle("on", connector.connected);
      item.querySelector(".connector-name span").textContent = connector.name;
      const tag = item.querySelector(".tag");
      tag.textContent = connector.private ? "Owner only" : "Everyone";
      tag.classList.add(connector.private ? "private" : "public");
      item.querySelector(".connector-detail").textContent = connector.detail;
      const state = item.querySelector(".connector-state");
      state.textContent = connector.connected ? "Connected" : "Off";
      state.classList.toggle("on", connector.connected);
      const action = CONNECTOR_ACTIONS[connector.setup];
      if (action) {
        const button = document.createElement("button");
        button.className = `btn small connector-action ${action.style}`;
        button.textContent = action.label;
        button.onclick = guard(action.run);
        item.append(button);
      }
      return item;
    }),
  );
}

const ADDRESS_FIELDS = ["street", "city", "state", "zip_code"];

const CONNECTOR_ACTIONS = {
  client: { label: "Set up", style: "primary", run: () => openGoogle("client") },
  connect: { label: "Connect", style: "primary", run: () => openGoogle("finish") },
  connected: { label: "Disconnect", style: "ghost", run: disconnectCalendar },
};

function applyOwner(data) {
  renderConnectors(data.connectors);
  showRestartNeeded(data.restart_needed);
}

async function openGoogle(step) {
  $("google-client").hidden = step !== "client";
  $("google-finish").hidden = step !== "finish";
  if (step === "finish") {
    $("google-open").removeAttribute("href");
    $("google-returned").value = "";
    const { url } = await api("calendar/connect", { method: "POST" });
    $("google-open").href = url;
  } else {
    $("google-client").reset();
  }
  if (!$("google").open) $("google").showModal();
}

$("google-client").onsubmit = guard(async () => {
  const form = $("google-client");
  const body = { client_id: form.elements.client_id.value.trim(), client_secret: form.elements.client_secret.value.trim() };
  applyOwner(await api("calendar/client", { method: "PUT", body }));
  await openGoogle("finish");
});

$("google-change-client").onclick = guard(() => openGoogle("client"));

$("google-finish").onsubmit = guard(async () => {
  const data = await api("calendar/finish", { method: "POST", body: { url: $("google-returned").value.trim() } });
  $("google").close();
  applyOwner(data);
  toast("Google Calendar connected. Restart to start using it.");
});

async function disconnectCalendar() {
  if (!confirm("Disconnect Google Calendar? She'll stop reading your schedule.")) return;
  applyOwner(await api("calendar", { method: "DELETE" }));
  toast("Google Calendar disconnected.");
}

function renderOffice(office) {
  const form = $("office-form");
  for (const field of ADDRESS_FIELDS) form.elements[field].value = office.address?.[field] ?? "";
  const status = $("office-status");
  status.classList.toggle("ok", Boolean(office.latitude != null));
  status.innerHTML = '<svg class="icon"><use href="#i-pin"/></svg><span></span>';
  const town = office.address ? `${office.address.city}, ${office.address.state}` : "";
  const found = {
    address: "Found your address on the map. Used for local weather.",
    street: "Your house isn't on the map yet, so she uses your street. Same weather.",
    area: `Your street isn't on the map yet, so she uses ${town}. Close enough for weather.`,
  };
  const zone = office.timezone ? ` Time zone: ${office.timezone.replaceAll("_", " ")}.` : "";
  status.querySelector("span").textContent =
    office.latitude != null
      ? (found[office.precision] ?? found.address) + zone
      : "Not set. Add it so she knows where the office is and can check the weather.";
}

async function showOwnerSetup() {
  const people = (await api("people")).filter((p) => p.status === "active");
  const select = $("owner-select");
  select.replaceChildren(
    ...people.map((p) => {
      const option = document.createElement("option");
      option.value = p.id;
      option.textContent = p.name;
      return option;
    }),
  );
  $("owner-pick").hidden = !people.length;
  $("owner-setup").hidden = false;
  $("owner-view").hidden = true;
}

async function loadOwner() {
  const data = await api("owner");
  owner = data.person;
  showRestartNeeded(data.restart_needed);
  if (!owner) {
    await showOwnerSetup();
    return;
  }
  $("owner-setup").hidden = true;
  $("owner-view").hidden = false;
  const photo = $("owner-photo");
  if (owner.has_photo) photo.src = `/api/people/${owner.id}/photo?t=${Date.now()}`;
  else photo.removeAttribute("src");
  $("owner-name").value = owner.name;
  $("owner-greeting").value = owner.greeting ?? "";
  $("owner-meta").textContent = `${owner.samples} face samples · last seen ${when(owner.last_seen)}`;
  $("private-note").textContent = `Private connectors only work while the camera recognizes ${owner.name}. Saying the name isn't enough.`;
  renderOffice(data.office);
  renderConnectors(data.connectors);
  await loadOwnerFacts();
}

function loadOwnerFacts() {
  return loadFacts(owner.id, $("owner-facts"), (n) => {
    $("owner-fact-count").textContent = `Remembers ${things(n)}`;
  });
}

async function makeOwner(personId) {
  await api("owner", { method: "PUT", body: { person_id: personId } });
  await loadOwner();
  toast(`${owner.name} is the owner.`);
}

$("owner-pick").onsubmit = guard(() => makeOwner(Number($("owner-select").value)));

$("owner-new").onsubmit = guard(async () => {
  const status = await capture($("owner-new-name").value.trim());
  const people = await api("people");
  const person = people.find((p) => p.name.toLowerCase() === status.name.toLowerCase());
  $("owner-new-name").value = "";
  await makeOwner(person.id);
});

$("owner-name").onchange = guard(async (event) => {
  await api(`people/${owner.id}`, { method: "PATCH", body: { name: event.target.value } });
  await loadOwner();
  toast("Name saved.");
});

$("owner-greeting").onchange = guard(async (event) => {
  await api(`people/${owner.id}`, { method: "PATCH", body: { greeting: event.target.value } });
  toast("Greeting saved.");
});

$("owner-recapture").onclick = guard(async () => {
  const status = await capture(owner.name, true);
  toast(`Saved ${status.saved} new face samples.`);
  await loadOwner();
});

$("owner-change").onclick = guard(async () => {
  if (!confirm(`Remove ${owner.name} as owner? Their private connectors lock until a new owner is set.`)) return;
  await api("owner", { method: "PUT", body: { person_id: null } });
  await loadOwner();
});

async function saveOffice(address) {
  const buttons = $("office-form").querySelectorAll("button");
  buttons.forEach((button) => (button.disabled = true));
  try {
    const data = await api("owner/office", { method: "PUT", body: { address } });
    renderOffice(data.office);
    applyOwner(data);
    toast(address ? "Office found on the map." : "Office address cleared.");
  } finally {
    buttons.forEach((button) => (button.disabled = false));
  }
}

$("office-form").onsubmit = guard(() => {
  const form = $("office-form");
  return saveOffice(Object.fromEntries(ADDRESS_FIELDS.map((f) => [f, form.elements[f].value.trim()])));
});

$("office-clear").onclick = guard(async () => {
  if (!confirm("Clear the office address? Weather turns off until you add it again.")) return;
  await saveOffice(null);
});

addFact(() => owner.id, $("owner-fact-form"), loadOwnerFacts);

// Visits

async function loadVisits() {
  const visits = await api("visits");
  $("visits-empty").hidden = visits.length > 0;
  $("visits").replaceChildren(
    ...visits.map((visit) => {
      const row = document.createElement("tr");
      for (const text of [visit.name, when(visit.seen_at), visit.greeted ? "Yes" : "Smiled"]) {
        const cell = document.createElement("td");
        cell.textContent = text;
        row.append(cell);
      }
      return row;
    }),
  );
}

// Logs

async function loadLogs() {
  const lines = await api("logs");
  const onlyProblems = $("errors-only").checked;
  const box = $("logs");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  const shown = lines.filter((line) => !onlyProblems || / (WARNING|ERROR|CRITICAL) |Traceback/.test(line));
  box.replaceChildren(
    ...shown.map((line) => {
      const span = document.createElement("span");
      if (/ (ERROR|CRITICAL) |Traceback/.test(line)) span.className = "error";
      else if (/ WARNING /.test(line)) span.className = "warning";
      span.textContent = `${line}\n`;
      return span;
    }),
  );
  if (!lines.length) box.textContent = "No logs here: the robot isn't running as a service.";
  else if (!shown.length) box.textContent = "No warnings or errors. All good.";
  if (atBottom) box.scrollTop = box.scrollHeight;
}

$("errors-only").onchange = guard(loadLogs);

// Setup checklist

async function loadSetup() {
  const items = await api("setup");
  const required = items.filter((item) => !item.optional);
  const done = items.filter((item) => item.done).length;
  $("setup-card").hidden = required.every((item) => item.done);
  $("setup-progress").textContent = `${done} of ${items.length} done`;
  $("setup-bar").style.width = `${(100 * done) / items.length}%`;
  $("checklist").replaceChildren(
    ...items.map((item) => {
      const row = document.createElement("li");
      row.classList.toggle("done", item.done);
      row.innerHTML = `
        <span class="check-mark"><svg class="icon"><use href="#i-check"/></svg></span>
        <div class="check-text"><div class="check-label"><span></span></div><div class="check-why"></div></div>`;
      row.querySelector(".check-label span").textContent = item.label;
      if (item.optional) {
        const tag = document.createElement("span");
        tag.className = "tag public";
        tag.textContent = "Optional";
        row.querySelector(".check-label").append(tag);
      }
      row.querySelector(".check-why").textContent = item.why;
      if (!item.done) {
        const link = document.createElement("a");
        link.className = "btn small";
        link.href = item.href;
        link.textContent = "Set up";
        row.append(link);
      }
      return row;
    }),
  );
}

// Keys and security

function toggleForm(form, open) {
  form.hidden = !open;
  form.reset();
  if (open) form.querySelector("input").focus();
}

function renderKeys(keys) {
  const claude = keys.claude;
  $("claude-key-status").textContent = claude.set
    ? `Saved, ending in …${claude.last_four}. She uses it to hold conversations.`
    : "Not set yet. She can't hold conversations without it.";
  $("claude-key-edit").textContent = claude.set ? "Replace" : "Add key";
  $("claude-key-remove").hidden = !claude.set;
  $("claude-keys-link").href = keys.claude_keys_url;
  $("pin-rule").textContent = `${keys.pin_lengths[0]} to ${keys.pin_lengths[1]} digits. Other devices are logged out.`;
  showRestartNeeded(keys.restart_needed);
}

async function loadKeys() {
  renderKeys(await api("keys"));
}

for (const form of [$("claude-key-form"), $("pin-form")]) {
  form.querySelector("[data-cancel]").onclick = () => toggleForm(form, false);
}

$("claude-key-edit").onclick = () => toggleForm($("claude-key-form"), true);
$("pin-edit").onclick = () => toggleForm($("pin-form"), true);

$("claude-key-form").onsubmit = guard(async () => {
  const form = $("claude-key-form");
  const button = form.querySelector(".btn.primary");
  button.disabled = true;
  button.textContent = "Checking…";
  try {
    renderKeys(await api("keys/claude", { method: "PUT", body: { key: form.elements.key.value } }));
    toggleForm(form, false);
    toast("The key works and is saved. Restart to start using it.");
  } finally {
    button.disabled = false;
    button.textContent = "Check and save";
  }
});

$("claude-key-remove").onclick = guard(async () => {
  if (!confirm("Remove the Claude API key? She won't be able to hold conversations after a restart.")) return;
  renderKeys(await api("keys/claude", { method: "DELETE" }));
  toast("Claude API key removed.");
});

$("pin-form").onsubmit = guard(async () => {
  const form = $("pin-form");
  if (form.elements.new.value !== form.elements.again.value) throw new Error("The new PINs don't match.");
  const body = { current: form.elements.current.value, new: form.elements.new.value };
  renderKeys(await api("keys/pin", { method: "PUT", body }));
  toggleForm(form, false);
  toast("PIN changed. Other devices were logged out.");
});

// Settings

async function loadVolume() {
  try {
    const { percent } = await api("volume");
    $("volume").value = percent;
    $("volume-value").textContent = `${percent}%`;
    $("volume-card").hidden = false;
  } catch {
    $("volume-card").hidden = true;
  }
}

$("volume").oninput = () => {
  $("volume-value").textContent = `${$("volume").value}%`;
};

$("volume").onchange = guard(async () => {
  await api("volume", { method: "PUT", body: { percent: Number($("volume").value) } });
  toast(`Volume set to ${$("volume").value}%.`);
});

function control(setting, value) {
  const id = `setting-${setting.key}`;
  if (setting.kind === "toggle") {
    const label = document.createElement("label");
    label.className = "switch";
    label.innerHTML = `<input type="checkbox" id="${id}"><span></span>`;
    const input = label.querySelector("input");
    input.checked = Boolean(value);
    input.onchange = () => edit(setting, input.checked);
    return label;
  }
  if (setting.kind === "choice") {
    const select = document.createElement("select");
    select.id = id;
    for (const option of settings.choices[setting.key]) {
      const item = document.createElement("option");
      item.value = option;
      item.textContent = option;
      select.append(item);
    }
    select.value = value;
    select.onchange = () => edit(setting, select.value);
    return select;
  }
  const input = document.createElement("input");
  input.id = id;
  if (setting.kind === "number") {
    input.type = "number";
    input.min = setting.minimum;
    input.max = setting.maximum;
    input.step = setting.step;
    input.value = value ?? "";
    input.placeholder = setting.optional ? "Not set" : "";
    input.oninput = () => edit(setting, input.value === "" ? null : Number(input.value));
    const wrap = document.createElement("div");
    wrap.className = "number";
    const unit = document.createElement("span");
    unit.className = "unit";
    unit.textContent = setting.unit;
    wrap.append(input, unit);
    return wrap;
  }
  input.value = value ?? "";
  input.placeholder = setting.optional ? "Not set" : "";
  input.oninput = () => edit(setting, input.value);
  return input;
}

function edit(setting, value) {
  const original = settings.values[setting.key] ?? null;
  if (value === original || (value === "" && original === null)) delete edits[setting.key];
  else edits[setting.key] = value;
  document.querySelector(`[data-key="${setting.key}"]`).classList.toggle("changed", setting.key in edits);
  const count = Object.keys(edits).length;
  $("savebar").hidden = !count;
  $("savebar-text").textContent = `${count} unsaved ${count === 1 ? "change" : "changes"}`;
}

function renderSettings() {
  for (const key of Object.keys(edits)) delete edits[key];
  $("savebar").hidden = true;
  const groups = new Map();
  for (const setting of settings.settings) {
    if (!groups.has(setting.group)) groups.set(setting.group, []);
    groups.get(setting.group).push(setting);
  }
  $("settings-form").replaceChildren(
    ...[...groups].map(([group, items]) => {
      const panel = document.createElement("article");
      panel.className = "panel settings-group";
      const heading = document.createElement("h2");
      heading.textContent = group;
      panel.append(heading);
      for (const setting of items) {
        const row = document.createElement("div");
        row.className = "setting";
        row.dataset.key = setting.key;
        const text = document.createElement("div");
        text.className = "setting-text";
        const label = document.createElement("label");
        label.className = "setting-label";
        label.htmlFor = `setting-${setting.key}`;
        label.textContent = setting.label;
        const help = document.createElement("div");
        help.className = "setting-help";
        help.textContent = setting.help;
        text.append(label, help);
        const holder = document.createElement("div");
        holder.className = "setting-control";
        holder.append(control(setting, settings.values[setting.key]));
        row.append(text, holder);
        panel.append(row);
      }
      return panel;
    }),
  );
}

async function loadSettings() {
  settings = await api("settings");
  showRestartNeeded(settings.restart_needed);
  if (currentPage() === "settings") renderSettings();
}

$("save").onclick = guard(async () => {
  settings = await api("settings", { method: "PUT", body: { changes: { ...edits } } });
  renderSettings();
  showRestartNeeded(settings.restart_needed);
  toast("Settings saved. Restart to apply them.");
});

$("discard").onclick = () => renderSettings();

async function restart() {
  if (!confirm("Restart the robot? She'll be back in about 30 seconds.")) return;
  await api("restart", { method: "POST" });
  toast("Restarting…");
  $("restart-banner").hidden = true;
  const back = async () => {
    try {
      await api("session");
      toast("She's back.");
      await loadSettings();
    } catch {
      setTimeout(back, RESTART_WAIT_MS);
    }
  };
  setTimeout(back, RESTART_WAIT_MS * 5);
}

$("restart").onclick = guard(restart);
$("restart-now").onclick = guard(restart);

// Session

$("login-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await api("login", { method: "POST", body: { pin: $("pin").value } });
    $("pin").value = "";
    await showApp();
  } catch (error) {
    showLogin(error.message);
  }
};

$("logout").onclick = guard(async () => {
  await api("logout", { method: "POST" });
  showLogin();
});

(async () => {
  const session = await api("session");
  if (!session.enabled) showLogin("No admin PIN yet. On the Pi, run pgf setup to create one.");
  else if (session.logged_in) await showApp();
  else showLogin();
})();
