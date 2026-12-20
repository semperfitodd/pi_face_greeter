"use strict";

const $ = (id) => document.getElementById(id);
const ENROLL_POLL_MS = 400;
const STATUS_POLL_MS = 3000;
const LOGS_POLL_MS = 5000;
const PAGES = ["status", "live", "people", "visits", "logs", "settings"];

let polling = null;
let socket = null;
let faces = null;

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
    const detail = typeof problem.detail === "string" ? problem.detail : response.statusText;
    throw new Error(detail);
  }
  return response.status === 204 ? null : response.json();
}

function guard(action) {
  return async (event) => {
    event?.preventDefault?.();
    try {
      await action(event);
    } catch (error) {
      alert(error.message);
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
}

async function showApp() {
  $("login").hidden = true;
  $("app").hidden = false;
  connect();
  await openPage();
}

// Pages

function currentPage() {
  const name = location.hash.slice(1);
  return PAGES.includes(name) ? name : "status";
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
  for (const name of PAGES) {
    $(`page-${name}`).classList.toggle("active", name === page);
    document.querySelector(`.nav a[data-page="${name}"]`).classList.toggle("active", name === page);
  }
  switch (page) {
    case "status":
      await Promise.all([every(STATUS_POLL_MS, loadSystem), quietly(loadRobot)()]);
      break;
    case "live":
      $("camera").src = `/api/camera.mjpg?t=${Date.now()}`;
      drawFaces();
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
      await Promise.all([loadVolume(), loadRobot()]);
      break;
  }
}

window.addEventListener("hashchange", guard(openPage));

// Status

async function loadSystem() {
  const s = await api("system");

  $("temp").textContent = s.temperature_c == null ? "–" : `${s.temperature_c.toFixed(1)} °C`;
  level($("temp"), s.temperature_c, 70, 80);
  $("fan").textContent = s.fan_rpm == null ? "" : `Fan ${Math.round(s.fan_rpm).toLocaleString()} rpm`;

  $("cpu").textContent = s.cpu_percent == null ? "–" : `${Math.round(s.cpu_percent)}%`;
  level($("cpu"), s.cpu_percent, 70, 90);
  const load = s.load ? `Load ${s.load.join(" · ")}` : "";
  const mhz = s.cpu_mhz ? ` · ${Math.round(s.cpu_mhz).toLocaleString()} MHz` : "";
  $("load").textContent = `${load}${mhz} · ${s.cores} cores`;

  for (const [key, label] of [["memory", "memory"], ["disk", "disk"]]) {
    const part = s[key];
    if (!part) continue;
    const share = (100 * part.used) / part.total;
    $(label).textContent = `${Math.round(share)}%`;
    level($(label), share, 80, 92);
    $(`${label}-bar`).style.width = `${share}%`;
    $(`${label}-bar`).style.background = share >= 92 ? "var(--danger)" : share >= 80 ? "var(--warn)" : "";
    $(label).title = `${bytes(part.used)} of ${bytes(part.total)}`;
  }
  $("swap").textContent = s.memory ? `${bytes(s.memory.used)} of ${bytes(s.memory.total)}` : "";
  $("disk").nextElementSibling.title = s.disk ? `${bytes(s.disk.used)} of ${bytes(s.disk.total)}` : "";

  $("power").textContent = s.supply_volts == null ? "–" : `${s.supply_volts.toFixed(2)} V`;
  level($("power"), s.supply_volts == null ? null : 5.2 - s.supply_volts, 0.35, 0.45);
  const throttle = s.throttling;
  $("throttle").textContent = !throttle
    ? ""
    : throttle.now.length
      ? `Now: ${throttle.now.join(", ")}`
      : throttle.since_boot.length
        ? `OK now; since boot: ${throttle.since_boot.join(", ")}`
        : "No throttling since boot";

  $("wifi").textContent = s.wifi_dbm == null ? "–" : `${s.wifi_dbm} dBm`;
  level($("wifi"), s.wifi_dbm == null ? null : -s.wifi_dbm, 67, 75);
  $("ip").textContent = [s.ip, s.hostname].filter(Boolean).join(" · ");

  setList($("system-facts"), [
    ["Model", s.model],
    ["OS", s.os],
    ["Kernel", s.kernel],
    ["Up", duration(s.uptime_seconds)],
    ["Robot running", duration(s.app.uptime_seconds)],
    ["Robot memory", s.app.memory ? bytes(s.app.memory) : null],
  ]);

  const alerts = [];
  if (s.temperature_c >= 80) alerts.push(["bad", `Running hot at ${s.temperature_c.toFixed(0)} °C. Check the fan and airflow.`]);
  if (throttle?.now.includes("under-voltage")) alerts.push(["bad", "Under-voltage right now: the power supply isn't keeping up."]);
  else if (throttle?.since_boot.includes("under-voltage")) alerts.push(["warn", "The power supply dipped too low since boot. A 27 W Pi 5 supply avoids this."]);
  if (s.disk && s.disk.used / s.disk.total > 0.9) alerts.push(["bad", "Storage is over 90% full."]);
  $("alerts").replaceChildren(
    ...alerts.map(([kind, text]) => {
      const card = document.createElement("div");
      card.className = `card alert ${kind}`;
      card.textContent = text;
      return card;
    }),
  );
}

async function loadRobot() {
  const r = await api("robot");
  $("brand-name").textContent = r.assistant;
  const yes = (value, text = "On") => (value ? text : "Off");
  setList($("robot-facts"), [
    ["Claude", r.claude_key ? r.claude_model : "No API key"],
    ["Voice", r.voice],
    ["Wake word", r.wake_word ? `${r.wake_word} (≥ ${r.wake_threshold})` : "Off"],
    ["Camera", yes(r.camera)],
    ["Weather", yes(r.weather)],
    ["Calendar", yes(r.calendar)],
  ]);
  setList($("config-facts"), [
    ["Name", r.assistant],
    ["Owner", r.owner ?? "Not set"],
    ["Claude model", r.claude_model],
    ["Claude API key", r.claude_key ? "Set" : "Missing"],
    ["Voice", r.voice],
    ["Speech model", r.speech_model],
    ["Wake word", r.wake_word ?? "Off"],
    ["Wake threshold", r.wake_threshold],
    ["Weather", r.weather ? "Location set" : "No location"],
    ["Calendar", r.calendar ? "Signed in" : "Not signed in"],
  ]);
}

// Live

function connect() {
  if (socket && socket.readyState <= WebSocket.OPEN) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/ws`);
  socket.onmessage = (message) => onEvent(JSON.parse(message.data));
  socket.onclose = () => {
    $("robot-state").textContent = "offline";
    $("robot-state").className = "pill offline";
    if (!$("app").hidden) setTimeout(connect, 2000);
  };
}

function onEvent(event) {
  switch (event.type) {
    case "state":
      $("robot-state").textContent = event.state;
      $("robot-state").className = `pill ${event.state}`;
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
      $("partial").textContent = event.text ? `Hearing: ${event.text}` : "";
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
  ctx.lineWidth = 2 * devicePixelRatio;
  ctx.font = `${13 * devicePixelRatio}px system-ui, sans-serif`;
  for (const face of faces.faces) {
    const color = face.name ? "#3ddc97" : "#ffb84d";
    const [x, y, w, h] = [face.x * sx, face.y * sy, face.w * sx, face.h * sy];
    ctx.strokeStyle = color;
    ctx.strokeRect(x, y, w, h);
    const label = face.name ?? "Unknown";
    const pad = 4 * devicePixelRatio;
    const height = 18 * devicePixelRatio;
    ctx.fillStyle = color;
    ctx.fillRect(x - ctx.lineWidth / 2, y - height, ctx.measureText(label).width + pad * 2, height);
    ctx.fillStyle = "#06122b";
    ctx.fillText(label, x + pad, y - pad * 1.3);
  }
}

window.addEventListener("resize", drawFaces);

function renderTranscript(lines) {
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
$("camera").onload = () => {
  $("camera-note").textContent = "Faces she recognizes are labeled by name.";
};

$("talk").onclick = guard(() => api("talk", { method: "POST" }));

// People

async function loadFacts(person, list, summary) {
  const facts = await api(`people/${person.id}/facts`);
  summary.textContent = `Remembered facts (${facts.length})`;
  list.replaceChildren(
    ...facts.map((fact) => {
      const item = document.createElement("li");
      item.textContent = fact.text;
      const remove = document.createElement("button");
      remove.textContent = "✕";
      remove.title = "Forget this fact";
      remove.onclick = guard(async () => {
        await api(`facts/${fact.id}`, { method: "DELETE" });
        await loadFacts(person, list, summary);
      });
      item.append(remove);
      return item;
    }),
  );
}

function renderPerson(person) {
  const card = $("person-template").content.firstElementChild.cloneNode(true);
  const q = (selector) => card.querySelector(selector);
  const update = (changes) => api(`people/${person.id}`, { method: "PATCH", body: changes });

  if (person.has_photo) q(".photo").src = `/api/people/${person.id}/photo?t=${Date.now()}`;
  q(".name").value = person.name;
  q(".name").onchange = guard(async (event) => {
    await update({ name: event.target.value });
    await loadPeople();
  });
  q(".badge").textContent = person.status;
  q(".badge").classList.add(person.status);
  q(".meta").textContent = `${person.samples} face samples · last seen ${when(person.last_seen)}`;
  q(".greeting").value = person.greeting ?? "";
  q(".greeting").onchange = guard((event) => update({ greeting: event.target.value }));

  const list = q(".facts ul");
  const summary = q(".facts summary");
  summary.textContent = `Remembered facts (${person.facts})`;
  q(".facts").ontoggle = guard(() => loadFacts(person, list, summary));
  q(".fact-form").onsubmit = guard(async (event) => {
    const input = event.target.querySelector("input");
    await api(`people/${person.id}/facts`, { method: "POST", body: { text: input.value } });
    input.value = "";
    await loadFacts(person, list, summary);
  });

  q(".approve").hidden = person.status !== "pending";
  q(".approve").onclick = guard(async () => {
    await update({ status: "active" });
    await loadPeople();
  });
  q(".delete").onclick = guard(async () => {
    if (!confirm(`Forget ${person.name}? Face samples, facts, visits, and photo are deleted.`)) return;
    await api(`people/${person.id}`, { method: "DELETE" });
    await loadPeople();
  });
  return card;
}

async function loadPeople() {
  const people = await api("people");
  const container = $("people");
  if (!people.length) {
    container.textContent = "Nobody enrolled yet.";
    return;
  }
  const pendingFirst = [...people].sort((a, b) => (b.status === "pending") - (a.status === "pending"));
  container.replaceChildren(...pendingFirst.map(renderPerson));
}

async function pollEnrollment() {
  const status = await api("enroll");
  if (!status) return;
  $("enroll-progress").max = status.target;
  $("enroll-progress").value = status.captured;
  if (status.running) {
    $("enroll-message").textContent = `${status.name}: ${status.message}`;
    setTimeout(guard(pollEnrollment), ENROLL_POLL_MS);
    return;
  }
  $("preview").removeAttribute("src");
  $("enroll-panel").hidden = true;
  $("enroll-start").disabled = false;
  $("enroll-message").textContent = "";
  alert(status.error ? `Enrollment failed: ${status.error}` : `Enrolled ${status.name} (${status.saved} samples).`);
  await loadPeople();
}

$("enroll-form").onsubmit = guard(async () => {
  const name = $("enroll-name").value.trim();
  await api("enroll", { method: "POST", body: { name, replace: $("enroll-replace").checked } });
  $("enroll-start").disabled = true;
  $("enroll-panel").hidden = false;
  $("preview").src = `/api/camera.mjpg?t=${Date.now()}`;
  $("enroll-message").textContent = "Look at the camera and slowly turn your head.";
  setTimeout(guard(pollEnrollment), ENROLL_POLL_MS);
});

// Visits

async function loadVisits() {
  const visits = await api("visits");
  $("visits").replaceChildren(
    ...visits.map((visit) => {
      const item = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = `${visit.name}${visit.greeted ? " · greeted" : ""}`;
      const time = document.createElement("time");
      time.textContent = when(visit.seen_at);
      item.append(name, time);
      return item;
    }),
  );
  if (!visits.length) $("visits").textContent = "No visits yet.";
}

// Logs

async function loadLogs() {
  const lines = await api("logs");
  const onlyProblems = $("errors-only").checked;
  const box = $("logs");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.replaceChildren(
    ...lines
      .filter((line) => !onlyProblems || / (WARNING|ERROR|CRITICAL) |Traceback/.test(line))
      .map((line) => {
        const span = document.createElement("span");
        if (/ (ERROR|CRITICAL) |Traceback/.test(line)) span.className = "error";
        else if (/ WARNING /.test(line)) span.className = "warning";
        span.textContent = `${line}\n`;
        return span;
      }),
  );
  if (!lines.length) box.textContent = "No logs (the robot isn't running as a service here).";
  if (atBottom) box.scrollTop = box.scrollHeight;
}

$("errors-only").onchange = guard(loadLogs);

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
});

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
  if (!session.enabled) showLogin("Set ADMIN_PIN in .env and restart to enable admin.");
  else if (session.logged_in) await showApp();
  else showLogin();
})();
