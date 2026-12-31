/* Conversation view and composer adapted from Lingo Playground.
MIT License

Copyright (c) 2025-2026 Grupo de Inteligencia Artificial (GIA-UH)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/

"use strict";
(() => {
const elements = { conversation: $("conversation"), input: $("chat-input"), composer: $("composer") };
const state = { session: null, turn: 0, busy: false, streamingMessage: null, epoch: 0 };
function scrollToLatest() {
  elements.conversation.scrollTop = elements.conversation.scrollHeight;
}
function createMessage(role, content, streaming = false) {
  const wrapper = document.createElement("article");
  wrapper.className = `message ${role}${streaming ? " streaming" : ""}`;
  const card = document.createElement("div");
  card.className = "message-card";
  const label = document.createElement("p");
  label.className = "message-label";
  label.textContent = role === "user" ? "Tú" : "Modelo";
  const text = document.createElement("p");
  text.className = "message-content";
  text.textContent = content;
  card.append(label, text);
  wrapper.append(card);
  elements.conversation.append(wrapper);
  scrollToLatest();
  return { wrapper, card, text };
}

function ensureStreamingMessage() {
  if (!state.streamingMessage) {
    state.streamingMessage = createMessage("assistant", "", true);
  }
  return state.streamingMessage;
}

function resizeInput() {
  elements.input.style.height = "auto";
  elements.input.style.height = `${Math.min(elements.input.scrollHeight, 180)}px`;
}

function usingApi() {
  return $("chat-engine").value.startsWith("api:");
}

function controls() {
  $("chat-stop").disabled = !state.busy || !state.session;
  $("chat-send").disabled = state.busy || !elements.input.value.trim() ||
    (usingApi() && !$("chat-consent").checked);
  $("chat-engine").disabled = $("chat-model").disabled = state.busy || !!state.session;
  $("chat-path").hidden = $("chat-engine").value !== "local";
  $("chat-api").hidden = !usingApi();
  $("chat-consent").disabled = state.busy || !!state.session;
  $("chat-reset").disabled = state.busy;
}

function reset() {
  const key = state.session;
  state.epoch++;
  state.session = state.streamingMessage = null;
  state.turn = 0;
  $("chat-consent").checked = false;
  state.busy = false;
  if (key) closeSession(key);
  elements.input.value = "";
  clear(elements.conversation);
  const {project, actor} = context();
  $("chat-context").textContent = project || actor ?
    [project || "Falta proyecto", actor || "Falta actor", "Versión activa del proyecto"].join(" · ") :
    "Sin constitución. Elige un proyecto y un actor en Inicio para usar la versión activa.";
  $("chat-status").textContent = "Mason descarta el historial local al cerrar o reiniciar la sesión.";
  $("chat-rules").textContent = "Se comprobarán al enviar.";
  controls();
}

function closeSession(key) {
  fetch("/api/chat/close", {method: "POST", keepalive: true,
    headers: {"X-Mason-CSRF": csrfHeader(), "Content-Type":"application/json"},
    body: JSON.stringify({session_id:key})}).catch(report);
}

async function sendMessage(event) {
  event.preventDefault();
  const content = elements.input.value.trim();
  if (!content || state.busy) return;
  const engine = $("chat-engine").value;
  const allow_api = usingApi() && $("chat-consent").checked;
  if (usingApi() && !allow_api) return notice("Confirma el envío a la API.", true);
  const model = usingApi() ? engine : engine === "demo" ? ":demo" : $("chat-model").value.trim();
  if (!model) return notice("Indica un directorio o elige la simulación.", true);
  const epoch = state.epoch;
  let completed = false;
  state.busy = true;
  controls();
  notice("");
  createMessage("user", content);
  elements.input.value = "";
  resizeInput();
  $("chat-status").textContent = "Preparando respuesta…";
  try {
    const response = await fetch("/api/chat", {method:"POST",
      headers: {"X-Mason-CSRF": csrfHeader(), "Content-Type":"application/json"},
      body: JSON.stringify({...context(), model, allow_api, session_id:state.session, turn:state.turn + 1, content})});
    if (!response.ok) throw new Error((await response.json()).error.message);
    const stream = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = "";
    for (;;) {
      const {value, done} = await stream.read();
      if (done) break;
      const lines = (pending + value).split("\n");
      pending = lines.pop();
      for (const line of lines) {
        const e = JSON.parse(line);
        if (epoch !== state.epoch) {
          if (e.session_id) closeSession(e.session_id);
          return;
        }
        if (e.type === "turn_started") {
          state.session = e.session_id;
          controls();
          $("chat-rules").textContent = e.release ?
            [e.release, e.digest, e.profile, ...e.rules, ...e.relations, ...e.omitted].join(" · ") : "Sin constitución.";
          $("chat-status").textContent = "Generando…";
        } else if (e.type === "token") {
          ensureStreamingMessage().text.textContent += e.text;
          scrollToLatest();
        } else if (e.type === "turn_completed") {
          const view = ensureStreamingMessage();
          view.text.textContent = e.message.content;
          view.wrapper.classList.remove("streaming");
          state.streamingMessage = null;
          completed = true;
          state.turn++;
          $("chat-status").textContent = e.usage ?
            "Turno " + state.turn + " · " + e.usage.total_tokens + " tokens" : (engine === "demo" ? "Simulación · turno " : "Turno ") + state.turn;
          scrollToLatest();
        } else throw new Error(e.message);
      }
    }
    if (!completed) throw new Error("Respuesta incompleta.");
  } catch (error) {
    if (epoch === state.epoch) {
      reset();
      elements.input.value = content;
      report(error);
    }
  } finally {
    if (epoch === state.epoch) {
      state.busy = false;
      controls();
      elements.input.focus();
    }
  }
}
elements.composer.addEventListener("submit", sendMessage);
elements.input.addEventListener("input", () => { resizeInput(); controls(); });
elements.input.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    elements.composer.requestSubmit();
  }
});
$("chat-stop").addEventListener("click", reset);
$("chat-reset").addEventListener("click", reset);
$("chat-consent").addEventListener("change", controls);
$("chat-engine").addEventListener("change", () => {
  $("chat-consent").checked = false;
  $("chat-destination").textContent = $("chat-engine").selectedOptions[0].dataset.destination || "";
  controls();
});
window.addEventListener("mason-ready", async () => {
  try {
    const {profiles} = await api("/api/chat/profiles");
    for (const profile of profiles) {
      const option = new Option("API · " + profile.name, "api:" + profile.name);
      option.dataset.destination = profile.model + " · " + profile.destination;
      $("chat-engine").append(option);
    }
    if (!profiles.length) {
      const option = new Option("API sin configurar");
      option.disabled = true;
      $("chat-engine").append(option);
    }
  } catch (error) { report(error); }
});
window.addEventListener("mason-context", reset);
window.addEventListener("pagehide", reset);
reset();
})();
