const STORAGE_MODE_KEY = "sm_card_mode";
const STORAGE_HIGHLIGHT_KEY = "sm_highlight_known";

const statusDot = document.getElementById("status-dot");
const statusText = document.getElementById("status-text");
const refreshBtn = document.getElementById("refresh-status-btn");
const modeButtons = document.querySelectorAll("[data-default-mode]");
const highlightToggle = document.getElementById("highlight-known-toggle");

function syncModeUI(mode) {
  const normalized = mode === "monolingue" ? "monolingue" : "shangrila";
  modeButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.defaultMode === normalized);
  });
}

function loadPreferences() {
  chrome.storage.local.get([STORAGE_MODE_KEY, STORAGE_HIGHLIGHT_KEY], (res) => {
    const mode = res && res[STORAGE_MODE_KEY] === "monolingue" ? "monolingue" : "shangrila";
    syncModeUI(mode);
    if (highlightToggle) {
      highlightToggle.checked = Boolean(res && res[STORAGE_HIGHLIGHT_KEY]);
    }
  });
}

function checkConnection() {
  statusDot.className = "dot";
  statusText.textContent = "Verificando...";
  chrome.runtime.sendMessage({ type: "SM_HEALTH" }, (res) => {
    if (chrome.runtime.lastError || !res || !res.online) {
      statusDot.className = "dot offline";
      statusText.textContent = "Offline (abra o app)";
      return;
    }
    statusDot.className = "dot online";
    statusText.textContent = "Online (conectado)";
  });
}

modeButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset.defaultMode === "monolingue" ? "monolingue" : "shangrila";
    chrome.storage.local.set({ [STORAGE_MODE_KEY]: mode }, () => {
      syncModeUI(mode);
    });
  });
});

if (highlightToggle) {
  highlightToggle.addEventListener("change", () => {
    chrome.storage.local.set({ [STORAGE_HIGHLIGHT_KEY]: Boolean(highlightToggle.checked) });
  });
}

refreshBtn.addEventListener("click", checkConnection);

loadPreferences();
checkConnection();
