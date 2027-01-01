"use strict";
const $ = (s) => document.querySelector(s),
  el = (id) => document.getElementById(id),
  dlg = $("dialog"),
  form = el("credentials"),
  store = storage("sessionStorage"),
  devicePrefs = storage("localStorage") || store || {};
function storage(key) {
  try {
    const value = window[key];
    value.setItem("ride-storage-test", "1");
    value.removeItem("ride-storage-test");
    return value;
  } catch { return null; }
}
const esc = (x) =>
  String(x ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
const icon = (x) => `<i aria-hidden="true">${x}</i>`,
  tag = (x, color = "gray") => `<span class="tag ${color}">${esc(x)}</span>`;
const btn = (op, label, cls = "", key = "") =>
  `<button type="button" data-act="${op}" data-key="${esc(key)}" class="${cls}">${esc(label)}</button>`;
const empty = (label, i = "inbox") =>
  `<div class="empty">${icon(i)}${esc(label)}</div>`;
const option = (value, label, selected) =>
  `<option value="${esc(value)}" ${value === selected ? "selected" : ""}>${esc(label)}</option>`;
const clock = (t) =>
  new Date(t * 1000).toLocaleTimeString("en-IN", {
    timeZone: "Asia/Kolkata",
    hour: "numeric",
    minute: "2-digit",
  });
const date = (t) =>
  new Date(t * 1000).toLocaleDateString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
const at = (t) => date(t) + " · " + clock(t);
const pages = {
  dashboard: ["dashboard", "Dashboard", "Transport Overview"],
  fleet: ["map", "Live Fleet Tracking", "Live Fleet Tracking"],
  queries: ["support_agent", "Queries & Complaints", "Queries & Complaints"],
  emergency: ["emergency", "Emergency Center", "Emergency Command Center"],
  delays: ["schedule", "Delayed Buses", "Delay Monitoring"],
  security: ["shield", "Security", "Security Center"],
};
let data,
  area,
  selected,
  filters = {},
  map,
  mapKey,
  focusBus,
  polling = false,
  writing = false,
  serial = 0,
  notice;
function toast(text) {
  el("toast").textContent = text;
  el("toast").hidden = false;
  clearTimeout(notice);
  notice = setTimeout(() => (el("toast").hidden = true), 4200);
}
function reset() {
  store.removeItem("adminToken");
  serial++;
  data = null;
  filters = {};
  selected = null;
  focusBus = null;
  if (dlg.open) dlg.close();
  if (map) map.remove();
  map = null;
  mapKey = null;
  el("view").replaceChildren();
  el("workspace").hidden = true;
  el("login").hidden = false;
  form.reset();
}
async function api(action, body = {}) {
  const controller = window.AbortController && new AbortController();
  let res, result, timer;
  try {
    if (controller) timer = setTimeout(() => controller.abort(), 15000);
    res = await fetch("/api/" + action, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + (store.adminToken || ""),
      },
      body: JSON.stringify(body),
      signal: controller ? controller.signal : undefined,
    });
    if (res.headers.get("Content-Type")?.includes("application/json"))
      result = await res.json().catch(() => null);
  } catch {
    throw Error("Server unavailable. Check the connection and try again.");
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) {
    if (res.status === 401 && action !== "login") reset();
    throw Error(
      typeof result?.error === "string" ? result.error : "Request failed.",
    );
  }
  if (!result || typeof result !== "object" || Array.isArray(result) ||
      (action === "login" && (typeof result.token !== "string" || !result.token)))
    throw Error("Invalid server response. Please try again.");
  return result;
}
el("eye").onclick = () => {
  const field = form.elements.password;
  const show = field.type === "password";
  field.type = show ? "text" : "password";
  el("eye").innerHTML = icon(show ? "visibility_off" : "visibility");
  el("eye").ariaLabel = show ? "Hide password" : "Show password";
};
form.elements.id.addEventListener("input", () => { el("login-error").textContent = ""; });
form.onsubmit = async (e) => {
  e.preventDefault();
  if (writing) return;
  writing = true;
  el("login-error").textContent = "";
  const submit = $('#credentials [type="submit"]');
  submit.disabled = true;
  submit.textContent = "Signing in…";
  const submittedId = form.elements.id.value;
  try {
    if (!store) throw Error("Allow site storage or open this link in your browser to sign in.");
    const params = Object.fromEntries(new FormData(form));
    const session = await api("login", { role: "admin", ...params });
    store.adminToken = session.token;
    form.reset();
    await refresh(true);
  } catch (e) {
    if (form.elements.id.value === submittedId || store?.adminToken)
      el("login-error").textContent = e.message;
  } finally {
    writing = false;
    submit.disabled = false;
    submit.innerHTML = "Sign in to Transport Overview " + icon("arrow_forward");
  }
};
function online(ok) {
  el("sync").className = ok ? "tag green" : "tag red error";
  el("sync").textContent = ok
    ? "Updated " + clock(data.now)
    : "Offline · Last update only";
}
async function refresh(force = false) {
  if (
    !store.adminToken ||
    (!force && (document.hidden || writing || polling || dlg.open))
  )
    return;
  const n = ++serial;
  polling = true;
  try {
    const result = await api("admin-state");
    if (n !== serial) return;
    const old = data;
    data = result;
    online(true);
    if (!old) {
      el("login").hidden = true;
      el("workspace").hidden = false;
      navigate();
    } else {
      if (
        data.cases.some(
          (r) =>
            r.area === "emergency" && !old.cases.some((x) => x.id === r.id),
        )
      )
        toast("New emergency report received");
      else if (data.cases.some((r) => isTeacherUpdate(r) &&
        !old.cases.some((x) => x.id === r.id)))
        toast("Teacher stop updated. Open notifications for details.");
      if (
        force ||
        JSON.stringify({ ...data, now: 0 }) !==
          JSON.stringify({ ...old, now: 0 })
      )
        render();
    }
  } catch (e) {
    if (data) online(false);
    if (force) throw e;
  } finally {
    polling = false;
  }
}
async function save(endpoint, body) {
  if (writing) return;
  writing = true;
  serial++;
  const submit = $('dialog [type="submit"]');
  if (submit) submit.disabled = true;
  try {
    data = await api(endpoint, body);
    online(true);
    if (dlg.open) dlg.close();
    render();
    if (data.activation) {
      const link = location.origin + "/#activate=" + data.activation;
      delete data.activation;
      modal(
        "Activate account",
        `<p>Give this private link only to the account holder. It works once and expires in 24 hours.</p>
      <label>Activation link<textarea readonly rows="3" id="activation"></textarea></label>
      <button type="button" class="dark" id="copy-link">Copy link</button>`,
      );
      el("activation").value = link;
      el("copy-link").onclick = async () => {
        try {
          await navigator.clipboard.writeText(link);
          el("copy-link").textContent = "Copied";
        } catch {
          el("activation").select();
        }
      };
    } else toast("Update saved");
  } catch (e) {
    if (dlg.open) el("error").textContent = e.message;
    else toast(e.message);
  } finally {
    writing = false;
    if (submit) submit.disabled = false;
  }
}
const isTeacherUpdate = (r) => r.kind === "Teacher stop update";
const all = (a) => data.cases.filter((x) => x.area === a);
const openCases = (a) => all(a).filter((x) => x.status !== "Resolved");
const tripOf = (r) => data.trips?.find((t) => t.id === r.trip);
const caseOf = (id) => data.cases.find((r) => r.id === Number(id));
const busOf = (r) =>
  r.bus ? "Bus " + r.bus : r.route ? "Route " + r.route : "Off trip";
const delayOf = (t) => openCases("delays").find((r) => r.trip === t.id);
const urgentOf = (t) =>
  openCases("emergency").find(
    (r) => r.trip === t.id && r.status !== "Transferred",
  );
const status = (t) =>
  urgentOf(t)
    ? "Emergency"
    : delayOf(t)
      ? "Delayed"
      : t.phase === "waiting"
        ? "Waiting"
        : t.phase === "complete"
          ? "Complete"
          : "In service";
const colors = {
  Emergency: "coral",
  Delayed: "yellow",
  Waiting: "blue",
  "In service": "green",
  Complete: "gray",
};
const metric = (label, value, color, i) =>
  `<div class="card metric">${i ? `<i class="square ${color}">${i}</i>` : ""}<div><small>${label}</small><div class="num">${esc(value)}</div></div></div>`;
const links = (a, id = "") => "#" + a + (id ? "/" + id : "");
function timetableLink(label, style = "", route = "") {
  const from = area === "fleet" ? "fleet" : "admin";
  const query = route ? "&amp;route=" + encodeURIComponent(route) : "";
  return `<a class="${style}" href="/views/timetable.html?from=${from}${query}">${icon("route")}${esc(label)}</a>`;
}
function navigate() {
  if (!data) return;
  const [page, key] = location.hash.slice(1).split("/");
  const allowedPage = (p) =>
    p === "security"
      ? data.access.includes("accounts")
      : data.access.includes(p);
  area = allowedPage(page) && Object.prototype.hasOwnProperty.call(pages, page) ? page : "dashboard";
  selected = Number(key);
  filters = {};
  focusBus = null;
  mapKey = null;
  document.body.classList.remove("open");
  if (dlg.open) dlg.close();
  render();
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", navigate);
function render() {
  if (!data) return;
  const { user, access } = data;
  $("nav").innerHTML = Object.entries(pages)
    .filter(
      ([a]) =>
        a === "dashboard" ||
        (a === "security" ? access.includes("accounts") : access.includes(a)),
    )
    .map(([a, [ic, label]]) => {
      const n =
        a === "security"
          ? (data.security || []).filter(
              (x) => x.severity === "high" || x.severity === "critical",
            ).length
          : openCases(a).length;
      return `<a href="#${a}" data-page="${a}" class="${area === a ? "on" : ""}">${icon(ic)}${label}${n ? tag(n, a === "emergency" || a === "security" ? "coral" : "yellow") : ""}</a>`;
    })
    .join("") + timetableLink("Bus routes & timings");
  el("identity").innerHTML =
    `<span class="avatar lavender">${esc(user.name.slice(0, 1))}</span><div>${esc(user.name)}<small>${esc(user.scope)}</small></div>`;
  el("dot").hidden =
    !data.cases.some((r) => r.status === "New" ||
      (isTeacherUpdate(r) && r.id > Number(store.lastTeacherUpdate || 0))) && !data.pending?.length;
  el("heading").innerHTML =
    `<h2>${area === "dashboard" ? "Welcome, " + esc(user.name) : pages[area][2]}</h2><p>${date(data.now)} · SJCE Ride · IST</p>`;
  document.title = pages[area][2] + " · SJCE Ride";
  const current = document.activeElement,
    filter = current.dataset.filter,
    position = current.selectionStart;
  const oldMap = el("map");
  const scroll = [...document.querySelectorAll(".scroll")].map((n) => [
    n.scrollLeft,
    n.scrollTop,
  ]);
  el("view").innerHTML = {
    dashboard,
    fleet,
    queries,
    delays,
    emergency,
    security,
  }[area]();
  document.querySelectorAll(".scroll").forEach((n, i) => {
    if (scroll[i]) n.scrollTo(...scroll[i]);
  });
  if (filter) {
    const f = $(`[data-filter="${filter}"]`);
    f?.focus({ preventScroll: true });
    if (position != null) f?.setSelectionRange(position, position);
  }
  if (el("map")) draw(oldMap);
  else if (map) {
    map.remove();
    map = null;
  }
}
const holds = (set, status) =>
  set
    .filter((r) => !status || r.status === status)
    .reduce((s, r) => s + r.total, 0);
const chart = (items, suffix = "") => {
  const max = Math.max(...items.map((i) => i[1]), 1);
  return items.length
    ? `<div class="chart">${items.map(([name, n], i) => `<div>${n}${suffix}<b class="${["green", "blue", "coral", "lavender", "yellow"][i % 5]}" style="height:${(100 * n) / max + 3}px"></b><small>${esc(name)}</small></div>`).join("")}</div>`
    : empty("No records for this period", "bar_chart");
};
const card = (title, html, other = "") =>
  `<section class="card"><div class="row"><h2>${title}</h2>${other}</div>${html}</section>`;
const table = (labels, rows) =>
  rows.length
    ? `<div class="scroll"><table><thead><tr>${labels.map((x) => `<th>${x}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`
    : empty("No matching records");
const facts = (items) =>
  `<dl>${items.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`;
function dashboard() {
  if (!data.access.includes("fleet")) return queries();
  const emergencies = openCases("emergency"),
    delayed = openCases("delays"),
    queriesOpen = openCases("queries"),
    first = emergencies[0],
    t = data.trips;
  const { pending, activity } = data;
  const banner = first
    ? `<div class="row banner red"><div class="line grow"><i class="square coral">emergency</i><div class="grow">${tag("Emergency · " + busOf(first), "coral")} ${clock(first.created)}<h3>${esc(first.kind)} · ${esc(first.details.slice(0, 105))}</h3></div></div>${first.status === "New" ? btn("Acknowledge", "Acknowledge", "white", first.id) : ""}${btn("case", "Open incident", "dark", first.id)}</div>`
    : "";
  const incidents = `<div class="stack tight">${emergencies.slice(0, 3).map(caseLink).join("") || empty("No active emergencies", "health_and_safety")}<div class="row"><h3>Delay monitoring</h3>${tag(delayed.length + " open", "yellow")}</div>${delayed.slice(0, 3).map(caseLink).join("") || empty("No delays reported", "schedule")}</div>`;
  const h = data.holds;
  const stopRows = [...new Set(h.map((x) => x.stop))].map((s) => {
    const a = h.filter((x) => x.stop === s);
    return `<tr><td>${esc(s)}</td>${["waiting", "boarded", "expired"].map((status) => `<td>${holds(a, status)}</td>`).join("")}</tr>`;
  });
  const pickups =
    table(["Stop", "Waiting", "Boarded", "Expired"], stopRows) +
    `<p>Students · ${holds(h.filter((x) => x.role === "student"))} &nbsp; Teachers · ${holds(h.filter((x) => x.role === "teacher"))}</p>`;
  const accounts = pending
    ? card(
        "Pending Approvals & Activity",
        `<div class="stack tight">${pending.map((x) => `<div class="item"><div class="row">${esc(x.name)} · ${x.role} · ${esc(x.id)}${btn("account", "Review", "green", x.id)}</div></div>`).join("") || "<p>No applications awaiting review.</p>"}${activity.map((x) => `<p>${at(x.created)} · ${esc(x.name)} · ${esc(x.action)} · ${esc(x.details)}</p>`).join("")}</div>`,
        tag(pending.length + " pending", "lavender"),
      )
    : "";
  return `<div class="stack">${banner}
 <div class="row"><div><h1>Transport Overview</h1><p>Fleet activity and pickup requests across both trips today.</p></div><div class="line">${pending ? btn("manage", "Manage transport", "lavender") : ""}${timetableLink("Bus routes", "btn green")}${btn("fleet", "View fleet", "blue")}</div></div>
 <div class="metrics">${metric("Total buses", Object.keys(data.buses).length, "blue", "directions_bus") + metric("Active buses", t.length, "green", "my_location") + metric("Live GPS", t.filter((t) => t.fresh).length, "green", "satellite_alt") + metric("Delayed buses", t.filter(delayOf).length, "yellow", "schedule") + metric("Emergencies", emergencies.length, "coral", "emergency")}</div>
 <div class="ministats">${btn("pickups", "Today's pickups · " + holds(h), "white")}${data.access.includes("queries") ? btn("queries", "Open queries · " + queriesOpen.length, "white") : ""}${pending ? btn("pending", "Approvals · " + pending.length, "white") : ""}${btn("emergency", "Replacements · " + emergencies.filter((r) => r.status === "Dispatched").length, "white")}</div>
 ${officeActions()}
 <div class="split">${mapCard(false)}${card("Incidents & Delays", incidents, tag(emergencies.length + " active", emergencies.length ? "coral" : "green"))}</div>
 ${data.access.includes("queries") ? card("Recent Queries & Complaints", ticketTable(all("queries").slice(0, 4)), btn("queries", "View all", "yellow")) : ""}
 <div class="pair" id="pickups">${card("Pickup requests by route", chart(Object.keys(data.routes).map((k) => ["Route " + k, holds(h.filter((r) => r.route === k))])), tag("Today", "green"))}${card("Pickup & Hold Requests", pickups)}</div><div id="pending">${accounts}</div></div>`;
}
const input = (name, placeholder) =>
  `<input type="search" data-filter="${name}" aria-label="${placeholder}" placeholder="${placeholder}" value="${esc(filters[name])}">`;
const select = (name, label, choices) =>
  `<select data-filter="${name}" aria-label="${label}">${option("", label)}${choices.map((x) => option(x, x, filters[name])).join("")}</select>`;
const matches = (...fields) =>
  fields
    .join(" ")
    .toLowerCase()
    .includes((filters.q || "").trim().toLowerCase());
function buses() {
  return data.trips.filter(
    (t) =>
      matches(t.bus, data.buses[t.bus], t.driver, t.name, ...t.path) &&
      (!filters.route || t.routes.includes(filters.route)) &&
      (!filters.status || status(t) === filters.status) &&
      (!filters.shift || t.direction === filters.shift),
  );
}
function mapCard(tall) {
  if (!Object.keys(data.routes).length)
    return card(
      "Live Fleet Tracking",
      empty("No routes have been added yet.", "directions_bus"),
    );

  const list = buses(),
    t = list.find((t) => t.id === (focusBus || selected)) || list[0];
  const controls = `<div id="map" class="${tall ? "tall" : ""}"></div><div class="legend line muted">${Object.entries(
    colors,
  )
    .slice(0, 4)
    .map(([key, value]) => `<span><b class="${value}"></b>${key}</span>`)
    .join("")}</div>
 <p>${list.length ? "Lines are estimates. Dashed lines show stop order only. Bus pins require current GPS." : "Schedule only · approximate paths. Filter by route to view one service."}</p>`;
  const summary =
    !tall && t
      ? `<div class="item"><div class="row"><h3>Bus ${t.bus} · ${esc(t.name)}</h3>${tag(status(t), colors[status(t)])}</div><div class="row"><p>${esc(t.path[t.idx])} · ${t.fresh ? "Live GPS" : "GPS unavailable"}</p>${btn("fleet", "View details", "dark", t.id)}</div></div>`
      : "";
  return card(
    tall ? "Fleet map" : "Live Fleet Tracking",
    `<div class="stack tight">${controls}${summary}</div>`,
    `<div class="line">${btn("center", "Fit routes")}${btn("tiles", RideMap.streetsEnabled(data.tiles) ? "Local map" : "Online map")}</div>`,
  );
}
function draw(old) {
  const list = buses();
  const key = JSON.stringify([
    area,
    devicePrefs.mapTiles,
    data.routes, filters.route,
    list.map((t) => [t.id, t.bus, t.gps, t.fresh, status(t)]),
  ]);
  if (map && old && mapKey === key) {
    el("map").replaceWith(old);
    map.invalidateSize();
    return;
  }
  if (map) map.remove();
  mapKey = key;
  map = L.map("map", { scrollWheelZoom: false });
  RideMap.addBasemap(map, RideMap.streetsEnabled(data.tiles));
  const paths = list.length
    ? list.map((t) => t.path)
    : filters.route && data.routes[filters.route] ? [data.routes[filters.route]] : Object.values(data.routes);
  const coords = [];
  const stops = new Map();
  const routePalette = [
    ["#1a73e8", "#174ea6"],
    ["#188038", "#0d652d"],
    ["#e37400", "#b06000"],
  ];
  paths.forEach((path, j) => {
    const [color, borderColor] = routePalette[j % routePalette.length];
    const road = RideMap.drawRoad(
      map,
      path.map((s) => data.points[s]),
      color,
      4.5,
      { borderColor, arrowSpacing: 2600, arrows: paths.length <= 3 },
    );
    coords.push(...road.line);
    path.forEach((name, i) => stops.set(name, road.stops[i]));
  });
  for (const [s, pos] of stops) {
    coords.push(pos);
    const campus = s === "SJCE Campus";
    L.circleMarker(pos, {
      radius: campus ? 7 : 5,
      color: campus ? "#ffffff" : "#174ea6",
      weight: 2.5,
      fillOpacity: 1,
      fillColor: campus ? "#ea4335" : "#ffffff",
    })
      .addTo(map)
      .bindTooltip(esc(s), {
        permanent: campus || stops.size <= 8,
        direction: "top",
        offset: [0, -5],
        className: "stop",
      });
  }
  for (const t of list.filter((t) => t.fresh)) {
    const pos = [t.lat, t.lon];
    coords.push(pos);
    const pin = L.marker(pos, {
      pane: "vehicles",
      title: "Bus " + t.bus,
      icon: L.divIcon({
        className: "pin " + colors[status(t)],
        html: esc(t.bus),
        iconSize: [37, 37],
      }),
    })
      .addTo(map)
      .on("click", () => {
        focusBus = t.id;
        render();
      });
    const stale = setTimeout(() => pin.remove(), Math.max(0, 45 - data.now + t.fixAt) * 1000);
    pin.once("remove", () => clearTimeout(stale));
  }
  map.routes = coords;
  if (coords.length) {
    map.fitBounds(coords, { padding: [55, 45], maxZoom: 15 });
    map.on("resize", () =>
      map?.fitBounds(coords, { padding: [55, 45], maxZoom: 15 }),
    );
  }
}
function fleet() {
  const list = buses(),
    t = list.find((t) => t.id === (focusBus || selected)) || list[0];
  const filter = `<div class="filter">${input("q", "Search bus, driver or stop") + select("route", "All routes", Object.keys(data.routes)) + select("status", "All statuses", Object.keys(colors)) + select("shift", "Towards…", ["college", "home"])}</div>`;
  const info = t
    ? card(
        "Bus " + t.bus,
        `<div class="stack tight">${facts([
          ["Registration", data.buses[t.bus]],
          ["Driver", t.name],
          ["Contact", t.driver],
          ["Route", t.routes.join(" + ") + " · " + t.direction],
          [
            "Next stop",
            t.phase === "complete" ? "At destination" : t.path[t.idx],
          ],
          [
            "GPS",
            t.fresh
              ? "Live · " + clock(t.gps)
              : t.gps
                ? "Last seen " + at(t.gps)
                : "Not shared",
          ],
          [
            "Final stop ETA",
            t.phase === "complete"
              ? "Arrived"
              : "~" + clock(data.now + t.eta.slice(-1)[0] * 60),
          ],
          ["Capacity", t.capacity],
          [
            "Waiting / Boarded",
            ["waiting", "boarded"]
              .map((s) =>
                holds(
                  data.holds.filter((h) => h.trip === t.id),
                  s,
                ),
              )
              .join(" / "),
          ],
        ])}
 <div class="line">${t.routes.map(route => timetableLink(route + " timetable", "btn white", route)).join("")}</div>
 <div class="line">${contact(t.driver)}${btn("route", "View route", "green", t.id)}${btn("announce", "Send announcement", "blue", t.id)}${urgentOf(t) ? btn("case", "Manage incident", "coral", urgentOf(t).id) : ""}</div></div>`,
        tag(status(t), colors[status(t)]),
      )
    : card(
        "Bus details",
        empty(
          "Start a trip from the driver portal to see live information.",
          "directions_bus",
        ),
      );
  return `<div class="stack">${filter}<div class="split">${mapCard(true)}${info}</div>${card(
    "Active trips",
    table(
      ["Bus", "Driver", "Routes", "Status", "GPS", ""],
      list.map(
        (x) =>
          `<tr class="${x === t ? "selected" : ""}"><td>Bus ${x.bus}</td><td>${esc(x.name)}</td><td>${x.routes.join(" + ")}</td><td>${tag(status(x), colors[status(x)])}</td><td>${x.fresh ? "Live" : "Unavailable"}</td><td>${btn("focus", "Inspect", "dark", x.id)}</td></tr>`,
      ),
    ),
    tag(list.length + " shown", "green"),
  )}</div>`;
}
function contact(phone) {
  return /^\d{10}$/.test(phone)
    ? `<a class="btn dark" href="tel:${phone}">Call driver</a>`
    : "";
}
function caseLink(r) {
  return `<button class="item ${r.area === "emergency" ? "red" : ""} ${selected === r.id ? "chosen" : ""}" data-act="case" data-key="${r.id}"><div class="row"><b>#${r.id} · ${esc(busOf(r))}</b>${tag(r.minutes ? r.minutes + " min" : r.status, r.urgent ? "coral" : r.area === "delays" ? "yellow" : "white")}</div><p>${isTeacherUpdate(r) ? esc(r.name) + " · " : ""}${esc(r.kind)} · ${at(r.created)}</p><p>${esc(r.details.slice(0, 115))}</p></button>`;
}
function ticketTable(items) {
  return table(
    ["ID", "Raised by", "Bus / Route", "Category", "Priority", "Status", ""],
    items.map(
      (r) =>
        `<tr class="${r.id === selected ? "selected" : r.urgent ? "hot" : ""}" data-act="case" data-key="${r.id}"><td>#TK-${r.id}</td><td>${esc(r.name)}<small>${esc(r.uid)} · ${r.role}</small></td><td>${esc(busOf(r))}</td><td>${esc(r.kind)}</td><td>${r.urgent ? tag("Urgent", "coral") : tag("Normal", "blue")}</td><td>${esc(r.status)}</td><td>${btn("case", "Review", "dark", r.id)}</td></tr>`,
    ),
  );
}
function historyBox(r) {
  const events = [
    ...r.log,
    { created: r.created, name: r.name, action: "Reported", details: "" },
  ];
  return card(
    "Action Log",
    `<div class="stack tight">${events.map((x) => `<div class="wrap"><small>${at(x.created)} · ${esc(x.name)}</small><strong>${esc(x.action)}</strong> ${esc(x.details)}</div>`).join("")}</div>`,
  );
}
function detail(r) {
  if (!r) return empty("Choose a report to review it.", "fact_check");
  const e = r.area === "emergency",
    q = r.area === "queries",
    t = tripOf(r),
    closed = r.status === "Resolved";
  const action = (op, label = op, color = "") => btn(op, label, color, r.id);
  let actions = [];
  if (!closed) {
    if (r.status === "New")
      actions.push(
        action("Acknowledge", q ? "Start review" : "Acknowledge", "dark"),
      );
    if (e) {
      if (r.status === "Acknowledged")
        actions.push(action("Assistance", "Log assistance", "blue"));
      if (t && ["Acknowledged", "Assistance"].includes(r.status))
        actions.push(action("Dispatch", "Dispatch replacement", "dark"));
      if (r.status === "Dispatched" && t)
        actions.push(action("Transfer", "Confirm transfer", "lavender"));
    }
    if (r.area === "emergency" && !r.verified_at)
      actions.push(action("Verify", "Verify emergency", "coral"));
    if (r.area === "delays")
      actions.push(action("Update delay", "Update delay", "yellow"));
    if (!q && t)
      actions.push(
        action("Notify riders", "Notify students & teachers", "blue"),
      );
    actions.push(
      action("Reply", q ? "Reply to user" : "Reply to driver", "dark"),
      action("Internal note"),
    );
    if (
      r.kind === "Stop change" &&
      data.access.includes("accounts") &&
      (!r.end_day || r.end_day >= data.day)
    )
      actions.push(action("Approve stop", "Approve stop change", "lavender"));
    if (!r.urgent) actions.push(action("Escalate", "Escalate", "red"));
    if (r.decision) {
      if (data.access.includes("accounts"))
        actions.push(action("Resolve", "Decline request", "red"));
    } else
      actions.push(
        action("Resolve", q ? "Resolve ticket" : "Mark resolved", "green"),
      );
  }
  const stages = [
    "New",
    "Acknowledged",
    "Assistance",
    "Dispatched",
    "Transferred",
    "Resolved",
  ];
  const timeline = e
    ? `<div class="timeline">${stages.map((s, i) => `<span class="${s === r.status ? "green" : s === "New" || r.log.some((l) => l.action === ["", "Acknowledge", "Assistance", "Dispatch", "Transfer", "Resolve"][i]) ? "blue" : "gray"}">${i + 1}. ${i === 0 ? "Reported" : s}</span>`).join("")}</div>`
    : "";
  const info = q
    ? `<small>${esc(r.name)} · ${esc(r.uid)} · ${esc(r.stop)}</small>`
    : facts([
        ["Driver", r.name + " · " + r.uid],
        [
          "Report GPS",
          r.lat == null
            ? "Unavailable"
            : r.lat.toFixed(5) + ", " + r.lon.toFixed(5),
        ],
        ...(r.minutes ? [["Reported delay", r.minutes + " min"]] : []),
        ...(r.area === "emergency"
          ? [
              [
                "Verification",
                r.verified_at
                  ? "Verified · " + r.verified_by + " · " + at(r.verified_at)
                  : "Unverified",
              ],
            ]
          : []),
        ...(r.replacement
          ? [["Replacement", "Bus " + r.replacement + " · " + r.backup]]
          : []),
      ]);
  return `<div class="stack">${card((q ? "#TK-" : "#") + r.id + " · " + esc(busOf(r)), `<div class="stack tight"><div class="row">${tag(r.kind, r.urgent ? "coral" : "blue")}<small>${at(r.created)}</small></div>${timeline}${info}${r.decision ? stopRequestSummary(r) : `<div class="item"><p>${esc(r.details)}</p></div>`}<div class="line">${actions.join("")}${q ? "" : contact(r.uid)}</div></div>`, tag(r.status, closed ? "green" : "yellow"))}${historyBox(r)}</div>`;
}
function stopRequestSummary(r) {
  const format = (day) =>
    new Date(day + "T00:00:00+05:30").toLocaleDateString("en-IN", {
      timeZone: "Asia/Kolkata",
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  const days = (Date.parse(r.end_day) - Date.parse(r.start_day)) / 86400000 + 1;
  const status =
    r.decision === "Pending" && r.end_day < data.day ? "Expired" : r.decision;
  const notice = isTeacherUpdate(r);
  const previous = r.role === "teacher" && r.decision === "Pending"
    ? data.cases.find((item) => item.uid === r.uid && item.decision === "Approved" &&
        item.start_day <= r.end_day && item.end_day >= r.start_day)
    : null;
  return facts([
    ["Regular stop", r.base_stop + " · Route " + r.base_route],
    ...(previous ? [["Existing change", previous.new_stop + " · Route " + previous.new_route +
      " · " + format(previous.start_day) + " – " + format(previous.end_day)]] : []),
    [notice ? "New stop" : "Requested stop", r.new_stop + " · Route " + r.new_route],
    ["From", format(r.start_day)],
    ["Through", format(r.end_day)],
    ["Duration", days + (days === 1 ? " day" : " days")],
    [notice ? "Update" : "Decision", notice ? "Teacher changed stop" : status],
  ]) + (notice ? "<p>For information only. No approval needed.</p>" : `<div class="item"><b>Reason for trip change</b><p class="trip-reason">${esc(r.reason ?? r.details) || "No reason recorded"}</p></div>`);
}
function queries() {
  const list = all("queries").sort(
    (a, b) => Number(b.urgent) - Number(a.urgent),
  );
  const result = list.filter(
    (r) =>
      matches(r.name, r.uid, r.bus, r.id, "#TK-" + r.id, r.details, r.kind) &&
      (!filters.kind || r.kind === filters.kind) &&
      (!filters.state || r.status === filters.state),
  );
  const stats = [
    ["Total queries", list.length],
    ...["New", "In progress", "Resolved"].map((s) => [
      s,
      list.filter((r) => r.status === s).length,
    ]),
    ["Urgent & open", openCases("queries").filter((r) => r.urgent).length],
  ];
  return `<div class="stack"><div class="metrics">${stats.map((x) => metric(...x)).join("")}</div><div class="filter">${input("q", "Search ticket, name, ID or bus") + select("kind", "All categories", ["Pickup issue", "Stop change", "Teacher stop update", "Safety", "Overcrowding", "Other"]) + select("state", "All statuses", ["New", "In progress", "Resolved"])}</div><div class="split">${card("Ticket Queue", ticketTable(result), tag(result.length + " tickets", "blue"))}<div id="detail">${detail(result.find((r) => r.id === selected) || result[0])}</div></div></div>`;
}
function emergency() {
  const list = all("emergency").filter((r) =>
    filters.state === "History"
      ? r.status === "Resolved"
      : r.status !== "Resolved",
  );
  const active = list.find((r) => r.id === selected) || list[0];
  return `<div class="split reverse"><div class="stack">${card("Incidents", `<div class="stack tight scroll">${list.map(caseLink).join("") || empty("No incidents in this queue.", "health_and_safety")}</div>`, select("state", "Active", ["History"]))}${card("Response Protocol", "<p>Contact emergency services directly when needed. Coordinate assistance with the driver. Confirm passenger safety before closing an incident.</p>")}</div><div id="detail">${detail(active)}</div></div>`;
}
function delays() {
  const records = openCases("delays"),
    known = records.filter((r) => r.minutes);
  const minutes = known.map((r) => r.minutes);
  const list = all("delays").filter(
    (r) =>
      (filters.state === "History") === (r.status === "Resolved") &&
      matches(r.uid, r.bus, r.name, r.details) &&
      (!filters.severity || severity(r) === filters.severity),
  );
  const active = list.find((r) => r.id === selected);
  function severity(r) {
    return !r.minutes
      ? "Unconfirmed"
      : r.minutes <= 10
        ? "Minor"
        : r.minutes <= 20
          ? "Moderate"
          : "Major";
  }
  const rows = list.map((r) => {
    const t = tripOf(r);
    return `<tr data-act="case" data-key="${r.id}"><td>${esc(busOf(r))}<small>${t ? "Route " + t.routes.join(" + ") : "No active trip"}</small></td><td>${esc(r.name)}</td><td>${at(r.created)}</td><td>${tag(r.minutes ? r.minutes + " min" : "Unconfirmed", { Major: "coral", Moderate: "yellow", Minor: "green" }[severity(r)])}</td><td>${esc(r.details)}</td><td>${t?.riders ?? "—"}</td><td>${btn("case", "Review", "dark", r.id)}</td></tr>`;
  });
  return `<div class="stack"><div class="metrics">${metric("Active delayed buses", data.trips.filter(delayOf).length) + metric("Open reports", records.length) + metric("Average delay", minutes.length ? Math.round(minutes.reduce((a, b) => a + b, 0) / minutes.length) + " min" : "—") + metric("Longest delay", minutes.length ? Math.max(...minutes) + " min" : "—")}</div>
 <div class="filter">${input("q", "Bus, driver or reason") + select("severity", "All severities", ["Minor", "Moderate", "Major", "Unconfirmed"]) + select("state", "Open", ["History"])}</div>
 ${card("Delay reports", table(["Bus & route", "Driver", "Reported", "Delay", "Reason", "Assigned riders", ""], rows), `<div class="line">${tag("Minor · 1–10 min", "green") + tag("Moderate · 11–20 min", "yellow") + tag("Major · 21+ min", "coral")}</div>`)}
 <div id="detail">${active ? detail(active) : ""}</div>${card(
   "Frequently Delayed Routes",
   chart(
     data.trends.map((x) => ["Route " + x.route, x.total]),
     "×",
   ),
   tag("Last 30 days", "lavender"),
 )}</div>`;
}
function security() {
  const logs = data.security || [];
  const locked = data.locked || [];
  const sessions = data.sessions || [];
  const alerts = logs.filter(
    (x) => x.severity === "high" || x.severity === "critical",
  ).length;
  const unverified = openCases("emergency").filter(
    (r) => !r.verified_at,
  ).length;
  const sevColor = (s) =>
    s === "critical"
      ? "coral"
      : s === "high"
        ? "red"
        : s === "warn"
          ? "yellow"
          : "gray";
  const stats = [
    ["High / Critical alerts", alerts, alerts ? "coral" : "green", "warning"],
    [
      "Locked accounts",
      locked.length,
      locked.length ? "yellow" : "green",
      "lock",
    ],
    ["Active devices", sessions.length, "blue", "devices"],
    [
      "Unverified emergencies",
      unverified,
      unverified ? "coral" : "green",
      "verified_user",
    ],
  ];
  return `<div class="stack">
    <div class="metrics">${stats.map((x) => metric(...x)).join("")}</div>
    <div class="split">
      ${card(
        "Security Audit Log",
        table(
          ["Time", "Severity", "Event", "Actor", "Details"],
          logs.map((l) => [
            at(l.created),
            tag(l.severity, sevColor(l.severity)),
            esc(l.event),
            esc(l.actor || "—"),
            esc([l.target, l.details, l.ip].filter(Boolean).join(" · ") || "—"),
          ]),
        ),
        tag(logs.length + " recent", "blue"),
      )}
      <div class="stack">
        ${card(
          "Locked Accounts",
          locked.length
            ? table(
                ["Account", "Failures", "Action"],
                locked.map((x) => [
                  esc(x.key),
                  esc(x.count),
                  btn("unlock", "Unlock", "green", x.key),
                ]),
              )
            : empty("No locked accounts.", "verified_user"),
        )}
        ${card(
          "Active Devices / Sessions",
          sessions.length
            ? table(
                ["User", "Device", "IP", "Action"],
                sessions.map((s) => [
                  esc(s.uid + " (" + s.role + ")"),
                  esc(s.device || "Browser"),
                  esc(s.ip || "—"),
                  btn("revoke-session", "Revoke", "red", s.id),
                ]),
              )
            : empty("No active sessions.", "devices"),
        )}
      </div>
    </div>
  </div>`;
}
function modal(title, html, label, fn) {
  dlg.innerHTML = `<form class="stack tight"><div class="row"><h2>${esc(title)}</h2>${btn("close", "Close")}</div>${html}<p id="error" role="alert" class="error"></p>${fn ? `<button type="submit" class="dark">${esc(label)}</button>` : ""}</form>`;
  $("dialog form").onsubmit = (e) => {
    e.preventDefault();
    fn?.(Object.fromEntries(new FormData(e.target)));
  };
  if (!dlg.open) dlg.showModal();
}
const message = (label) =>
  `<label>${label}<textarea required name="text" maxlength="800" rows="4"></textarea></label>`;
const check = (label) =>
  `<label class="line"><input type="checkbox" name="confirmed" style="width:auto" required>${label}</label>`;
function handleCase(op, r) {
  if (!r) return toast("Refresh to see this report.");
  const send = (fields) =>
    save("admin-case", {
      id: r.id,
      op,
      revision: r.revision,
      ...fields,
      confirmed: !!fields?.confirmed,
    });
  if (["Acknowledge", "Escalate"].includes(op)) return send({});
  let html = message(
    {
      "Internal note": "Visible only to authorised office staff",
      Reply: "Private message to " + esc(r.name),
      Resolve: "Resolution to send to " + esc(r.name),
      Assistance: "Assistance arranged · shared with driver",
      "Notify riders": "Message to all riders assigned to this trip",
      Verify: "Verification note (confirmed by phone or location)",
    }[op],
  );
  if (op === "Resolve" && r.area === "emergency")
    html +=
      check("I have confirmed passenger safety.") +
      (r.status === "Dispatched"
        ? "<p>This cancels the outstanding replacement assignment.</p>"
        : "");
  if (op === "Update delay")
    html = `<label>Estimated delay in minutes<input required type="number" name="minutes" value="${r.minutes || ""}" min="1" max="720"></label>`;
  if (op === "Resolve" && r.decision) {
    return modal(
      "Decline stop change",
      stopRequestSummary(r) + message("Reason to send to " + esc(r.name)),
      "Decline request",
      send,
    );
  }
  if (op === "Approve stop") {
    if (r.decision) {
      return modal(
        "Approve stop change",
        `<p>${esc(r.name)} · ${esc(r.uid)}</p>` +
          stopRequestSummary(r) +
          check("Update the bus pass, pickup and return for these dates only."),
        "Approve request",
        () => send({ confirmed: true }),
      );
    }
    const choices = Object.entries(data.routes).flatMap(([route, stops]) =>
      stops
        .slice(0, -1)
        .filter((stop) => route !== r.route || stop !== r.stop)
        .map((stop) =>
          option(
            JSON.stringify([route, stop]),
            "Route " + route + " · " + stop,
          ),
        ),
    );
    modal(
      "Approve stop change",
      `<p>${esc(r.name)} · ${esc(r.stop)} · Route ${esc(r.route)}</p><p>${esc(r.details)}</p><label>New pickup assignment<select name="newStop" required><option value="">Select stop</option>${choices.join("")}</select></label>` +
        check("I verified this permanent change with the college."),
      "Update pickup",
      (fields) => {
        const [route, stop] = JSON.parse(fields.newStop);
        send({
          route,
          stop,
          fromRoute: r.route,
          fromStop: r.stop,
          confirmed: true,
        });
      },
    );
    return;
  }
  if (op === "Dispatch") {
    const reserved = openCases("emergency")
      .filter((x) => x.status === "Dispatched")
      .map((x) => x.replacement);
    const options = data.available.flatMap((d) =>
      d.buses
        .split(",")
        .filter(
          (b) => !reserved.includes(b) && !data.trips.some((t) => t.bus === b),
        )
        .map((b) =>
          option(JSON.stringify([d.id, b]), "Bus " + b + " · " + d.name),
        ),
    );
    if (!options.length)
      return modal(
        "No available replacements",
        "<p>No free authorised bus and driver pair. Coordinate assistance with the transport office.</p>",
      );
    html = `<label>Available driver & bus<select name="pair">${options.join("")}</select></label><label>Estimated arrival in minutes · optional<input type="number" name="minutes" min="1" max="720"></label><p>This reserves the bus and sends an in-app request to the driver. Confirm the handover separately.</p>`;
  }
  if (op === "Transfer")
    html =
      check(
        "The passengers and driver have completed the handover to Bus " +
          esc(r.replacement) +
          ".",
      ) +
      "<p>This changes the active bus and driver, clears the previous GPS position and alerts riders.</p>";
  modal(
    op + " · #" + r.id,
    html,
    op === "Reply" ? "Send reply" : op,
    (fields) => {
      if (fields.minutes) fields.minutes = Number(fields.minutes);
      if (fields.pair) [fields.driver, fields.bus] = JSON.parse(fields.pair);
      send(fields);
    },
  );
}
function review(uid) {
  const a = data.pending.find((x) => x.id === uid);
  const options = (items) => items.map((k) => option(k, k)).join("");
  const assign =
    a.role === "driver"
      ? `<label>Bus<select name="bus">${options(Object.keys(data.buses))}</select></label>`
      : `<label>Route<select name="route">${options(Object.keys(data.routes))}</select></label><label>Stop<select name="stop"></select></label>`;
  modal(
    "Review " + a.role,
    `<p>${esc(a.name)} · ${esc(uid)} · ${esc(a.email)}</p><label>Decision<select name="op"><option>Approve</option><option>Reject</option></select></label><div id="assignment">${assign}</div>` +
      check("I have verified the application."),
    "Save decision",
    (fields) => save("admin-account", { uid, ...fields }),
  );
  const { op, route, stop } = $("dialog form").elements;
  op.onchange = () => (el("assignment").hidden = op.value === "Reject");
  if (route) {
    route.onchange = () =>
      (stop.innerHTML = options(data.routes[route.value].slice(0, -1)));
    route.onchange();
  }
}
document.addEventListener("input", (e) => {
  const key = e.target.dataset.filter;
  if (!key) return;
  filters[key] = e.target.value;
  focusBus = null;
  render();
});
document.addEventListener("click", async (e) => {
  const node = e.target.closest("[data-act]");
  if (!node) return;
  const { act, key } = node.dataset;
  try {
    if (act === "close") return dlg.close();
    if (act === "menu") {
      document.body.classList.toggle(innerWidth <= 1000 ? "open" : "collapsed");
      return setTimeout(() => map?.invalidateSize(), 60);
    }
    if (writing) return;
    if (act === "logout") {
      await api("logout");
      reset();
      location.replace("/admin");
      return;
    }
    if (act === "refresh") return await refresh(true);
    if (act === "search") {
      modal(
        "Search transport",
        input("global", "Name, stop, bus or ticket") +
          '<div id="matches" class="stack tight"></div>',
      );
      const field = $("dialog input");
      field.removeAttribute("data-filter");
      field.oninput = () => {
        const term = field.value.toLowerCase().trim();
        const test = (...fields) =>
          fields.join(" ").toLowerCase().includes(term);
        const trips = (data.trips || []).filter((t) =>
          test(t.name, t.driver, "bus " + t.bus, t.routes.join(" "), ...t.path),
        );
        const tickets = data.cases.filter((r) =>
          test(r.name, r.uid, r.id, r.kind, r.details, busOf(r)),
        );
        el("matches").innerHTML =
          trips
            .map((t) =>
              btn("fleet", "Bus " + t.bus + " · " + t.name, "blue", t.id),
            )
            .join("") +
            tickets
              .filter((r) => r.status !== "Resolved")
              .slice(0, 15)
              .map(caseLink)
              .join("") || empty("No matching live trips or open reports.");
      };
      field.oninput();
      return;
    }
    if (act === "inbox") {
      const list = data.cases.filter((r) => r.status !== "Resolved");
      const notices = data.cases.filter(isTeacherUpdate);
      if (notices.length) {
        store.lastTeacherUpdate = notices[0].id;
        el("dot").hidden = !list.some((r) => r.status === "New") && !data.pending?.length;
      }
      return modal(
        "Notifications",
        (list.map(caseLink).join("") || empty("No open reports.")) +
          (notices.length ? "<h3>Teacher stop updates</h3>" + notices.map(caseLink).join("") : ""),
      );
    }
    if (act === "account") return review(key);
    if (act === "planning") return allocation();
    if (act === "plan") return setBusPlan(key);
    if (act === "calendar") return schoolCalendar();
    if (act === "event") return editService(key);
    if (act === "remove-day")
      return modal(
        "Remove schedule",
        "Use the fallback timetable instead?",
        "Remove",
        () => save("admin-calendar", { day: key, remove: true }),
      );
    if (act === "passes") return managePasses();
    if (act === "pass-status") return passStatus(key === "suspend");
    if (act === "pass-profile") return passProfile();
    if (act === "late") return lateReview();
    if (act === "review-late")
      return modal(
        "Verify late arrival",
        '<label>Reason shown on passes<input name="reason" required maxlength="150"></label>' +
          check("I verified the arrival and boarding records."),
        "Issue late passes",
        (f) =>
          save("admin-late", {
            ...f,
            trip: Number(key),
            confirmed: !!f.confirmed,
          }),
      );
    if (act === "analytics") return await monthly();
    if (act === "manage") return management();
    if (act === "add-route") return addRoute();
    if (act === "add-bus") return addBus();
    if (act === "enrol") return enrol();
    if (act === "reissue" || act === "disable") return accountAction(act);
    if (act === "revoke-session")
      return modal(
        "Revoke session",
        "<p>Sign out this device immediately?</p>",
        "Revoke",
        () => save("admin-revoke-session", { id: Number(key) }),
      );
    if (act === "unlock")
      return modal(
        "Unlock account",
        "<p>Clear failed login lockout for <b>" + esc(key) + "</b>?</p>",
        "Unlock",
        () => save("admin-unlock", { key }),
      );
    if (act === "pickups" || act === "pending") {
      el(act).scrollIntoView({ behavior: "smooth" });
      return;
    }
    if (act === "center")
      return map.fitBounds(map.routes, { padding: [45, 40] });
    if (act === "tiles") {
      devicePrefs.mapTiles = RideMap.streetsEnabled(data.tiles) ? "no" : "yes";
      render();
      return;
    }
    if (act === "focus") {
      focusBus = Number(key);
      render();
      window.scrollTo(0, 0);
      return;
    }
    if (act === "case") {
      const r = caseOf(key);
      if (dlg.open) filters = {};
      if (dlg.open) dlg.close();
      if (area === r.area) {
        selected = r.id;
        render();
      } else {
        location.hash = links(r.area, r.id);
      }
      setTimeout(() => {
        if (innerWidth <= 800 || r.area === "delays")
          el("detail")?.scrollIntoView({ block: "start" });
      }, 80);
      return;
    }
    if (Object.prototype.hasOwnProperty.call(pages, act)) {
      if (dlg.open) dlg.close();
      if (location.hash === links(act, key)) navigate();
      else location.hash = links(act, key);
      return;
    }
    if (act === "route" || act === "announce") {
      const trip = data.trips.find((x) => x.id === Number(key));
      if (act === "announce")
        return modal(
          "Bus " + trip.bus,
          message("Send to the driver and all assigned riders"),
          "Send announcement",
          (f) => save("admin-announce", { trip: trip.id, ...f }),
        );
      return modal(
        "Route " + trip.routes.join(" + "),
        facts(
          trip.path.map((s, i) => [
            esc(s),
            i < trip.idx
              ? "Passed"
              : trip.phase === "complete"
                ? "Complete"
                : trip.eta[i] === 0
                  ? "At stop"
                  : "~" + clock(data.now + trip.eta[i] * 60),
          ]),
        ),
      );
    }
    handleCase(act, caseOf(key));
  } catch (e) {
    toast(e.message);
  }
});
function firstOffice() {
  // Generate the time-based authenticator setup key on the owner's device.
  const secret = Array.from(
    crypto.getRandomValues(new Uint8Array(32)),
    (x) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"[x & 31],
  ).join("");
  modal(
    "Set up the transport office",
    `
    <label>Private setup key<input type="password" name="key" required autocomplete="off"></label>
    <div class="pair">
      <label>Admin ID<input name="id" required maxlength="32" autocomplete="username"></label>
      <label>Full name<input name="name" required maxlength="80"></label>
    </div>
    <label>Official college email<input type="email" name="email" required></label>
    <label>Password<input name="password" type="password" autocomplete="new-password" required minlength="15" maxlength="128" placeholder="At least 15 characters"></label>
    <p>Add SJCE Ride to your authenticator as a time-based account. Save this key in the authenticator before continuing.</p>
    <label>Authenticator setup key<input readonly id="auth-key" value="${secret}"></label>
    <label>Authenticator code<input name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" required></label>`,
    "Create super administrator",
    async (fields) => {
      const submit = $("dialog [type=submit]");
      if (submit.disabled) return;
      submit.disabled = true;
      try {
        await api("setup", { ...fields, secret });
        dlg.close();
        form.elements.id.value = fields.id;
        form.elements.email.value = fields.email;
        modal(
          "Office account created",
          "<p>Sign in using your password and the next code from your authenticator.</p>",
        );
      } catch (e) {
        el("error").textContent = e.message;
      } finally {
        submit.disabled = false;
      }
    },
  );
}
function management() {
  modal(
    "Manage transport",
    `<p>Add routes and buses before assigning people to them.</p>
  ${btn("add-route", "Add route", "green")}${btn("add-bus", "Add bus", "blue")}
  ${btn("enrol", "Add account", "dark")}${btn("reissue", "Reissue activation link")}${btn("disable", "Disable account", "red")}`,
  );
}
function addRoute() {
  const routes = Object.values(data.routes);
  const campus = routes[0]?.slice(-1)[0];
  const slots = campus && data.slots.college && data.slots.home
    ? `<p>Use the current trip times of ${esc(data.slots.college)} and ${esc(data.slots.home)}. End at ${esc(campus)}.</p>`
    : '<div class="pair"><label>To college<input type="time" name="college" required></label><label>To home<input type="time" name="home" required></label></div>';
  modal(
    "Add route",
    `<label>Route number<input required name="route" maxlength="12"></label>
    ${slots}
    <p>List one stop per line in pickup order, with the campus last. Separate the name and decimal GPS coordinates with a vertical bar.</p>
    <label>Stops<textarea name="stops" rows="6" required placeholder="Stop name | Latitude | Longitude"></textarea></label>
    ${
      campus
        ? btn("reuse", "Insert saved stop") +
          '<select aria-label="Saved stops" id="saved-stop">' +
          Object.keys(data.points)
            .map((k) => option(k, k))
            .join("") +
          "</select>"
        : ""
    }`,
    "Save route",
    (fields) => save("admin-route", fields),
  );
  if (campus)
    $('[data-act="reuse"]').onclick = (e) => {
      e.stopPropagation();
      const name = el("saved-stop").value;
      const field = $("dialog textarea");
      field.value = [
        field.value.trim(),
        [name, ...data.points[name]].join(" | "),
      ]
        .filter(Boolean)
        .join("\n");
    };
}
function addBus() {
  modal(
    "Add bus",
    `<label>Bus number<input name="bus" required maxlength="12"></label>
    <label>Registration plate<input name="plate" required maxlength="22"></label>`,
    "Save bus",
    (fields) => save("admin-bus", fields),
  );
}
function enrol() {
  const routes = Object.keys(data.routes);
  const buses = Object.keys(data.buses);
  if (!routes.length)
    return modal("Add a route first", btn("add-route", "Add route", "green"));
  const options = (list) => list.map((k) => option(k, k)).join("");
  modal(
    "Add account",
    `
    <label>Role<select name="role"><option value="student">Student</option><option value="teacher">Teacher</option><option value="driver">Driver</option></select></label>
    <label>Full name<input name="name" required maxlength="80"></label>
    <label><span id="uid-label">Register number</span><input name="uid" required maxlength="32"></label>
    <div class="pair" id="pickup-assign">
      <label>Route<select name="route">${options(routes)}</select></label>
      <label>Stop<select name="stop"></select></label>
    </div>
    <label id="bus-assign" hidden>Bus<select name="bus">${options(buses)}</select>${buses.length ? "" : "Add a bus first."}</label>
    ${check("I have verified the identity and assignment.")}`,
    "Create activation link",
    (fields) => save("admin-enrol", fields),
  );
  const { role, route, stop, bus } = $("dialog form").elements;
  route.onchange = () =>
    (stop.innerHTML = options(data.routes[route.value].slice(0, -1)));
  route.onchange();
  role.onchange = () => {
    const driver = role.value === "driver";
    el("uid-label").textContent = driver
      ? "Phone number"
      : role.value === "teacher"
        ? "Teacher ID"
        : "Register number";
    el("pickup-assign").hidden = driver;
    el("bus-assign").hidden = !driver;
    bus.required = driver;
    $('dialog [type="submit"]').disabled = driver && !buses.length;
  };
}
function accountAction(act) {
  const disable = act === "disable";
  const label = disable ? "Disable account" : "Reissue activation link";
  modal(
    label,
    `<label>Register number, teacher ID or driver phone<input required name="uid" maxlength="32"></label>
  ${check(disable ? "End this person's sessions and disable access." : "Cancel the old invitation and issue a new one.")}`,
    label,
    (fields) => save("admin-" + act, fields),
  );
}
dlg.addEventListener("close", () => {
  if (!dlg.open) dlg.replaceChildren();
});

function checkSetup() {
  if (location.hash === "#setup" && !data) {
    delete store.adminToken;
    history.replaceState(null, "", location.pathname);
    if (["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)) firstOffice();
  }
}
async function boot() {
  try {
    if (!store) throw Error("Allow site storage or open this link in your browser to sign in.");
    window.addEventListener("hashchange", checkSetup);
    checkSetup();
    setInterval(() => refresh(), 5000);
    if (store.adminToken) await refresh(true);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refresh();
    });
  } catch (e) {
    el("login-error").textContent = e.message;
  }
}
boot();

function officeActions() {
  if (!data.plans) return "";
  const pressure = data.demand.filter(d => ["near","over","full"].includes(d.risk));
  const pending = data.lateRuns.filter(
    (r) => r.day === data.day && !r.approved && r.boarded,
  );
  return `<div class="line campus-actions">
    ${btn("calendar", "College calendar", "blue")}${btn("planning", pressure.length ? "Capacity alerts · " + pressure.length : "Bus allocation", pressure.length ? "yellow" : "green")}
    ${data.access.includes("accounts") ? btn("passes", "Bus passes", "lavender") : ""}
    ${btn("late", "Late arrivals" + (pending.length ? " · " + pending.length : ""), pending.length ? "yellow" : "white")}
    ${btn("analytics", "Monthly report", "white")}</div>`;
}
function schoolCalendar() {
  modal(
    "College calendar",
    `<p>Publish a timetable for all routes. A dated change takes priority over regular service.</p>
    ${btn("event", "Regular timetable", "green", "default")}${btn("event", "Add a date", "dark")}
    ${data.calendar
      .map(
        (
          r,
        ) => `<div class="item"><div class="row"><b>${esc(r.label)}</b><small>${r.day === "default" ? "Regular" : esc(r.day)}</small></div>
       <p>${r.closed ? "No bus service" : esc(r.college) + " to college · " + esc(r.home) + " return · Report by " + esc(r.reporting)}</p>
       <div class="line">${btn("event", "Edit", "white", r.day)}${btn("remove-day", "Remove", "red", r.day)}</div></div>`,
      )
      .join("")}`,
  );
}
function editService(day) {
  const entry = data.calendar.find((d) => d.day === day),
    base =
      entry || data.calendar.find((d) => d.day === "default") || data.slots;
  const time = (k, name) =>
    `<label>${name}<input required name="${k}" type="time" value="${esc(base[k] || data.slots[k] || "")}"></label>`;
  modal(
    day === "default" ? "Regular timetable" : "Schedule change",
    `${day !== "default" ? `<label>Date<input required type="date" name="day" value="${esc(day || data.day)}" min="${data.day}" ${day ? "readonly" : ""}></label>` : ""}
    <label>Name<input name="label" maxlength="60" value="${esc(entry?.label || (day === "default" ? "Regular service" : ""))}" placeholder="Exams, half day or holiday" required></label>
    ${day !== "default" ? `<label class="line"><input type="checkbox" style="width:auto" name="closed" ${entry?.closed ? "checked" : ""}>No service on this date</label>` : ""}
    <div class="stack" id="service-times"><div class="pair">${time("college", "Morning departure")}${time("home", "Campus departure")}</div>${time("reporting", "Campus reporting time")}</div>`,
    "Publish schedule",
    (f) =>
      save("admin-calendar", { ...f, day: day || f.day, closed: !!f.closed }),
  );
  const closed = $('[name="closed"]');
  if (closed) {
    closed.onchange = () => {
      el("service-times").hidden = closed.checked;
      el("service-times")
        .querySelectorAll("input")
        .forEach((n) => (n.disabled = closed.checked));
    };
    closed.onchange();
  }
}
function allocation() {
  modal(
    "Bus allocation",
    `<p>Before departure, expected demand uses the higher of today’s requests and typical boardings on this weekday (at least two of the past four weeks). Active trips show requests plus confirmed boardings. Drivers confirm occupancy.</p>
    ${
      data.demand
        .map(
          (
            d,
          ) => `<div class="item"><div class="row"><b>Route ${esc(d.route)} · To ${esc(d.direction)}</b>${tag(d.expected + " / " + (d.capacity || "—"), ["over","full"].includes(d.risk) ? "coral" : d.risk === "near" ? "yellow" : "blue")}</div>
      <p>${d.total} requested · ${d.expected} expected${d.historical ? " · Based on past trips" : ""}</p>
      ${d.capacity ? `<progress style="width:100%;accent-color:${d.expected>=d.capacity?"#b93833":d.risk==="near"?"#d99400":"#188466"}" aria-label="Expected demand" value="${Math.min(d.expected,d.capacity)}" max="${d.capacity}"></progress>` : ""}
      <p>${d.bus ? "Bus " + esc(d.bus) : "No bus assigned"} · ${esc(d.advice)}</p>
      ${d.spare ? `<p>Spare to review · Bus ${esc(d.spare)}</p>` : ""}</div>`,
        )
        .join("") || empty("No requests or active trips yet.")
    }
    <h3>Capacity & parking</h3>
    ${
      Object.keys(data.buses)
        .map((bus) => {
          const p = data.plans.find((x) => x.bus === bus);
          return `<div class="item row"><div><b>Bus ${esc(bus)}</b><p>${p ? esc([p.route ? "Route " + p.route : "Spare", p.bay, p.capacity + " riders"].filter(Boolean).join(" · ")) : "No plan yet"}</p></div>${btn("plan", "Edit", "blue", bus)}</div>`;
        })
        .join("") || empty("Add a bus in Manage transport first.")
    }`,
  );
}
function setBusPlan(bus) {
  const p = data.plans.find((x) => x.bus === bus) || {};
  modal(
    "Bus " + bus,
    `<p>This plan helps riders find their bus. The active trip takes priority.</p>
    <label>Planned route<select name="route">${option("", "Spare bus")}${Object.keys(
      data.routes,
    )
      .map((r) => option(r, "Route " + r, p.route))
      .join("")}</select></label>
    <label>Permitted capacity<input name="capacity" required min="1" max="250" type="number" value="${p.capacity || ""}"></label>
    <label>Parking zone and bay<input name="bay" maxlength="45" value="${esc(p.bay || "")}" placeholder="Zone B · Bay 07"></label>
    <p>Optional coordinates place the bay on the campus map.</p>
    <div class="pair"><label>Latitude<input type="number" min="-90" max="90" step="any" name="lat" value="${p.lat ?? ""}"></label>
      <label>Longitude<input type="number" min="-180" max="180" step="any" name="lon" value="${p.lon ?? ""}"></label></div>`,
    "Save bus plan",
    (f) => save("admin-plan", { ...f, bus }),
  );
}
function lateReview() {
  modal(
    "Campus arrivals",
    `<p>Only riders with a recorded boarding qualify for a same-day late entry record. Set reporting times in the college calendar.</p>
    ${
      data.lateRuns
        .map(
          (
            l,
          ) => `<div class="item stack tight"><div class="row"><b>Bus ${esc(l.bus)} · ${esc(l.day)}</b>${tag(Math.floor((l.actual - l.expected) / 60) + " min late", "yellow")}</div>
    <p>Due ${clock(l.expected)} · Arrived ${clock(l.actual)} · ${l.boarded} boarded</p>
    ${l.approved ? tag("Verified", "green") : l.day === data.day && l.boarded ? btn("review-late", "Review delay", "dark", l.trip) : "No eligible riders today"}</div>`,
        )
        .join("") || empty("No recorded late arrivals.")
    }`,
  );
}
function managePasses() {
  modal(
    "Bus passes",
    `<p>Update a rider’s photo, department and validity date, or manage a suspension.</p>
    ${btn("pass-profile", "Update or renew pass", "green")}
    ${btn("pass-status", "Suspend pass", "red", "suspend")}
    ${btn("pass-status", "Lift suspension", "blue", "resume")}`,
  );
}
function passStatus(suspend) {
  const label = suspend ? "Suspend pass" : "Lift suspension";
  modal(
    label,
    `<label>Register number or teacher ID<input required name="uid" maxlength="64"></label>
    ${check(suspend ? "Suspend this pass without disabling the rider’s account." : "Remove the suspension. The original expiry date still applies.")}`,
    label,
    (f) => save("admin-pass-status", { uid: f.uid, suspend }),
  );
}
function passProfile() {
  modal(
    "Pass details",
    `<label>Register number or teacher ID<input required name="uid" maxlength="64"></label>
    <label>Department<input required name="department" maxlength="60"></label>
    <label>Year or faculty designation<input required name="batch" maxlength="60"></label>
    <label>Valid through<input type="date" name="until" required></label>
    <label>College portrait · optional<input type="file" accept="image/png,image/jpeg" id="portrait"></label>`,
    "Save details",
    async (f) => {
      const file = el("portrait").files[0];
      if (file) {
        try {
          const image = await createImageBitmap(file);
          const canvas = document.createElement("canvas"),
            scale = Math.min(132 / image.width, 156 / image.height, 1);
          canvas.width = image.width * scale;
          canvas.height = image.height * scale;
          canvas
            .getContext("2d")
            .drawImage(image, 0, 0, canvas.width, canvas.height);
          image.close();
          f.photo = canvas.toDataURL("image/jpeg", 0.7).split(",")[1];
          if (f.photo.length > 13652) throw Error();
        } catch {
          el("error").textContent = "Choose a smaller JPEG or PNG.";
          return;
        }
      }
      await save("admin-pass", f);
    },
  );
}
async function monthly(month = data.day.slice(0, 7)) {
  const report = await api("admin-analytics", { month });
  const t = {...report.totals, ...report.performance};
  const groups = [
    [
      ["College service", "Result"],
      [
        ["On time by reporting time", t.onTimePct == null ? "—" : t.onTimePct + "%"],
        ["Missed pickups", t.missed],
        ["Overcrowding reports", t.crowding],
        ["Mean first office response", t.responseSeconds == null ? "—" : t.responseSeconds + " s"],
        ["Emergencies answered", t.responded + " / " + t.incidents],
      ],
    ],
    [
      ["Route", "Trips", "Delayed trips"],
      report.delays.map(x => [x.route, x.trips, x.delayed]),
    ],
    [
      ["Day", "Trips", "Boarded", "Utilisation"],
      report.daily.map(x => [x.day, x.trips, x.boarded, x.utilisation == null ? "—" : x.utilisation + "%"]),
    ],
    [
      ["Trips", "Measured", "On time", "Late"],
      [[t.trips, t.measured, t.measured - (t.late || 0), t.late || 0]],
    ],
    [
      ["Route", "Towards", "Requests", "Boarded", "Missed"],
      report.routes.map((x) => [
        x.route,
        x.direction,
        x.requests,
        x.boarded,
        x.missed,
      ]),
    ],
    [
      ["Bus", "Trips", "Boarded", "Current capacity"],
      report.fleet.map((x) => [x.bus, x.trips, x.boarded, x.capacity || "—"]),
    ],
    [
      ["Issue", "Reported", "Resolved"],
      report.reports.map((x) => [x.kind, x.total, x.resolved]),
    ],
  ];
  modal(
    "Monthly report",
    `<label>Month<input type="month" value="${esc(month)}" id="report-month"></label>
    <p>Punctuality uses recorded campus arrivals with a reporting time. Delays include driver reports and late arrivals, counted once per trip. Utilisation estimates confirmed boardings against current planned capacity for trips with known capacity. Response time measures the first recorded office action on driver emergencies.</p>
    ${groups
      .map(([headers, items]) =>
        table(
          headers,
          items.map(
            (r) =>
              "<tr>" +
              r.map((v) => "<td>" + esc(v) + "</td>").join("") +
              "</tr>",
          ),
        ),
      )
      .join("")}
    <button type="button" class="dark" id="csv-export">Download CSV</button>`,
  );
  el("report-month").onchange = (e) => {
    if (e.target.value)
      monthly(e.target.value).catch((err) => toast(err.message));
  };
  el("csv-export").onclick = () => {
    const cell = (v) =>
      '"' +
      String(v)
        .replace(/^([=+@-])/, "'$1")
        .replace(/"/g, '""') +
      '"';
    const csv = groups
      .map(([header, items]) =>
        [header, ...items].map((r) => r.map(cell).join(",")).join("\r\n"),
      )
      .join("\r\n\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob(["\ufeff" + csv], { type: "text/csv" }),
    );
    a.download = "SJCE-Ride-" + month + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
}
