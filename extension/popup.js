const STORAGE_MODE_KEY = "sm_card_mode";
const STORAGE_HIGHLIGHT_KEY = "sm_highlight_known";
const STORAGE_THEME_MODE_KEY = "sm_theme_mode";
const STORAGE_OVERLAY_ENABLED_KEY = "sm_cinema_overlay_enabled";
const STORAGE_OVERLAY_KNOWN_PILLS_KEY = "sm_cinema_highlight_known";
const STORAGE_DISABLED_SITES_KEY = "disabled_sites";
const STORAGE_DIRECTION_KEY = "sm_card_direction";

const statusDot = document.getElementById("status-dot");
const statusText = document.getElementById("status-text");
const refreshBtn = document.getElementById("refresh-status-btn");
const dailyGoalPill = document.getElementById("daily-goal-pill");
const themeButtons = document.querySelectorAll("[data-theme-mode]");
const modeButtons = document.querySelectorAll("[data-default-mode]");
const directionButtons = document.querySelectorAll("[data-card-direction]");
const disableSiteToggle = document.getElementById("disable-site-toggle");
const disableSiteHostEl = document.getElementById("disable-site-host");
const overlayEnabledToggle = document.getElementById("overlay-enabled-toggle");
const overlayKnownPillsToggle = document.getElementById("overlay-known-pills-toggle");
const highlightToggle = document.getElementById("highlight-known-toggle");
const xrayToggle = document.getElementById("xray-scanner-toggle");
const xraySubText = document.getElementById("xray-sub-text");
const popupLangSelect = document.getElementById("popup-lang-select");
const sendPageBtn = document.getElementById("send-page-reader-btn");
const sendPageFeedback = document.getElementById("send-page-feedback");
const quizNavEl = document.getElementById("quiz-nav");
const quizCounterEl = document.getElementById("quiz-counter");
const quizPrevBtn = document.getElementById("quiz-prev-btn");
const quizNextBtn = document.getElementById("quiz-next-btn");
const quizBodyEl = document.getElementById("quiz-body");

const darkMediaQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
let currentThemeMode = "auto";

let quizCards = [];
let quizIdx = 0;
let quizRevealed = false;

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function applyThemeMode(mode) {
  const clean = mode === "light" || mode === "dark" ? mode : "auto";
  currentThemeMode = clean;
  const effective =
    clean === "dark"
      ? "dark"
      : clean === "light"
        ? "light"
        : darkMediaQuery && darkMediaQuery.matches
          ? "dark"
          : "light";
  document.documentElement.setAttribute("data-theme", effective);
  themeButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.themeMode === clean);
  });
}

if (darkMediaQuery) {
  const onMediaChange = () => {
    if (currentThemeMode === "auto") {
      applyThemeMode("auto");
    }
  };
  if (typeof darkMediaQuery.addEventListener === "function") {
    darkMediaQuery.addEventListener("change", onMediaChange);
  } else if (typeof darkMediaQuery.addListener === "function") {
    darkMediaQuery.addListener(onMediaChange);
  }
}

function syncModeUI(mode) {
  const normalized = mode === "monolingue" ? "monolingue" : "shangrila";
  modeButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.defaultMode === normalized);
  });
}

function syncDirectionUI(dir, lang = "en") {
  const cleanDir = dir === "target_to_pt" || dir === "audio_only" ? dir : "pt_to_target";
  directionButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.cardDirection === cleanDir);
  });
  document.querySelectorAll(".popup-dir-lang").forEach((el) => {
    el.textContent = String(lang || "en").toUpperCase();
  });
}

function loadPreferences() {
  chrome.storage.local.get(
    [
      STORAGE_MODE_KEY,
      STORAGE_HIGHLIGHT_KEY,
      STORAGE_THEME_MODE_KEY,
      STORAGE_OVERLAY_ENABLED_KEY,
      STORAGE_OVERLAY_KNOWN_PILLS_KEY,
      STORAGE_DIRECTION_KEY
    ],
    (res) => {
      const mode = res && res[STORAGE_MODE_KEY] === "monolingue" ? "monolingue" : "shangrila";
      syncModeUI(mode);
      const dir = (res && res[STORAGE_DIRECTION_KEY]) || "pt_to_target";
      syncDirectionUI(dir, (popupLangSelect && popupLangSelect.value) || "en");

      const themeMode = (res && res[STORAGE_THEME_MODE_KEY]) || "auto";
      applyThemeMode(themeMode);

      if (overlayEnabledToggle) {
        overlayEnabledToggle.checked =
          !res || res[STORAGE_OVERLAY_ENABLED_KEY] === undefined
            ? true
            : Boolean(res[STORAGE_OVERLAY_ENABLED_KEY]);
      }
      if (overlayKnownPillsToggle) {
        overlayKnownPillsToggle.checked =
          !res || res[STORAGE_OVERLAY_KNOWN_PILLS_KEY] === undefined
            ? true
            : Boolean(res[STORAGE_OVERLAY_KNOWN_PILLS_KEY]);
      }
      if (highlightToggle) {
        highlightToggle.checked = Boolean(res && res[STORAGE_HIGHLIGHT_KEY]);
      }
    }
  );
}

function buildClozeSentenceHtml(sentence, word) {
  const safeSent = escapeHtml(sentence || "");
  const cleanWord = String(word || "").trim();
  if (!cleanWord) return safeSent;
  const safeWord = escapeHtml(cleanWord);
  try {
    const re = new RegExp(`\\b(${escapeRegExp(safeWord)})\\b`, "gi");
    const replaced = safeSent.replace(re, '<span class="quiz-gap">[...]</span>');
    if (replaced !== safeSent) return replaced;
  } catch (_err) {
    // fallback
  }
  return safeSent;
}

function renderMiniQuiz() {
  if (!quizBodyEl) return;
  if (!quizCards.length) {
    if (quizNavEl) quizNavEl.style.display = "none";
    quizBodyEl.innerHTML =
      '<div class="quiz-empty">Mine pelo menos 1 card hoje para liberar o mini-quiz relâmpago!</div>';
    return;
  }

  if (quizIdx < 0) quizIdx = quizCards.length - 1;
  if (quizIdx >= quizCards.length) quizIdx = 0;

  if (quizNavEl) {
    quizNavEl.style.display = quizCards.length > 1 ? "inline-flex" : "none";
  }
  if (quizCounterEl) {
    quizCounterEl.textContent = `${quizIdx + 1}/${quizCards.length}`;
  }

  const card = quizCards[quizIdx];
  const clozeHtml = buildClozeSentenceHtml(card.sentence, card.word);
  const ptHint = card.translation_pt
    ? `<div class="quiz-sub">🇧🇷 ${escapeHtml(card.translation_pt)}</div>`
    : card.definition_en
      ? `<div class="quiz-sub">📖 ${escapeHtml(card.definition_en)}</div>`
      : "";
  const ffHtml = card.false_friend_warning
    ? `<div style="margin-top:4px;color:#d97706;"><strong>${escapeHtml(card.false_friend_warning)}</strong></div>`
    : "";

  quizBodyEl.innerHTML = `
    <div class="quiz-prompt">${clozeHtml}</div>
    ${ptHint}
    <div id="quiz-answer-box" class="quiz-answer-box" style="display: ${quizRevealed ? "block" : "none"};">
      <strong>✓ ${escapeHtml(card.word)}</strong>${card.ipa ? ` <code>${escapeHtml(card.ipa)}</code>` : ""}
      ${card.definition_en ? `<div style="margin-top:3px;">${escapeHtml(card.definition_en)}</div>` : ""}
      ${ffHtml}
    </div>
    <button id="quiz-reveal-btn" type="button" class="quiz-reveal-btn">
      ${quizRevealed ? "🙈 Ocultar Resposta" : "👁️ Revelar Resposta"}
    </button>
  `;

  const revBtn = document.getElementById("quiz-reveal-btn");
  if (revBtn) {
    revBtn.addEventListener("click", () => {
      quizRevealed = !quizRevealed;
      renderMiniQuiz();
    });
  }
}

function checkStatusAndSummary() {
  statusDot.className = "dot";
  statusText.textContent = "Verificando conexão...";

  chrome.runtime.sendMessage({ type: "SM_GET_STATUS_SUMMARY" }, (res) => {
    if (chrome.runtime.lastError || !res) {
      statusDot.className = "dot offline";
      statusText.textContent = "🟠 Offline — abra o Sentence Miner";
      quizCards = [];
      renderMiniQuiz();
      return;
    }

    const qCount = Number(res.queue_count || 0);
    if (!res.online || !res.summary) {
      statusDot.className = "dot offline";
      statusText.textContent =
        qCount > 0
          ? `🟠 Offline — ${qCount} ${qCount === 1 ? "item aguardando" : "itens aguardando"} sincronização`
          : "🟠 Offline — capturas ficam na fila local";
      if (dailyGoalPill) dailyGoalPill.textContent = qCount > 0 ? `📦 ${qCount} na fila` : "🎯 Offline";
      quizCards = [];
      renderMiniQuiz();
      return;
    }

    const sum = res.summary;
    const done = Number(sum.daily_cards_done || 0);
    const goal = Math.max(1, Number(sum.daily_cards_goal || 10));
    const flushed = Number(res.flushed_count || 0);

    statusDot.className = "dot online";
    statusText.textContent =
      flushed > 0
        ? `🟢 Conectado (${flushed} sincronizado(s)!)`
        : "🟢 Conectado";

    if (dailyGoalPill) {
      dailyGoalPill.textContent = `🎯 ${done}/${goal}`;
      dailyGoalPill.classList.toggle("met", done >= goal);
    }

    quizCards = Array.isArray(sum.recent_today_cards) ? sum.recent_today_cards : [];
    quizIdx = 0;
    quizRevealed = false;
    renderMiniQuiz();
  });
}

function syncXrayStateFromActiveTab() {
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    if (!tab || !tab.id) return;
    chrome.tabs.sendMessage(tab.id, { type: "SM_GET_XRAY_STATE" }, (res) => {
      if (chrome.runtime.lastError || !res) return;
      if (xrayToggle) xrayToggle.checked = Boolean(res.enabled);
      if (xraySubText && res.enabled) {
        xraySubText.textContent = `Ativo: ${Math.round(Number(res.comprehensionPct || 0))}% compreendido · ${Number(res.unknownCount || 0)} novas`;
      }
    });
  });
}

themeButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset.themeMode || "auto";
    chrome.storage.local.set({ [STORAGE_THEME_MODE_KEY]: mode }, () => {
      applyThemeMode(mode);
    });
  });
});

if (overlayEnabledToggle) {
  overlayEnabledToggle.addEventListener("change", () => {
    chrome.storage.local.set({
      [STORAGE_OVERLAY_ENABLED_KEY]: Boolean(overlayEnabledToggle.checked)
    });
  });
}

if (overlayKnownPillsToggle) {
  overlayKnownPillsToggle.addEventListener("change", () => {
    chrome.storage.local.set({
      [STORAGE_OVERLAY_KNOWN_PILLS_KEY]: Boolean(overlayKnownPillsToggle.checked)
    });
  });
}

if (xrayToggle) {
  xrayToggle.addEventListener("change", () => {
    const enabled = Boolean(xrayToggle.checked);
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      const tab = tabs && tabs[0];
      if (!tab || !tab.id) return;
      chrome.tabs.sendMessage(tab.id, { type: "SM_TOGGLE_XRAY", enabled }, (res) => {
        if (chrome.runtime.lastError || !res) {
          if (xraySubText) {
            xraySubText.textContent = "Recarregue a página para ativar o Raio-X i+1.";
          }
          return;
        }
        if (xraySubText) {
          xraySubText.textContent = res.enabled
            ? `Ativo: ${Math.round(Number(res.comprehensionPct || 0))}% compreendido · ${Number(res.unknownCount || 0)} novas`
            : "Sublinha palavras desconhecidas · Atalho: Alt+Shift+X";
        }
      });
    });
  });
}

function extractActivePageTextInTab() {
  const root =
    document.querySelector("article") ||
    document.querySelector("main") ||
    document.querySelector('[role="main"]') ||
    document.body;
  if (!root) return { title: document.title || "", url: location.href || "", text: "" };

  const clone = root.cloneNode(true);
  clone
    .querySelectorAll("script, style, noscript, nav, footer, aside, header, iframe, svg, button, form")
    .forEach((el) => el.remove());
  const raw = (clone.innerText || clone.textContent || "").trim();
  const fallbackRaw = raw.length >= 80 ? raw : (document.body.innerText || "").trim();
  return {
    title: document.title || "",
    url: location.href || "",
    text: fallbackRaw.slice(0, 120000)
  };
}

function showSendFeedback(kind, message) {
  if (!sendPageFeedback) return;
  sendPageFeedback.className = `action-feedback ${kind}`;
  sendPageFeedback.textContent = message;
}

if (sendPageBtn) {
  sendPageBtn.addEventListener("click", async () => {
    sendPageBtn.disabled = true;
    sendPageBtn.textContent = "⏳ Extraindo página...";
    showSendFeedback("", "");
    if (sendPageFeedback) sendPageFeedback.style.display = "none";

    chrome.tabs.query({ active: true, currentWindow: true }, async (tabs) => {
      const tab = tabs && tabs[0];
      if (!tab || !tab.id) {
        sendPageBtn.disabled = false;
        sendPageBtn.textContent = "📖 Enviar Página para Leitor Focado";
        showSendFeedback("error", "Nenhuma aba ativa encontrada.");
        return;
      }

      try {
        const results = await chrome.scripting.executeScript({
          target: { tabId: tab.id },
          func: extractActivePageTextInTab
        });
        const extracted = results && results[0] && results[0].result;
        if (!extracted || !extracted.text || extracted.text.trim().length < 20) {
          throw new Error("Não foi possível extrair texto suficiente desta página.");
        }

        chrome.runtime.sendMessage(
          {
            type: "SM_INGEST_HTML",
            payload: {
              url: extracted.url || tab.url || "",
              title: extracted.title || tab.title || "",
              text: extracted.text
            }
          },
          (resp) => {
            sendPageBtn.disabled = false;
            sendPageBtn.textContent = "📖 Enviar Página para Leitor Focado";
            if (chrome.runtime.lastError || !resp || !resp.ok) {
              showSendFeedback(
                "error",
                (resp && resp.error) || "Falha ao enviar página. Verifique se o Sentence Miner está aberto."
              );
              return;
            }
            const d = resp.data || {};
            showSendFeedback(
              "success",
              `✓ "${d.title || "Página"}" salva na Biblioteca (${d.word_count || 0} palavras)!`
            );
          }
        );
      } catch (err) {
        sendPageBtn.disabled = false;
        sendPageBtn.textContent = "📖 Enviar Página para Leitor Focado";
        showSendFeedback(
          "error",
          (err && err.message) || "Esta página do navegador não permite leitura via script."
        );
      }
    });
  });
}

if (quizPrevBtn) {
  quizPrevBtn.addEventListener("click", () => {
    quizIdx -= 1;
    quizRevealed = false;
    renderMiniQuiz();
  });
}

if (quizNextBtn) {
  quizNextBtn.addEventListener("click", () => {
    quizIdx += 1;
    quizRevealed = false;
    renderMiniQuiz();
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

refreshBtn.addEventListener("click", checkStatusAndSummary);

function initDisabledSiteToggle() {
  if (!disableSiteToggle) return;
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    let hostname = "";
    try {
      hostname = tab && tab.url ? new URL(tab.url).hostname.toLowerCase() : "";
    } catch (_e) {
      hostname = "";
    }
    if (!hostname) {
      if (disableSiteHostEl) disableSiteHostEl.textContent = "Página interna / indisponível";
      disableSiteToggle.disabled = true;
      return;
    }
    if (disableSiteHostEl) disableSiteHostEl.textContent = hostname;
    chrome.storage.local.get([STORAGE_DISABLED_SITES_KEY], (res) => {
      const list = Array.isArray(res && res[STORAGE_DISABLED_SITES_KEY]) ? res[STORAGE_DISABLED_SITES_KEY] : [];
      disableSiteToggle.checked = list.includes(hostname);
    });
    disableSiteToggle.addEventListener("change", () => {
      const shouldDisable = Boolean(disableSiteToggle.checked);
      chrome.storage.local.get([STORAGE_DISABLED_SITES_KEY], (res) => {
        const prev = Array.isArray(res && res[STORAGE_DISABLED_SITES_KEY]) ? res[STORAGE_DISABLED_SITES_KEY] : [];
        const nextSet = new Set(prev.map((h) => String(h || "").toLowerCase()).filter(Boolean));
        if (shouldDisable) nextSet.add(hostname);
        else nextSet.delete(hostname);
        const nextArr = Array.from(nextSet);
        chrome.storage.local.set({ [STORAGE_DISABLED_SITES_KEY]: nextArr }, () => {
          if (tab && tab.id) {
            chrome.tabs.sendMessage(
              tab.id,
              { type: "SM_SET_SITE_DISABLED", disabled: shouldDisable, hostname },
              () => {
                void chrome.runtime.lastError;
              }
            );
          }
        });
      });
    });
  });
}

directionButtons.forEach((btn) => {
  btn.addEventListener("click", () => {
    const raw = btn.dataset.cardDirection;
    const dir = raw === "target_to_pt" || raw === "audio_only" ? raw : "pt_to_target";
    chrome.storage.local.set({ [STORAGE_DIRECTION_KEY]: dir }, () => {
      syncDirectionUI(dir, (popupLangSelect && popupLangSelect.value) || "en");
      chrome.runtime.sendMessage({ type: "SET_CARD_DIRECTION", card_direction: dir }, () => {
        void chrome.runtime.lastError;
      });
    });
  });
});

function refreshLangDiagnosticLine(desktopLang) {
  const diagEl = document.getElementById("popup-lang-diag");
  if (!diagEl) return;
  const deskUpper = String(desktopLang || "en").toUpperCase();
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const tab = tabs && tabs[0];
    if (!tab || !tab.id) {
      diagEl.textContent = `Aba: -- · Desktop: ${deskUpper}`;
      return;
    }
    chrome.tabs.sendMessage(tab.id, { type: "SM_GET_TAB_LANG_DIAG" }, (res) => {
      if (chrome.runtime.lastError || !res) {
        diagEl.textContent = `Aba: aguardando... · Desktop: ${deskUpper}`;
        return;
      }
      const rawTab = String(res.tab_lang || "").trim();
      if (!rawTab) {
        diagEl.textContent = `Aba: aguardando... · Desktop: ${deskUpper}`;
        return;
      }
      const tLang = rawTab.toUpperCase();
      const confPct = typeof res.confidence === "number" && res.confidence > 0 ? ` (${Math.round(res.confidence * 100)}%)` : "";
      diagEl.textContent = `Aba: ${tLang}${confPct} · Desktop: ${deskUpper}`;
    });
  });
}

function syncPopupTargetLang() {
  if (!popupLangSelect) return;
  chrome.runtime.sendMessage({ type: "GET_EXTENSION_STATE" }, (res) => {
    if (chrome.runtime.lastError || !res) return;
    const lang = String(res.desktop_target_lang || res.target_lang || "en").trim().toLowerCase();
    if (!Array.from(popupLangSelect.options).some((o) => o.value === lang)) {
      const opt = document.createElement("option");
      opt.value = lang;
      opt.textContent = `🌐 ${lang.toUpperCase()}`;
      popupLangSelect.appendChild(opt);
    }
    popupLangSelect.value = lang;
    const dir = res.card_direction || "pt_to_target";
    chrome.storage.local.set({ [STORAGE_DIRECTION_KEY]: dir });
    syncDirectionUI(dir, lang);
    refreshLangDiagnosticLine(lang);
  });
}

if (popupLangSelect) {
  popupLangSelect.addEventListener("change", () => {
    const newLang = popupLangSelect.value;
    syncDirectionUI(
      document.querySelector("[data-card-direction].active")?.dataset.cardDirection || "pt_to_target",
      newLang
    );
    chrome.runtime.sendMessage({ type: "SET_TARGET_LANG", lang: newLang }, () => {
      checkStatusAndSummary();
    });
  });
}

applyThemeMode("auto");
loadPreferences();
initDisabledSiteToggle();
syncPopupTargetLang();
checkStatusAndSummary();
syncXrayStateFromActiveTab();
