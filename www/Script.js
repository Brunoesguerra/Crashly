import { Motion } from "./motionBridge.js";

const firebaseConfig = {
  apiKey: "AIzaSyDGQ4Gz3nObEVDtgF-lXVpRxC7hWDb3Qq0",
  authDomain: "crashly-ff7a1.firebaseapp.com",
  projectId: "crashly-ff7a1",
  storageBucket: "crashly-ff7a1.firebasestorage.app",
  messagingSenderId: "240355263846",
  appId: "1:240355263846:web:653a98cd301f36a66634a7",
  measurementId: "G-8GLE5ZW22H"
};

const BACKEND_OVERRIDE =
  window.__PROTOHK_BACKEND__
  || localStorage.getItem("protohk_backend")
  || "";
let backendBasePromise = null;

const input = document.getElementById("message-input");
const sendButton = document.getElementById("send-btn");
const chatThread = document.getElementById("chat-thread");
const emergencyButton = document.getElementById("emergency-btn");
const attachButton = document.getElementById("attach-btn");

let currentToken = null;
let auth = null;
let onAuthStateChangedFn = null;
let initializeAppFn = null;
let getAuthFn = null;
let firebaseReady = false;
let authInitialized = false;
let motionStarted = false;
let lastImpactTime = 0;
let impactCount = 0;
let alertaCooldown = false;
let countdownInterval = null;
let cooldownReleaseTimer = null;
let autoReportTimer = null;
let currentEmergencyId = null;
let currentImpact = 0;
let emergencyFlowActive = false;
let manualResponseReceived = false;
let uiBound = false;

const storedToken = localStorage.getItem("protohk_token");
if (storedToken && !storedToken.startsWith("demo-")) {
  currentToken = storedToken;
} else if (storedToken && storedToken.startsWith("demo-")) {
  localStorage.removeItem("protohk_token");
  localStorage.removeItem("protohk_uid");
}

async function loadFirebaseAuth() {
  try {
    const appModule = await import("https://www.gstatic.com/firebasejs/12.12.0/firebase-app.js");
    const authModule = await import("https://www.gstatic.com/firebasejs/12.12.0/firebase-auth.js");
    initializeAppFn = appModule.initializeApp;
    getAuthFn = authModule.getAuth;
    onAuthStateChangedFn = authModule.onAuthStateChanged;
    const app = initializeAppFn(firebaseConfig);
    auth = getAuthFn(app);
    firebaseReady = true;
  } catch (error) {
    console.warn("Firebase no disponible, usando token local.", error);
    firebaseReady = false;
    auth = null;
    onAuthStateChangedFn = null;
  }
}

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function getTime() {
  return new Date().toLocaleTimeString("es-MX", {
    hour: "2-digit",
    minute: "2-digit"
  });
}

function scrollChatToBottom() {
  chatThread.scrollTop = chatThread.scrollHeight;
}

async function refreshToken() {
  if (firebaseReady && auth?.currentUser) {
    const user = auth.currentUser;
    if (user) {
      try {
        currentToken = await user.getIdToken(false);
        localStorage.setItem("protohk_token", currentToken);
        return currentToken;
      } catch (e) {
        console.warn("Firebase getIdToken falló, usando token local:", e.message);
      }
    }
  }
  const fallbackToken = localStorage.getItem("protohk_token");
  if (fallbackToken && !fallbackToken.startsWith("demo-")) {
    currentToken = fallbackToken;
    return fallbackToken;
  }
  currentToken = "dev-local";
  return "dev-local";
}

async function ensureToken() {
  const token = await refreshToken();
  return token;
}

function appendUserMessage(text) {
  const article = document.createElement("article");
  article.className = "message user";
  article.innerHTML = `
    <p>${escapeHtml(text)}</p>
    <div class="meta-line"><span>${getTime()}</span><span>Enviado</span></div>
  `;
  chatThread.appendChild(article);
  scrollChatToBottom();
}

function appendBotMessage(text) {
  const article = document.createElement("article");
  article.className = "message bot";
  article.innerHTML = `
    <strong>Crashly</strong>
    <p>${escapeHtml(text)}</p>
    <div class="meta-line"><span>${getTime()}</span></div>
  `;
  chatThread.appendChild(article);
  scrollChatToBottom();
}

function appendTyping() {
  const article = document.createElement("article");
  article.className = "message bot";
  article.id = "typing-indicator";
  article.innerHTML = `
    <strong>Crashly</strong>
    <p>...</p>
  `;
  chatThread.appendChild(article);
  scrollChatToBottom();
}

function removeTyping() {
  const typing = document.getElementById("typing-indicator");
  if (typing) typing.remove();
}

async function readResponseError(response) {
  const contentType = response.headers.get("content-type") || "";
  try {
    if (contentType.includes("application/json")) {
      const data = await response.json();
      return data.detail || data.error || data.mensaje || `Error ${response.status}`;
    }
    const text = await response.text();
    return text || `Error ${response.status}`;
  } catch {
    return `Error ${response.status}`;
  }
}

function getBackendCandidates() {
  if (BACKEND_OVERRIDE) {
    return [BACKEND_OVERRIDE.replace(/\/+$/, "")];
  }

  const platform = window.Capacitor?.getPlatform?.() || "web";
  const candidates = [];
  const add = (value) => {
    if (!value) return;
    const normalized = String(value).replace(/\/+$/, "");
    if (!candidates.includes(normalized)) {
      candidates.push(normalized);
    }
  };

  if (window.location.protocol.startsWith("http")) {
    add(window.location.origin);
  }

  if (platform === "android") {
    add("http://10.0.2.2:8000");
  }

  add("http://127.0.0.1:8000");
  add("http://localhost:8000");
  return candidates;
}

async function probeBackend(baseUrl) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 1500);

  try {
    const response = await fetch(`${baseUrl}/`, {
      method: "GET",
      signal: controller.signal
    });
    if (!response.ok) return false;

    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) return false;

    const data = await response.json().catch(() => null);
    return Boolean(data && data.status === "Proto HK activo");
  } catch {
    return false;
  } finally {
    clearTimeout(timeoutId);
  }
}

async function resolveBackendBase() {
  if (!backendBasePromise) {
    backendBasePromise = (async () => {
      const candidates = getBackendCandidates();
      for (const candidate of candidates) {
        if (await probeBackend(candidate)) {
          return candidate;
        }
      }
      throw new Error(
        "No se encontro el backend de Proto HK. Si usas Android emulador, prueba con 10.0.2.2:8000. Si usas un celular real, guarda la IP del backend en localStorage.protohk_backend."
      );
    })();
  }

  return backendBasePromise;
}

async function apiFetch(path, options = {}) {
  try {
    const baseUrl = await resolveBackendBase();
    return await fetch(`${baseUrl}${path}`, options);
  } catch (error) {
    throw new Error(error?.message || "No se pudo conectar con el backend de Proto HK.");
  }
}

function appendImagePreview(file) {
  const article = document.createElement("article");
  article.className = "message user";
  const previewUrl = URL.createObjectURL(file);
  article.innerHTML = `
    <p>Foto enviada</p>
    <img src="${previewUrl}" alt="Foto adjunta" style="width:100%;max-width:320px;border-radius:16px;display:block;margin-top:10px;">
    <div class="meta-line"><span>${getTime()}</span><span>Enviado</span></div>
  `;
  chatThread.appendChild(article);
  scrollChatToBottom();
  setTimeout(() => URL.revokeObjectURL(previewUrl), 15000);
}

function appendCardMessage(title, lines = [], actions = []) {
  const article = document.createElement("article");
  article.className = "message bot";
  const linesHtml = lines.map((line) => `<p>${escapeHtml(line)}</p>`).join("");
  const actionsHtml = actions.length
    ? `<div class="card-actions">${actions.map((action) => `<button type="button" data-action="${escapeHtml(action.id)}">${escapeHtml(action.label)}</button>`).join("")}</div>`
    : "";
  article.innerHTML = `
    <strong>${escapeHtml(title)}</strong>
    ${linesHtml}
    ${actionsHtml}
    <div class="meta-line"><span>${getTime()}</span></div>
  `;
  chatThread.appendChild(article);
  scrollChatToBottom();
  return article;
}

function formatearMoneda(valor) {
  return new Intl.NumberFormat("es-MX", {
    style: "currency",
    currency: "MXN",
    maximumFractionDigits: 0
  }).format(Number(valor || 0));
}

function cancelarAutoReporte() {
  if (autoReportTimer) {
    clearTimeout(autoReportTimer);
    autoReportTimer = null;
  }
}

function resetCooldownAfterWindow() {
  if (cooldownReleaseTimer) {
    clearTimeout(cooldownReleaseTimer);
  }
  cooldownReleaseTimer = setTimeout(() => {
    alertaCooldown = false;
    cooldownReleaseTimer = null;
  }, 60000);
}

function cerrarModal() {
  const modal = document.getElementById("emergency-modal");
  modal.classList.add("hidden");
  if (countdownInterval) {
    clearInterval(countdownInterval);
    countdownInterval = null;
  }
}

function confirmarEstoyBien() {
  manualResponseReceived = true;
  emergencyFlowActive = false;
  cancelarAutoReporte();
  cerrarModal();
  appendBotMessage("Entendido. Cerramos la alerta por ahora.");
}

function mostrarModalEmergencia(tiempo = 60) {
  const modal = document.getElementById("emergency-modal");
  const countdown = document.getElementById("countdown");
  countdown.textContent = String(tiempo);
  modal.classList.remove("hidden");

  if (countdownInterval) {
    clearInterval(countdownInterval);
  }

  countdownInterval = setInterval(() => {
    tiempo -= 1;
    countdown.textContent = String(tiempo);
    if (tiempo <= 0) {
      clearInterval(countdownInterval);
      countdownInterval = null;
      enviarAyudaCompleta();
    }
  }, 1000);
}

function activarAlertaEmergencia(origen = "sensor") {
  if (alertaCooldown) return;

  alertaCooldown = true;
  emergencyFlowActive = true;
  manualResponseReceived = false;
  impactCount = 0;
  lastImpactTime = 0;

  mostrarModalEmergencia(60);
  resetCooldownAfterWindow();

  appendBotMessage(
    origen === "sensor"
      ? "Posible choque detectado. Tienes 60 segundos para confirmar si estás bien."
      : "Se activó el protocolo de emergencia manual. Confirmando tu ubicación."
  );
}

async function enviarMensajeAutomático() {
  try {
    const token = await ensureToken();
    const autoMessage = `ALERTA AUTOMATICA: Se detecto un posible choque. Ubicacion: ${window.__protohkLocationText || "no disponible"}. Iniciando protocolo de emergencia.`;
    const formData = new FormData();
    formData.append("Body", autoMessage);

    const response = await apiFetch("/chat", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`
      },
      body: formData
    });

    const data = await response.json();
    appendBotMessage(data.respuesta || "Estamos procesando tu alerta automática.");
  } catch (error) {
    console.error(error);
    appendBotMessage("No se pudo enviar el mensaje automático al asistente.");
  }
}

function mostrarAjustador(data) {
  appendCardMessage("🔧 Ajustador asignado", [
    `Nombre: ${data?.ajustador?.nombre || "No disponible"}`,
    `Teléfono: ${data?.ajustador?.telefono || "No disponible"}`,
    `ETA estimado: ${data?.ajustador?.eta_minutos ?? "?"} minutos`,
  ]);
}

function mostrarCotizacion(data) {
  const article = document.createElement("article");
  article.className = "message bot report-card";
  article.innerHTML = `
    <strong>📋 Reporte Generado</strong>
    <p>Número de reporte: <b>${escapeHtml(data.numero_reporte || "")}</b></p>
    <p>Cotización estimada: <b>${formatearMoneda(data.cotizacion_estimada)}</b></p>
    <div class="card-actions">
      <button type="button" data-action="pdf">Descargar PDF</button>
      <button type="button" data-action="details">Ver detalles</button>
    </div>
    <div class="meta-line"><span>${getTime()}</span></div>
  `;

  article.querySelector('[data-action="pdf"]').addEventListener("click", async () => {
    const emergencyId = data.emergencia_id || currentEmergencyId;
    if (!emergencyId) return;
    try {
      const token = await ensureToken();
      const response = await apiFetch(`/reporte/${emergencyId}/pdf`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
      console.error(error);
      appendBotMessage("No se pudo descargar el PDF del reporte.");
    }
  });

  article.querySelector('[data-action="details"]').addEventListener("click", async () => {
    const emergencyId = data.emergencia_id || currentEmergencyId;
    if (!emergencyId) return;
    try {
      const token = await ensureToken();
      const response = await apiFetch(`/reporte/${emergencyId}`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      const details = await response.json();
      appendCardMessage("Detalles del reporte", [
        `Reporte: ${details?.reporte?.numero_reporte || data.numero_reporte}`,
        `Estado: ${details?.reporte?.estado || "en_proceso"}`,
        `Ajustador: ${details?.ajustador?.nombre || "No disponible"}`,
      ]);
    } catch (error) {
      console.error(error);
      appendBotMessage("No se pudieron cargar los detalles del reporte.");
    }
  });

  chatThread.appendChild(article);
  scrollChatToBottom();
}

async function enviarAyudaCompleta() {
  cerrarModal();
  emergencyFlowActive = true;
  appendBotMessage("Detectamos un posible choque. Estamos obteniendo tu ubicación para activar ayuda.");

  if (!navigator.geolocation) {
    appendBotMessage("No pudimos obtener tu ubicación. Llama al 911 de inmediato.");
    return;
  }

  navigator.geolocation.getCurrentPosition(
    async (position) => {
      try {
        const lat = position.coords.latitude;
        const lng = position.coords.longitude;
        window.__protohkLocationText = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
        appendBotMessage(`Ubicacion obtenida: ${window.__protohkLocationText}. Enviando emergencia...`);

        const token = await ensureToken();
        const emergencyForm = new FormData();
        emergencyForm.append("lat", lat);
        emergencyForm.append("lng", lng);
        emergencyForm.append("g_force", String(currentImpact || 0));

        const response = await apiFetch("/emergencia", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`
          },
          body: emergencyForm
        });
        if (!response.ok) {
          throw new Error(await readResponseError(response));
        }
        const data = await response.json();
        currentEmergencyId = data.numero_emergencia;

        mostrarAjustador(data);
        appendBotMessage("Estamos enviando ayuda a tu ubicación.");
        appendBotMessage(`Contacto notificado: ${data.contacto_notificado ? "sí" : "no"}.`);

        await enviarMensajeAutomático();

        cancelarAutoReporte();
        autoReportTimer = setTimeout(() => {
          if (!manualResponseReceived && currentEmergencyId) {
            generarReporteAutomatico();
          }
        }, 60000);
      } catch (error) {
        console.error(error);
        appendBotMessage("No se pudo activar la emergencia. Llama al 911 de inmediato.");
      }
    },
    () => {
      appendBotMessage("No pudimos obtener tu ubicación. Por favor llama al 911.");
    }
  );
}

async function generarReporteAutomatico() {
  if (!currentEmergencyId) return;

  try {
    const token = await ensureToken();
    const descripcion = "Reporte automático generado tras detección de choque sin respuesta del usuario.";
    const formData = new FormData();
    formData.append("emergencia_id", String(currentEmergencyId));
    formData.append("descripcion", descripcion);

    const response = await apiFetch("/reporte-emergencia", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`
      },
      body: formData
    });
    if (!response.ok) {
      throw new Error(await readResponseError(response));
    }
    const data = await response.json();
    mostrarCotizacion(data);
  } catch (error) {
    console.error(error);
    appendBotMessage("No se pudo generar el reporte automático.");
  }
}

async function callGemini(userText) {
  const token = await ensureToken();
  const formData = new FormData();
  formData.append("Body", userText);

  const res = await apiFetch("/chat", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
    body: formData
  });

  if (!res.ok) {
    const errData = await res.json().catch(() => ({}));
    throw new Error(errData?.detail || `Error ${res.status}`);
  }

  const data = await res.json();
  return data.respuesta;
}

async function sendMessage() {
  const text = input.value.trim();
  if (!text) return;

  manualResponseReceived = true;
  cancelarAutoReporte();

  input.value = "";
  appendUserMessage(text);
  appendTyping();

  try {
    const reply = await callGemini(text);
    removeTyping();
    appendBotMessage(reply);
  } catch (error) {
    removeTyping();
    const detail = error?.message || "";
    appendBotMessage(`No se pudo obtener respuesta: ${detail || "intenta de nuevo."}`);
    console.error(error);
  }
}

async function subirFoto(file) {
  try {
    manualResponseReceived = true;
    cancelarAutoReporte();
    appendImagePreview(file);

    const token = await ensureToken();
    const formData = new FormData();
    formData.append("archivo", file);

    const response = await apiFetch("/foto", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`
      },
      body: formData
    });
    if (!response.ok) {
      throw new Error(await readResponseError(response));
    }
    const data = await response.json();
    appendBotMessage(`Foto recibida y vinculada al siniestro: ${data.filename}`);
  } catch (error) {
    console.error(error);
    appendBotMessage("No se pudo subir la foto.");
  }
}

function abrirSelectorFotos() {
  const inputFile = document.createElement("input");
  inputFile.type = "file";
  inputFile.accept = "image/*";
  inputFile.style.display = "none";
  document.body.appendChild(inputFile);
  inputFile.addEventListener("change", () => {
    const file = inputFile.files && inputFile.files[0];
    if (file) {
      subirFoto(file);
    }
    inputFile.remove();
  });
  inputFile.click();
}

function onAcceleration({ x = 0, y = 0, z = 0 }) {
  if (alertaCooldown) return;

  const magnitude = Math.sqrt((x * x) + (y * y) + (z * z));
  const impact = Math.abs(magnitude - 9.8);
  currentImpact = Math.max(currentImpact, impact);

  const now = Date.now();
  if (impact > 15) {
    if (now - lastImpactTime <= 200) {
      impactCount += 1;
    } else {
      impactCount = 1;
    }
    lastImpactTime = now;
  } else {
    impactCount = 0;
  }

  if (impact > 20 && impactCount >= 2) {
    activarAlertaEmergencia("sensor");
  }
}

async function iniciarDeteccionChoque() {
  if (motionStarted) return;
  motionStarted = true;
  try {
    await Motion.addListener("accel", onAcceleration);
  } catch (error) {
    console.log("Modo web, sin acelerómetro");
  }
}

function activarAlertaManual() {
  activarAlertaEmergencia("manual");
}

function mostrarModalLogout() {
  document.getElementById("logout-modal").classList.remove("hidden");
}

function cerrarModalLogout() {
  document.getElementById("logout-modal").classList.add("hidden");
}

async function confirmarLogout() {
  cerrarModalLogout();
  if (firebaseReady && auth) {
    try {
      const { signOut } = await import("https://www.gstatic.com/firebasejs/12.12.0/firebase-auth.js");
      await signOut(auth);
    } catch (e) {
      console.warn("signOut error", e);
    }
  }
  localStorage.removeItem("protohk_token");
  localStorage.removeItem("protohk_uid");
  window.location.href = "Login.html";
}

function bindUiEvents() {
  if (uiBound) return;

  if (sendButton) {
    sendButton.addEventListener("click", sendMessage);
  }

  if (input) {
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        sendMessage();
      }
    });
  }

  if (attachButton) {
    attachButton.addEventListener("click", abrirSelectorFotos);
  }

  if (emergencyButton) {
    emergencyButton.addEventListener("click", activarAlertaManual);
  }

  uiBound = true;
}

async function bootstrap() {
  bindUiEvents();
  await loadFirebaseAuth();

  if (firebaseReady && onAuthStateChangedFn && auth) {
    onAuthStateChangedFn(auth, async (user) => {
      if (!user) {
        if (authInitialized) return;
        const fallbackToken = localStorage.getItem("protohk_token");
        if (!fallbackToken || fallbackToken.startsWith("demo-")) {
          localStorage.removeItem("protohk_token");
          localStorage.removeItem("protohk_uid");
          window.location.href = "Login.html";
          return;
        }
        currentToken = fallbackToken;
        authInitialized = true;
        await iniciarDeteccionChoque();
        return;
      }
      authInitialized = true;
      await refreshToken();
      await iniciarDeteccionChoque();
    });
  } else {
    const fallbackToken = localStorage.getItem("protohk_token");
    if (!fallbackToken || fallbackToken.startsWith("demo-")) {
      localStorage.removeItem("protohk_token");
      localStorage.removeItem("protohk_uid");
      window.location.href = "Login.html";
      return;
    }
    currentToken = fallbackToken;
    await iniciarDeteccionChoque();
  }

}

window.cerrarModal = cerrarModal;
window.confirmarEstoyBien = confirmarEstoyBien;
window.enviarAyuda = enviarAyudaCompleta;
window.mostrarModalLogout = mostrarModalLogout;
window.cerrarModalLogout = cerrarModalLogout;
window.confirmarLogout = confirmarLogout;

bootstrap().catch((error) => {
  console.error("Bootstrap error", error);
});
