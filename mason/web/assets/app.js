"use strict";

const state = { csrf: "", operations: [], selected: null, task: null, view: "overview", jobsTimer: null };
const csrfHeader = () => state.csrf;
const $ = (id) => document.getElementById(id);

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = String(text);
  return node;
}

function clear(node) { node.replaceChildren(); }
function notice(message, error = false) {
  const node = $("notice");
  node.textContent = message;
  node.classList.toggle("error", error);
  node.hidden = !message;
}

function context() {
  return { database: $("database").value.trim(), project: $("project").value.trim(),
    actor: $("actor").value.trim() };
}

let previousContext;
function saveContext() {
  const value = context();
  const next = JSON.stringify(value);
  if (previousContext !== next) {
    state.task = state.selected = null;
    for (const id of ["review-list", "review-detail", "operation-detail", "job-list", "projects"]) clear($(id));
    window.dispatchEvent(new Event("mason-context"));
    previousContext = next;
  }
  sessionStorage.setItem("mason-web-context", next);
}

function loadContext() {
  try {
    const value = JSON.parse(sessionStorage.getItem("mason-web-context") || "{}");
    for (const key of ["database", "project", "actor"]) {
      if (typeof value[key] === "string") $(key).value = value[key];
    }
  } catch (_) { /* An invalid local browser preference is disposable. */ }
}

async function api(path, options = {}) {
  const before = JSON.stringify(context());
  const headers = { "X-Mason-CSRF": state.csrf };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method: options.body === undefined ? "GET" : "POST",
    headers, body: options.body === undefined ? undefined : JSON.stringify(options.body),
    cache: "no-store", credentials: "same-origin" });
  const payload = await response.json();
  if (before !== JSON.stringify(context())) throw new Error("El contexto cambió. Actualiza la vista.");
  if (!response.ok || !payload.ok) {
    const problem = payload.error || {};
    throw new Error(`${problem.code || response.status}: ${problem.message || "Operación fallida"}`);
  }
  return payload;
}

function query(path, values) {
  const url = new URL(path, location.origin);
  for (const [name, value] of Object.entries(values)) if (value !== null && value !== "") url.searchParams.set(name, value);
  return `${url.pathname}${url.search}`;
}

function show(view) {
  state.view = view;
  for (const node of document.querySelectorAll(".view")) node.hidden = node.id !== `view-${view}`;
  for (const node of document.querySelectorAll("[data-view]")) {
    if (node.dataset.view === view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  if (view === "jobs") refreshJobs();
  if (view === "operations") renderOperations();
  if (view === "review") loadReview();
  $("content").focus();
}

function report(error) { notice(error instanceof Error ? error.message : String(error), true); }

async function loadProjects() {
  saveContext();
  const box = $("projects");
  clear(box);
  try {
    const data = await api(query("/api/overview", context()));
    if (!data.projects.length) box.append(element("p", "quiet", data.note || "No hay proyectos visibles."));
    for (const row of data.projects) {
      const card = element("button", "project-card");
      card.type = "button";
      card.append(element("strong", "", row.project.project_id || "Proyecto"),
        element("small", "", `Roles locales: ${(row.roles || []).join(", ")}`));
      card.addEventListener("click", () => { $("project").value = row.project.project_id; saveContext(); show("review"); });
      box.append(card);
    }
  } catch (error) { report(error); }
}

async function loadReview() {
  const box = $("review-list");
  clear(box);
  const values = { ...context(), state: $("review-state").value };
  if (!values.database || !values.project || !values.actor) {
    box.append(element("p", "quiet", "Indica base, proyecto y actor en Inicio.")); return;
  }
  try {
    const data = await api(query("/api/review", values));
    if (!data.tasks.length) box.append(element("p", "quiet", "No hay tareas visibles en este estado."));
    for (const task of data.tasks) {
      const button = element("button", "list-item");
      button.type = "button";
      button.append(element("strong", "", `${task.target_type}: ${task.target_id}`),
        element("small", "", `${task.state} · ${task.task_id}`),
        element("span", "", task.reason || "Sin motivo visible"));
      button.addEventListener("click", () => loadTask(task.task_id));
      box.append(button);
    }
  } catch (error) { report(error); }
}

function dataSection(parent, label, value) {
  const section = element("section", "data-section");
  section.append(element("h3", "", label));
  const pre = element("pre", "json-view");
  pre.textContent = JSON.stringify(value, null, 2);
  section.append(pre);
  parent.append(section);
}

async function loadTask(taskId, purpose = "") {
  const box = $("review-detail");
  clear(box);
  box.append(element("p", "quiet", "Cargando detalle…"));
  try {
    const data = await api(query(`/api/review/${encodeURIComponent(taskId)}`, { ...context(), purpose }));
    state.task = data.detail;
    clear(box);
    box.append(element("h2", "", `Tarea ${taskId}`));
    const status = element("p", "quiet", `Estado: ${data.detail.state} · Vigente: ${data.detail.freshness?.fresh ? "sí" : "no"}`);
    box.append(status);
    const purposeLabel = element("label", "", "Finalidad explícita para contenido protegido");
    const select = element("select");
    for (const [value, text] of [["", "Ocultar contenido"], ["induction", "Inducción"],
      ["evaluation", "Evaluación"], ["training", "Entrenamiento"]]) {
      const option = element("option", "", text); option.value = value; select.append(option);
    }
    select.value = purpose;
    select.addEventListener("change", () => loadTask(taskId, select.value));
    purposeLabel.append(select);
    box.append(purposeLabel);
    for (const [label, key] of [["Tarea y motivo", "task"], ["Política", "policy"],
      ["Autoría", "authorship"], ["Vigencia y diagnósticos", "freshness"],
      ["Objetivo", "target"], ["Evidencia", "evidence"], ["Disenso y casos", "cases"],
      ["Aportaciones", "statements"], ["Conflictos", "conflict"],
      ["Diferencias", "differences"], ["Decisiones anteriores", "review_decisions"],
      ["Eventos", "events"]]) dataSection(box, label, data.detail[key]);
    const action = element("button", "primary", "Abrir comandos de revisión");
    action.type = "button";
    action.addEventListener("click", () => {
      show("operations");
      $("operation-search").value = "constitution review";
      renderOperations();
    });
    box.append(action);
  } catch (error) { clear(box); report(error); box.append(element("p", "quiet", "No se pudo abrir el detalle.")); }
}

function renderOperations() {
  const box = $("operation-list");
  clear(box);
  const search = $("operation-search").value.trim().toLocaleLowerCase();
  const domain = $("operation-domain").value;
  const kind = $("operation-kind").value;
  const filtered = state.operations.filter((op) => (!kind || op.kind === kind) &&
    (!domain || op.domain === domain) && (!search || `${op.id} ${op.label} ${op.domain} ${op.description || ""}`.toLocaleLowerCase().includes(search)));
  box.append(element("p", "quiet", `${filtered.length} operaciones`));
  for (const op of filtered.slice(0, 250)) {
    const button = element("button", "list-item");
    button.type = "button";
    button.append(element("strong", "", op.label), element("small", "", `${op.kind} · ${op.domain}${op.available ? "" : " · pendiente"}`));
    button.addEventListener("click", () => { state.selected = op; renderOperationDetail(); });
    box.append(button);
  }
  if (filtered.length > 250) box.append(element("p", "quiet", "Afina la búsqueda para ver más resultados."));
}

function addField(form, parameter) {
  const label = element("label", "", `${parameter.name}${parameter.required ? " *" : ""}`);
  const input = parameter.multiple ? element("textarea") : element("input");
  input.dataset.name = parameter.name;
  input.dataset.multiple = parameter.multiple ? "true" : "false";
  input.dataset.flag = parameter.is_flag ? "true" : "false";
  if (parameter.is_flag) { input.type = "checkbox"; input.checked = Boolean(parameter.default); }
  else { input.type = "text"; input.autocomplete = "off"; input.placeholder = parameter.multiple ? "Un valor por línea" : (parameter.default == null ? "" : String(parameter.default)); }
  if (["database", "project", "actor"].includes(parameter.name)) input.value = context()[parameter.name];
  label.append(input);
  if (parameter.help) label.append(element("small", "quiet", parameter.help));
  form.append(label);
}

function renderOperationDetail() {
  const box = $("operation-detail");
  clear(box);
  const op = state.selected;
  if (!op) return;
  box.append(element("p", "eyebrow", `${op.kind} · ${op.domain}`), element("h2", "", op.label));
  if (op.description) box.append(element("p", "", op.description));
  if (!op.available) { box.append(element("p", "warning", op.unavailable_reason || "No disponible")); return; }
  const form = element("form", "operation-form");
  form.noValidate = true;
  if (op.kind === "cli") for (const parameter of op.params) addField(form, parameter);
  else {
    const names = op.params.map((p) => `${p.name}${p.required ? " *" : ""}${p.annotation ? `: ${p.annotation}` : ""}`);
    form.append(element("p", "quiet", `Parámetros: ${names.join(" · ") || "ninguno"}`));
    const label = element("label", "", "Parámetros JSON");
    const editor = element("textarea", "json-editor"); editor.id = "operation-json";
    editor.spellcheck = false; editor.value = "{}"; label.append(editor); form.append(label);
  }
  const confirm = element("label", "confirm-line", "Confirmo que quiero ejecutar esta operación local");
  const check = element("input"); check.type = "checkbox"; check.id = "operation-confirm";
  confirm.prepend(check); form.append(confirm);
  const submit = element("button", "primary", "Ejecutar operación"); submit.type = "submit";
  form.append(submit);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!check.checked) { notice("Confirma explícitamente la ejecución.", true); return; }
    try {
      let params;
      if (op.kind === "cli") {
        params = {};
        for (const input of form.querySelectorAll("[data-name]")) {
          const name = input.dataset.name;
          if (input.dataset.flag === "true") { params[name] = input.checked; continue; }
          const value = input.value.trim();
          if (value) params[name] = input.dataset.multiple === "true" ? value.split("\n").map((s) => s.trim()).filter(Boolean) : value;
        }
      } else params = JSON.parse($("operation-json").value);
      if (params === null || Array.isArray(params) || typeof params !== "object") throw new Error("Los parámetros deben ser un objeto JSON.");
      const data = await api("/api/jobs", { body: { operation: op.id, params, ...context(), confirmed: true } });
      notice(`Trabajo ${data.job.job_id} iniciado.`);
      show("jobs");
    } catch (error) { report(error); }
  });
  box.append(form);
}

async function refreshJobs() {
  const box = $("job-list");
  try {
    const data = await api("/api/jobs");
    data.jobs = data.jobs.filter(job => Object.entries(context()).every(([k,v]) => job.context[k] === v));
    clear(box);
    if (!data.jobs.length) box.append(element("p", "quiet", "No hay trabajos en este proceso."));
    for (const job of data.jobs) {
      const card = element("article", "card job-card");
      card.append(element("h2", "", job.operation), element("p", "quiet", `Estado: ${job.status} · Código: ${job.exit_code ?? "—"}`));
      const output = element("pre", "job-output"); output.textContent = job.output || "Sin salida todavía."; card.append(output);
      if (job.truncated) card.append(element("p", "warning", "Salida truncada. Consulta el RunStore del dominio."));
      if (job.status === "running") {
        const cancel = element("button", "danger", "Cancelar trabajo"); cancel.type = "button";
        cancel.addEventListener("click", async () => {
          try { await api(`/api/jobs/${encodeURIComponent(job.job_id)}/cancel`, { body: {} }); refreshJobs(); }
          catch (error) { report(error); }
        }); card.append(cancel);
      }
      box.append(card);
    }
  } catch (error) { report(error); }
}

async function start() {
  loadContext();
  previousContext = JSON.stringify(context());
  for (const node of document.querySelectorAll("[data-view]")) node.addEventListener("click", () => show(node.dataset.view));
  for (const node of document.querySelectorAll("[data-go]")) node.addEventListener("click", () => show(node.dataset.go));
  for (const key of ["database", "project", "actor"]) $(key).addEventListener("change", saveContext);
  $("load-projects").addEventListener("click", loadProjects);
  $("load-review").addEventListener("click", loadReview);
  $("review-state").addEventListener("change", loadReview);
  $("refresh-jobs").addEventListener("click", refreshJobs);
  for (const key of ["operation-search", "operation-domain", "operation-kind"]) $(key).addEventListener("input", renderOperations);
  try {
    const response = await fetch("/api/session", { cache: "no-store", credentials: "same-origin" });
    const session = await response.json();
    if (!response.ok || !session.ok) throw new Error("No se pudo abrir la sesión local.");
    state.csrf = session.csrf;
    window.dispatchEvent(new Event("mason-ready"));
    $("workspace-root").textContent = `Raíz: ${session.root}`;
    const catalog = await api("/api/catalog");
    state.operations = catalog.operations;
    const domains = [...new Set(state.operations.map((op) => op.domain))].sort();
    for (const domain of domains) { const option = element("option", "", domain); option.value = domain; $("operation-domain").append(option); }
    $("connection-dot").classList.add("online");
    $("connection-label").textContent = "Servidor local activo";
    renderOperations();
    state.jobsTimer = setInterval(() => { if (state.view === "jobs") refreshJobs(); }, 2500);
  } catch (error) { $("connection-label").textContent = "Sin conexión"; report(error); }
}

document.addEventListener("DOMContentLoaded", start);
