"use strict";

const $ = (id) => document.getElementById(id);
const ENROLL_POLL_MS = 400;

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

function when(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never";
}

function showLogin(message = "") {
  $("login").hidden = false;
  $("admin").hidden = true;
  $("logout").hidden = true;
  $("login-error").textContent = message;
}

async function showAdmin() {
  $("login").hidden = true;
  $("admin").hidden = false;
  $("logout").hidden = false;
  await Promise.all([refresh(), loadVolume()]);
}

async function loadVolume() {
  try {
    const { percent } = await api("volume");
    $("volume").value = percent;
    $("volume-value").textContent = `${percent}%`;
    $("volume-section").hidden = false;
  } catch {
    $("volume-section").hidden = true;
  }
}

async function refresh() {
  const [people, visits] = await Promise.all([api("people"), api("visits")]);
  renderPeople(people);
  $("visits").replaceChildren(
    ...visits.slice(0, 20).map((visit) => {
      const item = document.createElement("li");
      item.textContent = `${when(visit.seen_at)} — ${visit.name}${visit.greeted ? " (greeted)" : ""}`;
      return item;
    }),
  );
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
    await refresh();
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
    await refresh();
  });
  q(".delete").onclick = guard(async () => {
    if (!confirm(`Forget ${person.name}? Face samples, facts, visits, and photo are deleted.`)) return;
    await api(`people/${person.id}`, { method: "DELETE" });
    await refresh();
  });
  return card;
}

function renderPeople(people) {
  const container = $("people");
  if (!people.length) {
    container.textContent = "Nobody enrolled yet.";
    return;
  }
  const pendingFirst = [...people].sort((a, b) => (a.status === "pending" ? -1 : 0) - (b.status === "pending" ? -1 : 0));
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
  await refresh();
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

$("volume").oninput = () => {
  $("volume-value").textContent = `${$("volume").value}%`;
};

$("volume").onchange = guard(async () => {
  await api("volume", { method: "PUT", body: { percent: Number($("volume").value) } });
});

$("login-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await api("login", { method: "POST", body: { pin: $("pin").value } });
    $("pin").value = "";
    await showAdmin();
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
  else if (session.logged_in) await showAdmin();
  else showLogin();
})();
