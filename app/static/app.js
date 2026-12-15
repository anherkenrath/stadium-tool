"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "className") node.className = value;
    else node.setAttribute(key, value);
  }
  for (const child of [].concat(children)) {
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const body = response.headers.get("content-type")?.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const error = new Error(body?.detail?.message || body?.detail || response.statusText);
    error.body = body;
    error.status = response.status;
    throw error;
  }
  return body;
}

function renderTable(table, columns, rows, rowClass = () => "", cellClass = () => "") {
  table.replaceChildren();
  const head = el("tr", {}, columns.map((c) => el("th", {}, c)));
  table.append(el("thead", {}, head));
  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr", { className: rowClass(row) }, columns.map((c) => {
      const value = row[c] ?? "";
      return el("td", { className: cellClass(row, c) }, value === "" ? "–" : value);
    }));
    body.append(tr);
  }
  table.append(body);
}

// Tabs

document.querySelectorAll(".tab").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === button));
    document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${button.dataset.tab}`));
    if (button.dataset.tab === "logs") loadLogs();
    if (button.dataset.tab === "settings") loadSettings();
  });
});

// Export

const KPI_LABELS = [
  ["sites", "Sites"],
  ["device_groups", "Dev Groups"],
  ["admin_override_r1", "Admin Override R1"],
  ["admin_override_r2", "Admin Override R2"],
  ["admin_override_r3", "Admin Override R3"],
  ["models", "Total Models"],
  ["wifi7", "WiFi 7"],
  ["wifi6", "WiFi 6/6E"],
  ["wifi5", "WiFi 5"],
];

function renderKpis(kpis) {
  $("export-kpis").replaceChildren(...KPI_LABELS.map(([key, label]) =>
    el("div", { className: "kpi" }, [
      el("div", { className: "value" }, String(kpis[key] ?? 0)),
      el("div", { className: "label" }, label),
    ])));
}

async function loadSites() {
  const select = $("export-site");
  const { sites } = await api("/api/sites");
  select.replaceChildren(...["all", "None", ...sites].map((name) =>
    el("option", { value: name }, name === "all" ? "all sites" : name === "None" ? "None" : name)));
  select.value = "all";
  await loadExport();
}

async function loadExport() {
  const site = $("export-site").value;
  const data = await api(`/api/export?site=${encodeURIComponent(site)}`);
  renderKpis(data.kpis);
  renderTable($("export-table"), data.columns, data.rows);
}

$("export-site").addEventListener("change", loadExport);
$("export-download").addEventListener("click", () => {
  const site = $("export-site").value;
  window.location.href = `/api/export.csv?site=${encodeURIComponent(site)}`;
});

// Import

let importState = { file: null, canImport: false };

function renderValidation(result) {
  const { summary, issues, rows } = result;
  $("import-summary").replaceChildren(
    el("span", {}, ["APs: ", el("strong", {}, summary.aps)]),
    el("span", { className: "error" }, `Errors: ${summary.errors}`),
    el("span", { className: "warning" }, `Warnings: ${summary.warnings}`),
  );
  $("import-issues").replaceChildren(...(issues.length
    ? issues.map((i) => el("li", { className: i.severity }, `Line ${i.line} · ${i.column || "-"}: ${i.message}`))
    : [el("li", { className: "ok" }, "All basic checks passed")]));

  const columns = rows.length ? Object.keys(rows[0].values) : [];
  const tableRows = rows.map((r) => ({ line: r.line, ...r.values, __status: r.status, __issues: r.issues }));
  renderTable(
    $("import-table"),
    ["line", ...columns],
    tableRows,
    (row) => `row-${row.__status}`,
    (row, column) => row.__issues.some((i) => i.column === column && i.severity === "error") ? "cell-error" : "",
  );
}

async function validateFile(file) {
  importState = { file, canImport: false };
  $("import-apply").disabled = true;
  $("import-result").replaceChildren();
  const form = new FormData();
  form.append("file", file);
  const result = await api("/api/import/validate", { method: "POST", body: form });
  renderValidation(result);
  importState.canImport = result.can_import;
  $("import-apply").disabled = !result.can_import;
}

function renderResult(result) {
  const mismatches = result.rf_mismatches;
  const parts = [el("p", {}, `Imported ${result.applied} APs.`)];
  if (mismatches.length) {
    parts.push(el("p", { className: "warning" }, `${mismatches.length} RF settings were not applied as specified:`));
    parts.push(el("div", { className: "table-wrap" }, [
      el("table", {}, [
        el("thead", {}, el("tr", {}, ["Line", "Serial", "Field", "Input", "Set"].map((c) => el("th", {}, c)))),
        el("tbody", {}, mismatches.map((m) => el("tr", {}, [m.line, m.serial_number, m.field, m.input, m.set]
          .map((v) => el("td", {}, String(v)))))),
      ]),
    ]));
  } else {
    parts.push(el("p", { className: "ok" }, "All RF settings match the controller."));
  }
  $("import-result").replaceChildren(...parts);
}

$("import-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) validateFile(file);
});

$("import-apply").addEventListener("click", async () => {
  if (!importState.file || !importState.canImport) return;
  if (!confirm("Import these APs into the controller?")) return;
  $("import-apply").disabled = true;
  const form = new FormData();
  form.append("file", importState.file);
  try {
    renderResult(await api("/api/import/apply", { method: "POST", body: form }));
    loadSites();
  } catch (error) {
    if (error.body?.detail?.validation) renderValidation(error.body.detail.validation);
    $("import-result").replaceChildren(el("p", { className: "error" }, error.message));
    $("import-apply").disabled = false;
  }
});

// Settings

async function loadSettings() {
  const settings = await api("/api/settings");
  const form = $("settings-form");
  form.elements.url.value = settings.url;
  form.elements.user.value = settings.user;
  form.elements.password.value = "";
  form.elements.verify_tls.checked = settings.verify_tls;
}

$("settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const payload = {
    url: form.elements.url.value,
    user: form.elements.user.value,
    password: form.elements.password.value,
    verify_tls: form.elements.verify_tls.checked,
  };
  await api("/api/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  $("settings-status").textContent = "Saved.";
});

$("settings-test").addEventListener("click", async () => {
  const result = await api("/api/settings/test", { method: "POST" });
  $("settings-status").textContent = result.message;
});

// Logs

async function loadLogs() {
  const { entries } = await api("/api/logs?lines=500");
  $("logs-output").textContent = entries.map((e) => `${e.time} ${e.level.padEnd(7)} ${e.message}`).join("\n");
}

$("logs-refresh").addEventListener("click", loadLogs);
$("logs-clear").addEventListener("click", async () => {
  await api("/api/logs/clear", { method: "POST" });
  loadLogs();
});

// Start

loadSites().catch((error) => {
  $("export-kpis").replaceChildren(el("div", { className: "error" }, `Could not load data: ${error.message}`));
});
