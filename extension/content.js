(() => {
  if (window.__SM_CLIPPER_INITIALIZED__) return;
  window.__SM_CLIPPER_INITIALIZED__ = true;

  const STORAGE_MODE_KEY = "sm_card_mode";
  const STORAGE_HIGHLIGHT_KEY = "sm_highlight_known";
  const STORAGE_KNOWN_CACHE_KEY = "sm_known_words_cache";
  const HOST_ID = "sm-clipper-shadow-host";
  const KNOWN_SPAN_CLASS = "sm-known-word";

  const BRAND_LOGO_SVG = `
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" fill="none" aria-hidden="true">
      <rect x="4" y="4" width="120" height="120" rx="28" fill="#DF7337"/>
      <rect x="24" y="30" width="54" height="15" rx="7.5" fill="#1A202C"/>
      <rect x="24" y="56.5" width="18" height="15" rx="7.5" fill="#1A202C"/>
      <rect x="48" y="56.5" width="38" height="15" rx="7.5" fill="#F5F3EE"/>
      <rect x="92" y="56.5" width="14" height="15" rx="7.5" fill="#1A202C"/>
      <rect x="24" y="83" width="76" height="15" rx="7.5" fill="#1A202C"/>
    </svg>
  `;

  const SKIP_TAGS = new Set([
    "SCRIPT",
    "STYLE",
    "NOSCRIPT",
    "TEXTAREA",
    "INPUT",
    "SELECT",
    "OPTION",
    "BUTTON",
    "CODE",
    "PRE",
    "SVG",
    "CANVAS",
    "IFRAME",
    "VIDEO",
    "AUDIO",
    "HEAD",
    "TITLE",
    "META",
    "LINK"
  ]);

  const INTERACTIVE_TAGS = new Set([
    "A",
    "BUTTON",
    "INPUT",
    "TEXTAREA",
    "SELECT",
    "OPTION",
    "LABEL",
    "SUMMARY"
  ]);

  const WORD_SPLIT_RE = /([A-Za-zÀ-ÿ]+(?:['’-][A-Za-zÀ-ÿ]+)*)/g;
  const WORD_EXACT_RE = /^[A-Za-zÀ-ÿ]+(?:['’-][A-Za-zÀ-ÿ]+)*$/;
  const BULK_WORD_TOKEN_RE = /[a-zA-ZÀ-ÿ]+(?:['’-][a-zA-ZÀ-ÿ]+)*/g;

  let hostEl = null;
  let shadowRoot = null;
  let triggerBtn = null;
  let cardEl = null;
  let toastContainerEl = null;

  let currentSelectionText = "";
  let currentSelectionRect = null;
  let currentCardMode = "shangrila";
  let currentTokens = [];
  let selectedIndices = new Set();
  let isSubmitting = false;
  let isTogglingKnown = false;
  let isBulkMarkingKnown = false;
  let selectedExampleTranslationOverride = "";
  let examplesRequestSeq = 0;
  let highlightEnabled = false;
  let lexicalSyncedOnce = false;
  let pageKnownWordsSet = new Set();
  let pageCommonWordsSet = new Set();

  function normalizeExactWord(rawWord) {
    return String(rawWord || "")
      .trim()
      .toLowerCase()
      .replace(/^[^a-zA-Z'-]+|[^a-zA-Z'-]+$/g, "");
  }

  function isValidExactSingleWord(word) {
    return (
      typeof word === "string" &&
      word.length >= 1 &&
      !/\s/.test(word) &&
      /^[a-zA-Z'-]+$/.test(word) &&
      /[a-zA-Z]/.test(word)
    );
  }

  function loadStoredMode() {
    return new Promise((resolve) => {
      try {
        chrome.storage.local.get([STORAGE_MODE_KEY], (res) => {
          if (chrome.runtime.lastError) {
            resolve("shangrila");
            return;
          }
          const mode = res && res[STORAGE_MODE_KEY] === "monolingue" ? "monolingue" : "shangrila";
          currentCardMode = mode;
          resolve(mode);
        });
      } catch (_err) {
        resolve("shangrila");
      }
    });
  }

  function saveStoredMode(mode) {
    currentCardMode = mode === "monolingue" ? "monolingue" : "shangrila";
    try {
      chrome.storage.local.set({ [STORAGE_MODE_KEY]: currentCardMode });
    } catch (_err) {
      // ignore
    }
  }

  function tokenizeWords(sentence) {
    const matches = String(sentence || "").match(BULK_WORD_TOKEN_RE);
    return matches ? matches : [];
  }

  function extractUniqueWords(text) {
    const matches = String(text || "").match(BULK_WORD_TOKEN_RE) || [];
    const seen = new Set();
    for (const raw of matches) {
      const norm = raw
        .replace(/’/g, "'")
        .trim()
        .toLowerCase()
        .replace(/^['-]+|['-]+$/g, "");
      if (norm && /[a-zA-ZÀ-ÿ]/.test(norm)) {
        seen.add(norm);
      }
    }
    return Array.from(seen);
  }

  function ensureKnownWordsLoaded(forceRefresh = false) {
    return new Promise((resolve) => {
      if (lexicalSyncedOnce && !forceRefresh) {
        resolve(true);
        return;
      }
      try {
        chrome.runtime.sendMessage(
          { type: "SM_GET_LEXICAL_PROFILE", forceRefresh },
          (resp) => {
            if (chrome.runtime.lastError || !resp || !resp.ok) {
              // Fallback to locally cached known words if backend is offline
              chrome.storage.local.get([STORAGE_KNOWN_CACHE_KEY], (st) => {
                if (!chrome.runtime.lastError && st && Array.isArray(st[STORAGE_KNOWN_CACHE_KEY])) {
                  pageKnownWordsSet = new Set(
                    st[STORAGE_KNOWN_CACHE_KEY]
                      .map((w) => String(w || "").trim().toLowerCase())
                      .filter(Boolean)
                  );
                }
                resolve(false);
              });
              return;
            }
            pageKnownWordsSet = new Set(
              (resp.known_words || [])
                .map((w) => String(w || "").trim().toLowerCase())
                .filter(Boolean)
            );
            pageCommonWordsSet = new Set(
              (resp.common_words || [])
                .map((w) => String(w || "").trim().toLowerCase())
                .filter(Boolean)
            );
            lexicalSyncedOnce = true;
            resolve(true);
          }
        );
      } catch (_err) {
        resolve(false);
      }
    });
  }

  // --- Optional Bidirectional Known-Word Highlighting on Web Pages ---

  function clearPageKnownHighlights(clearBadge = true) {
    const spans = document.querySelectorAll(`span.${KNOWN_SPAN_CLASS}`);
    spans.forEach((span) => {
      const parent = span.parentNode;
      if (!parent) return;
      parent.replaceChild(document.createTextNode(span.textContent || ""), span);
      parent.normalize();
    });
    if (clearBadge) {
      try {
        chrome.runtime.sendMessage({ type: "SM_SET_BADGE", text: "" }, () => {
          void chrome.runtime.lastError;
        });
      } catch (_err) {
        // ignore
      }
    }
  }

  function isElementSkippable(el) {
    if (!el || el.nodeType !== Node.ELEMENT_NODE) return true;
    if (SKIP_TAGS.has(el.tagName)) return true;
    if (el.id === HOST_ID) return true;
    if (el.classList && el.classList.contains(KNOWN_SPAN_CLASS)) return true;
    if (el.isContentEditable) return true;
    if (typeof el.getAttribute === "function") {
      const role = el.getAttribute("role");
      if (role === "button" || role === "textbox" || role === "combobox") return true;
    }
    return false;
  }

  function hasSkippableAncestor(node) {
    let cur = node.parentElement;
    while (cur) {
      if (isElementSkippable(cur)) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function isInteractiveElementOrAncestor(target, event = null) {
    if (!target) return true;
    if (hostEl) {
      if (target === hostEl || (typeof hostEl.contains === "function" && hostEl.contains(target))) {
        return true;
      }
      if (event && typeof event.composedPath === "function" && event.composedPath().includes(hostEl)) {
        return true;
      }
    }
    let cur = target.nodeType === Node.TEXT_NODE ? target.parentElement : target;
    while (cur && cur.nodeType === Node.ELEMENT_NODE) {
      if (INTERACTIVE_TAGS.has(cur.tagName)) return true;
      if (SKIP_TAGS.has(cur.tagName)) return true;
      if (cur.isContentEditable) return true;
      if (typeof cur.getAttribute === "function") {
        const role = (cur.getAttribute("role") || "").toLowerCase();
        if (
          role === "button" ||
          role === "link" ||
          role === "textbox" ||
          role === "combobox" ||
          role === "menuitem" ||
          role === "tab"
        ) {
          return true;
        }
      }
      cur = cur.parentElement;
    }
    return false;
  }

  function highlightKnownWordsOnPage() {
    if (!document.body) return;

    const walker = document.createTreeWalker(
      document.body,
      NodeFilter.SHOW_TEXT,
      {
        acceptNode(node) {
          if (!node.nodeValue || !/[A-Za-z]/.test(node.nodeValue)) {
            return NodeFilter.FILTER_REJECT;
          }
          if (hasSkippableAncestor(node)) {
            return NodeFilter.FILTER_REJECT;
          }
          return NodeFilter.FILTER_ACCEPT;
        }
      }
    );

    const textNodes = [];
    const maxNodes = 2500;
    let curNode;
    while ((curNode = walker.nextNode()) && textNodes.length < maxNodes) {
      textNodes.push(curNode);
    }

    const uniqueNewWords = new Set();

    for (const textNode of textNodes) {
      const raw = textNode.nodeValue || "";
      const parts = raw.split(WORD_SPLIT_RE);
      let hasKnownMatch = false;

      for (const part of parts) {
        if (!part || !WORD_EXACT_RE.test(part)) continue;
        const lower = part.replace(/’/g, "'").toLowerCase();
        if (pageKnownWordsSet.has(lower)) {
          hasKnownMatch = true;
        } else if (lower.length > 1 && !pageCommonWordsSet.has(lower)) {
          uniqueNewWords.add(lower);
        }
      }

      if (!hasKnownMatch || !textNode.parentNode) continue;

      const frag = document.createDocumentFragment();
      for (const part of parts) {
        if (!part) continue;
        const normalizedPart = part.replace(/’/g, "'").toLowerCase();
        if (WORD_EXACT_RE.test(part) && pageKnownWordsSet.has(normalizedPart)) {
          const span = document.createElement("span");
          span.className = KNOWN_SPAN_CLASS;
          span.textContent = part;
          frag.appendChild(span);
        } else {
          frag.appendChild(document.createTextNode(part));
        }
      }
      textNode.parentNode.replaceChild(frag, textNode);
    }

    const newCount = uniqueNewWords.size;
    const badgeText = newCount === 0 ? "" : newCount > 999 ? "999+" : String(newCount);
    try {
      chrome.runtime.sendMessage({ type: "SM_SET_BADGE", text: badgeText }, () => {
        void chrome.runtime.lastError;
      });
    } catch (_err) {
      // ignore
    }
  }

  function reapplyPageHighlightsFromMemory() {
    if (!highlightEnabled) return;
    clearPageKnownHighlights(false);
    highlightKnownWordsOnPage();
  }

  async function refreshPageHighlightState(enabled, forceRefresh = false) {
    highlightEnabled = Boolean(enabled);
    if (!highlightEnabled) {
      clearPageKnownHighlights(true);
      return;
    }

    const ok = await ensureKnownWordsLoaded(forceRefresh);
    if (!ok && pageKnownWordsSet.size === 0) return;
    clearPageKnownHighlights(false);
    highlightKnownWordsOnPage();
  }

  function initOptionalPageHighlighting() {
    try {
      chrome.storage.local.get([STORAGE_HIGHLIGHT_KEY, STORAGE_KNOWN_CACHE_KEY], (res) => {
        if (chrome.runtime.lastError) return;
        if (res && Array.isArray(res[STORAGE_KNOWN_CACHE_KEY])) {
          pageKnownWordsSet = new Set(
            res[STORAGE_KNOWN_CACHE_KEY]
              .map((w) => String(w || "").trim().toLowerCase())
              .filter(Boolean)
          );
        }
        const enabled = Boolean(res && res[STORAGE_HIGHLIGHT_KEY]);
        if (enabled) {
          refreshPageHighlightState(true, false);
        }
      });

      chrome.storage.onChanged.addListener((changes, areaName) => {
        if (areaName !== "local") return;
        if (changes[STORAGE_HIGHLIGHT_KEY]) {
          refreshPageHighlightState(Boolean(changes[STORAGE_HIGHLIGHT_KEY].newValue), false);
        }
        if (changes[STORAGE_MODE_KEY]) {
          currentCardMode =
            changes[STORAGE_MODE_KEY].newValue === "monolingue" ? "monolingue" : "shangrila";
          syncModeButtons();
        }
        if (changes[STORAGE_KNOWN_CACHE_KEY] && Array.isArray(changes[STORAGE_KNOWN_CACHE_KEY].newValue)) {
          pageKnownWordsSet = new Set(
            changes[STORAGE_KNOWN_CACHE_KEY].newValue
              .map((w) => String(w || "").trim().toLowerCase())
              .filter(Boolean)
          );
          reapplyPageHighlightsFromMemory();
          syncPopoverKnownButton();
        }
      });
    } catch (_err) {
      // ignore
    }
  }

  // --- Floating Clipper & Toast Shadow DOM UI ---

  function ensureShadowUI() {
    if (hostEl && shadowRoot) return;

    hostEl = document.getElementById(HOST_ID);
    if (!hostEl) {
      hostEl = document.createElement("div");
      hostEl.id = HOST_ID;
      document.documentElement.appendChild(hostEl);
    }

    shadowRoot = hostEl.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = `
      * {
        box-sizing: border-box;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      }

      ::selection {
        background-color: rgba(223, 115, 55, 0.32);
        color: inherit;
      }

      .sm-trigger {
        position: fixed;
        z-index: 2147483647;
        pointer-events: auto;
        display: none;
        align-items: center;
        justify-content: center;
        width: 30px;
        height: 30px;
        padding: 0;
        background: transparent;
        border: none;
        border-radius: 8px;
        cursor: pointer;
        filter: drop-shadow(0 4px 10px rgba(26, 32, 44, 0.34));
        transition: transform 0.12s ease, filter 0.12s ease;
        user-select: none;
      }

      .sm-trigger svg {
        width: 30px;
        height: 30px;
        display: block;
      }

      .sm-trigger:hover {
        transform: translateY(-1px) scale(1.06);
        filter: drop-shadow(0 6px 14px rgba(223, 115, 55, 0.45));
      }

      .sm-card {
        position: fixed;
        z-index: 2147483647;
        pointer-events: auto;
        display: none;
        flex-direction: column;
        gap: 10px;
        width: 376px;
        max-width: calc(100vw - 24px);
        max-height: calc(100vh - 24px);
        overflow-y: auto;
        background: #ffffff;
        color: #0f172a;
        border: 1.5px solid #f29b5e;
        border-radius: 14px;
        padding: 14px 15px;
        box-shadow: 0 16px 40px rgba(15, 23, 42, 0.24), 0 4px 12px rgba(223, 115, 55, 0.16);
        font-size: 13px;
        line-height: 1.45;
      }

      .sm-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
      }

      .sm-brand {
        display: flex;
        align-items: center;
        gap: 8px;
        font-weight: 800;
        font-size: 14px;
        letter-spacing: -0.02em;
        color: #1a202c;
      }

      .sm-badge-icon {
        width: 26px;
        height: 26px;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex-shrink: 0;
      }

      .sm-badge-icon svg {
        width: 26px;
        height: 26px;
        display: block;
      }

      .sm-close-btn {
        background: #f1f5f9;
        color: #475569;
        border: 1px solid #e2e8f0;
        border-radius: 7px;
        width: 26px;
        height: 26px;
        font-size: 15px;
        line-height: 1;
        cursor: pointer;
        display: inline-flex;
        align-items: center;
        justify-content: center;
      }

      .sm-close-btn:hover {
        background: #e2e8f0;
        color: #0f172a;
      }

      .sm-label-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        flex-wrap: wrap;
      }

      .sm-label {
        font-size: 10.5px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: #64748b;
      }

      .sm-term-meta-row {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        flex-wrap: wrap;
        margin-bottom: 6px;
      }

      .sm-term-pill {
        display: inline-flex;
        align-items: center;
        background: #fff7ed;
        color: #9a3412;
        border: 1px solid #fdba74;
        border-radius: 999px;
        padding: 2px 9px;
        font-size: 11.5px;
        font-weight: 700;
        max-width: 175px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }

      .sm-known-btn {
        background: #ecfdf5;
        color: #047857;
        border: 1px solid #6ee7b7;
        border-radius: 999px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: 700;
        cursor: pointer;
        transition: all 0.12s ease;
        white-space: nowrap;
      }

      .sm-known-btn:hover:not(:disabled) {
        background: #d1fae5;
      }

      .sm-known-btn.is-known {
        background: #fffbeb;
        color: #b45309;
        border-color: #fcd34d;
      }

      .sm-known-btn.is-known:hover:not(:disabled) {
        background: #fef3c7;
      }

      .sm-known-btn:disabled {
        opacity: 0.6;
        cursor: not-allowed;
      }

      .sm-known-all-row {
        display: none;
        align-items: center;
        justify-content: flex-end;
        margin-top: 6px;
      }

      .sm-known-all-btn {
        width: 100%;
        background: #ecfdf5;
        color: #065f46;
        border: 1px solid #6ee7b7;
        border-radius: 8px;
        padding: 5px 10px;
        font-size: 11.5px;
        font-weight: 700;
        cursor: pointer;
        transition: all 0.12s ease;
        text-align: center;
      }

      .sm-known-all-btn:hover:not(:disabled) {
        background: #d1fae5;
        border-color: #34d399;
      }

      .sm-known-all-btn:disabled {
        opacity: 0.6;
        cursor: not-allowed;
      }

      .sm-chips-wrap {
        display: flex;
        flex-wrap: wrap;
        gap: 5px;
        max-height: 96px;
        overflow-y: auto;
        padding: 7px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 9px;
      }

      .sm-chip {
        background: #ffffff;
        color: #1e293b;
        border: 1px solid #cbd5e1;
        border-radius: 7px;
        padding: 3px 8px;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.12s ease;
        user-select: none;
      }

      .sm-chip:hover {
        border-color: #df7337;
        background: #fff7ed;
      }

      .sm-chip.selected {
        background: #df7337;
        color: #ffffff;
        border-color: #c25e26;
        box-shadow: 0 2px 6px rgba(223, 115, 55, 0.28);
      }

      .sm-input,
      .sm-textarea {
        width: 100%;
        border: 1px solid #cbd5e1;
        border-radius: 8px;
        padding: 7px 9px;
        font-size: 12.5px;
        color: #0f172a;
        background: #ffffff;
        outline: none;
      }

      .sm-input:focus,
      .sm-textarea:focus {
        border-color: #df7337;
        box-shadow: 0 0 0 3px rgba(223, 115, 55, 0.16);
      }

      .sm-textarea {
        resize: vertical;
        min-height: 58px;
        line-height: 1.45;
      }

      .sm-mode-toggle {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 4px;
        background: #f1f5f9;
        border: 1px solid #cbd5e1;
        border-radius: 9px;
        padding: 3px;
      }

      .sm-mode-btn {
        background: transparent;
        color: #475569;
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 6px 6px;
        font-size: 11.5px;
        font-weight: 700;
        cursor: pointer;
        transition: all 0.12s ease;
      }

      .sm-mode-btn.active {
        background: #ffffff;
        color: #1a202c;
        border-color: #cbd5e1;
        box-shadow: 0 1px 4px rgba(15, 23, 42, 0.12);
      }

      .sm-mode-btn.active.mono {
        background: #1a202c;
        color: #f5f3ee;
        border-color: #1a202c;
      }

      .sm-actions {
        display: grid;
        grid-template-columns: 1fr 1fr;
        gap: 8px;
      }

      .sm-btn {
        border-radius: 8px;
        padding: 8px 10px;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
        border: 1px solid transparent;
        transition: all 0.12s ease;
      }

      .sm-btn:disabled {
        opacity: 0.6;
        cursor: not-allowed;
      }

      .sm-btn-queue {
        background: #fff7ed;
        color: #9a3412;
        border-color: #fdba74;
      }

      .sm-btn-queue:hover:not(:disabled) {
        background: #ffedd5;
      }

      .sm-btn-anki {
        background: linear-gradient(135deg, #df7337, #c85f25);
        color: #ffffff;
        box-shadow: 0 2px 8px rgba(223, 115, 55, 0.3);
      }

      .sm-btn-anki:hover:not(:disabled) {
        filter: brightness(1.06);
      }

      .sm-feedback {
        display: none;
        border-radius: 8px;
        padding: 8px 10px;
        font-size: 12px;
        line-height: 1.4;
      }

      .sm-feedback.success {
        display: block;
        background: #ecfdf5;
        color: #065f46;
        border: 1px solid #a7f3d0;
      }

      .sm-feedback.warning {
        display: block;
        background: #fffbeb;
        color: #92400e;
        border: 1px solid #fcd34d;
      }

      .sm-feedback.error {
        display: block;
        background: #fef2f2;
        color: #991b1b;
        border: 1px solid #fecaca;
      }

      .sm-hint {
        font-size: 11px;
        color: #64748b;
      }

      .sm-examples-bar {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
        margin-top: 6px;
      }

      .sm-btn-examples {
        background: #f8fafc;
        color: #334155;
        border: 1px solid #cbd5e1;
        border-radius: 7px;
        padding: 4px 9px;
        font-size: 11.5px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.12s ease;
      }

      .sm-btn-examples:hover:not(:disabled) {
        background: #fff7ed;
        color: #9a3412;
        border-color: #fdba74;
      }

      .sm-btn-examples:disabled {
        opacity: 0.6;
        cursor: not-allowed;
      }

      .sm-examples-source {
        font-size: 10px;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: #9a3412;
        background: #fff7ed;
        border: 1px solid #fdba74;
        border-radius: 999px;
        padding: 1px 7px;
        display: none;
      }

      .sm-examples-list {
        display: none;
        flex-direction: column;
        gap: 6px;
        max-height: 185px;
        overflow-y: auto;
        margin-top: 6px;
        padding: 6px;
        background: #f8fafc;
        border: 1px solid #e2e8f0;
        border-radius: 8px;
      }

      .sm-example-item {
        width: 100%;
        text-align: left;
        background: #ffffff;
        color: #0f172a;
        border: 1px solid #e2e8f0;
        border-radius: 7px;
        padding: 6px 8px;
        transition: all 0.12s ease;
        display: flex;
        flex-direction: column;
        gap: 4px;
      }

      .sm-example-body {
        cursor: pointer;
        display: flex;
        flex-direction: column;
        gap: 2px;
      }

      .sm-example-actions {
        display: flex;
        align-items: center;
        gap: 5px;
        flex-wrap: wrap;
        margin-top: 2px;
      }

      .sm-ex-btn {
        border-radius: 6px;
        padding: 2px 7px;
        font-size: 10.5px;
        font-weight: 700;
        cursor: pointer;
        border: 1px solid transparent;
        transition: all 0.12s ease;
        line-height: 1.4;
      }

      .sm-ex-btn:disabled {
        opacity: 0.6;
        cursor: not-allowed;
      }

      .sm-ex-btn-queue {
        background: #fff7ed;
        color: #9a3412;
        border-color: #fdba74;
      }

      .sm-ex-btn-queue:hover:not(:disabled) {
        background: #ffedd5;
      }

      .sm-ex-btn-anki {
        background: #eef2ff;
        color: #3730a3;
        border-color: #c7d2fe;
      }

      .sm-ex-btn-anki:hover:not(:disabled) {
        background: #e0e7ff;
      }

      .sm-ex-added-badge {
        display: none;
        align-items: center;
        background: #ecfdf5;
        color: #065f46;
        border: 1px solid #6ee7b7;
        border-radius: 999px;
        padding: 1px 7px;
        font-size: 10.5px;
        font-weight: 700;
        margin-left: auto;
      }

      .sm-ex-added-badge.warning {
        background: #fffbeb;
        color: #92400e;
        border-color: #fcd34d;
      }

      .sm-example-item:hover {
        background: #fff7ed;
        border-color: #fdba74;
      }

      .sm-example-item.active {
        background: #fff7ed;
        border-color: #df7337;
        box-shadow: inset 3px 0 0 #df7337;
      }

      .sm-example-en {
        font-size: 12px;
        line-height: 1.38;
        color: #0f172a;
      }

      .sm-example-en b {
        color: #c25e26;
        font-weight: 700;
      }

      .sm-example-pt {
        font-size: 11px;
        line-height: 1.35;
        color: #64748b;
      }

      .sm-examples-status {
        font-size: 11.5px;
        color: #64748b;
        text-align: center;
        padding: 6px 4px;
      }

      .sm-toast-container {
        position: fixed;
        right: 16px;
        bottom: 16px;
        z-index: 2147483647;
        display: flex;
        flex-direction: column;
        gap: 8px;
        pointer-events: none;
        max-width: 340px;
      }

      .sm-toast {
        pointer-events: auto;
        border-radius: 10px;
        padding: 9px 13px;
        font-size: 12.5px;
        font-weight: 600;
        line-height: 1.35;
        box-shadow: 0 10px 26px rgba(15, 23, 42, 0.25);
        border: 1px solid transparent;
        animation: smToastIn 0.16s ease;
      }

      .sm-toast.success {
        background: #065f46;
        color: #ecfdf5;
        border-color: #10b981;
      }

      .sm-toast.info {
        background: #1a202c;
        color: #f5f3ee;
        border-color: #f29b5e;
      }

      .sm-toast.warning {
        background: #92400e;
        color: #fffbeb;
        border-color: #f59e0b;
      }

      .sm-toast.error {
        background: #991b1b;
        color: #fef2f2;
        border-color: #ef4444;
      }

      @keyframes smToastIn {
        from { opacity: 0; transform: translateY(6px); }
        to { opacity: 1; transform: translateY(0); }
      }
    `;

    triggerBtn = document.createElement("button");
    triggerBtn.type = "button";
    triggerBtn.className = "sm-trigger";
    triggerBtn.innerHTML = BRAND_LOGO_SVG;
    triggerBtn.title = "Minerar trecho com Sentence Miner (Alt+Shift+M)";
    triggerBtn.setAttribute("aria-label", "Minerar com Sentence Miner");

    cardEl = document.createElement("div");
    cardEl.className = "sm-card";
    cardEl.innerHTML = `
      <div class="sm-header">
        <div class="sm-brand">
          <span class="sm-badge-icon">${BRAND_LOGO_SVG}</span>
          <span>sentence miner</span>
        </div>
        <button type="button" class="sm-close-btn" data-sm-close title="Fechar (Esc)">×</button>
      </div>

      <div>
        <div class="sm-label-row" style="margin-bottom: 5px;">
          <span class="sm-label">Palavra-chave (clique nos chips)</span>
        </div>
        <div class="sm-term-meta-row">
          <span class="sm-term-pill" data-sm-term-badge>—</span>
          <button
            type="button"
            class="sm-known-btn"
            data-sm-known-btn
            style="display: none;"
            title="Marcar ou desmarcar esta palavra exata como já conhecida"
          >
            ✓ Já conheço
          </button>
        </div>
        <div class="sm-chips-wrap" data-sm-chips></div>
        <div class="sm-known-all-row" data-sm-known-all-row>
          <button
            type="button"
            class="sm-known-all-btn"
            data-sm-known-all-btn
            title="Marcar todas as palavras desta seleção como conhecidas (correspondência exata)"
          >
            ✓ Conheço todas (0 palavras)
          </button>
        </div>
        <input
          type="text"
          class="sm-input"
          data-sm-term-input
          placeholder="Palavra ou phrasal verb..."
          style="margin-top: 6px;"
        />
        <div class="sm-hint" style="margin-top: 3px;">
          Clique em 1 palavra ou combine 2+ palavras para <em>phrasal verbs</em>. <strong>Alt + Clique</strong> na página alterna "Já conheço".
        </div>
      </div>

      <div>
        <div class="sm-label-row" style="margin-bottom: 5px;">
          <span class="sm-label">Frase de Contexto (Editável)</span>
        </div>
        <textarea class="sm-textarea" data-sm-sentence-input placeholder="Frase em inglês..."></textarea>
        <div class="sm-examples-bar">
          <button type="button" class="sm-btn-examples" data-sm-fetch-examples>
            🔍 Buscar exemplos (Reverso)
          </button>
          <span class="sm-examples-source" data-sm-examples-source></span>
        </div>
        <div class="sm-examples-list" data-sm-examples-list></div>
      </div>

      <div>
        <div class="sm-label-row" style="margin-bottom: 5px;">
          <span class="sm-label">Modelo Anki</span>
        </div>
        <div class="sm-mode-toggle" role="radiogroup" aria-label="Modelo do card">
          <button type="button" class="sm-mode-btn" data-sm-mode="shangrila">Shangrila (Comum)</button>
          <button type="button" class="sm-mode-btn mono" data-sm-mode="monolingue">Monolíngue i+1</button>
        </div>
      </div>

      <div class="sm-actions">
        <button type="button" class="sm-btn sm-btn-queue" data-sm-send="queue">+ Enviar para Fila</button>
        <button type="button" class="sm-btn sm-btn-anki" data-sm-send="anki">⚡ Enviar Direto p/ Anki</button>
      </div>

      <div class="sm-feedback" data-sm-feedback></div>
    `;

    toastContainerEl = document.createElement("div");
    toastContainerEl.className = "sm-toast-container";

    shadowRoot.appendChild(style);
    shadowRoot.appendChild(triggerBtn);
    shadowRoot.appendChild(cardEl);
    shadowRoot.appendChild(toastContainerEl);

    triggerBtn.addEventListener("mousedown", (ev) => ev.preventDefault());
    triggerBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      openClipperCard(currentSelectionText, currentSelectionRect);
    });

    cardEl.addEventListener("mousedown", (ev) => {
      ev.stopPropagation();
    });

    const closeBtn = cardEl.querySelector("[data-sm-close]");
    closeBtn.addEventListener("click", hideAll);

    const termInput = cardEl.querySelector("[data-sm-term-input]");
    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");
    const knownBtn = cardEl.querySelector("[data-sm-known-btn]");
    const knownAllBtn = cardEl.querySelector("[data-sm-known-all-btn]");
    const fetchExamplesBtn = cardEl.querySelector("[data-sm-fetch-examples]");

    termInput.addEventListener("input", () => {
      updateTermBadge(termInput.value.trim());
      clearExamplesPanel();
    });

    sentenceInput.addEventListener("input", () => {
      selectedExampleTranslationOverride = "";
      rebuildChips(sentenceInput.value, false);
      syncPopoverBulkKnownButton();
    });

    fetchExamplesBtn.addEventListener("click", () => {
      const term = termInput.value.replace(/\s+/g, " ").trim();
      if (!term) {
        setFeedback("warning", "Informe uma palavra-chave para buscar exemplos.");
        return;
      }
      fetchAndRenderExamples(term);
    });

    knownBtn.addEventListener("click", () => {
      const normalized = normalizeExactWord(termInput.value);
      if (!isValidExactSingleWord(normalized)) return;
      const alreadyKnown = pageKnownWordsSet.has(normalized);
      toggleKnownWordViaBackground(normalized, !alreadyKnown, {
        closeCardOnMark: true,
        buttonEl: knownBtn
      });
    });

    if (knownAllBtn) {
      knownAllBtn.addEventListener("click", () => {
        const text = (sentenceInput.value || "").trim();
        markBulkKnownWordsViaBackground(text, { buttonEl: knownAllBtn });
      });
    }

    cardEl.querySelectorAll("[data-sm-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        saveStoredMode(btn.dataset.smMode);
        syncModeButtons();
      });
    });

    cardEl.querySelector('[data-sm-send="queue"]').addEventListener("click", () => {
      submitCapture(false);
    });
    cardEl.querySelector('[data-sm-send="anki"]').addEventListener("click", () => {
      submitCapture(true);
    });
  }

  function showPageToast(message, type = "info") {
    ensureShadowUI();
    if (!toastContainerEl) return;
    const toast = document.createElement("div");
    toast.className = `sm-toast ${type}`;
    toast.textContent = message;
    toastContainerEl.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 3400);
  }

  function syncPopoverKnownButton() {
    if (!cardEl) return;
    const termInput = cardEl.querySelector("[data-sm-term-input]");
    const knownBtn = cardEl.querySelector("[data-sm-known-btn]");
    if (!termInput || !knownBtn) return;

    const normalized = normalizeExactWord(termInput.value);
    if (!isValidExactSingleWord(normalized)) {
      knownBtn.style.display = "none";
      return;
    }

    const isKnown = pageKnownWordsSet.has(normalized);
    knownBtn.style.display = "inline-flex";
    knownBtn.classList.toggle("is-known", isKnown);
    knownBtn.textContent = isKnown ? "✕ Desmarcar conhecida" : "✓ Já conheço";
    knownBtn.title = isKnown
      ? `Remover "${normalized}" do vocabulário conhecido`
      : `Salvar "${normalized}" como palavra conhecida (correspondência exata)`;
  }

  function syncPopoverBulkKnownButton() {
    if (!cardEl) return;
    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");
    const rowEl = cardEl.querySelector("[data-sm-known-all-row]");
    const btnEl = cardEl.querySelector("[data-sm-known-all-btn]");
    if (!sentenceInput || !rowEl || !btnEl) return;

    const uniqueWords = extractUniqueWords(sentenceInput.value || "");
    if (uniqueWords.length >= 2) {
      rowEl.style.display = "flex";
      btnEl.textContent = `✓ Conheço todas (${uniqueWords.length} palavras)`;
    } else {
      rowEl.style.display = "none";
    }
  }

  function updateTermBadge(termText) {
    if (!cardEl) return;
    const badge = cardEl.querySelector("[data-sm-term-badge]");
    if (badge) {
      badge.textContent = termText || "—";
      badge.title = termText || "";
    }
    syncPopoverKnownButton();
  }

  function syncModeButtons() {
    if (!cardEl) return;
    cardEl.querySelectorAll("[data-sm-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.smMode === currentCardMode);
    });
  }

  function rebuildChips(sentenceText, resetSelection = true) {
    if (!cardEl) return;
    const chipsWrap = cardEl.querySelector("[data-sm-chips]");
    const termInput = cardEl.querySelector("[data-sm-term-input]");
    currentTokens = tokenizeWords(sentenceText);
    if (resetSelection) {
      selectedIndices = new Set();
      if (currentTokens.length >= 1 && currentTokens.length <= 3) {
        currentTokens.forEach((_t, i) => selectedIndices.add(i));
      } else if (currentTokens.length > 3) {
        let bestIdx = 0;
        let bestLen = 0;
        currentTokens.forEach((tok, idx) => {
          if (tok.length > bestLen) {
            bestLen = tok.length;
            bestIdx = idx;
          }
        });
        selectedIndices.add(bestIdx);
      }
    }

    chipsWrap.innerHTML = "";
    currentTokens.forEach((word, idx) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `sm-chip ${selectedIndices.has(idx) ? "selected" : ""}`;
      chip.textContent = word;
      chip.addEventListener("click", () => {
        if (selectedIndices.has(idx)) {
          if (selectedIndices.size > 1) {
            selectedIndices.delete(idx);
          }
        } else {
          selectedIndices.add(idx);
        }
        chipsWrap.querySelectorAll(".sm-chip").forEach((el, i) => {
          el.classList.toggle("selected", selectedIndices.has(i));
        });
        const combined = Array.from(selectedIndices)
          .sort((a, b) => a - b)
          .map((i) => currentTokens[i])
          .join(" ");
        termInput.value = combined;
        updateTermBadge(combined);
        clearExamplesPanel();
      });
      chipsWrap.appendChild(chip);
    });

    if (resetSelection) {
      const initialTerm =
        Array.from(selectedIndices)
          .sort((a, b) => a - b)
          .map((i) => currentTokens[i])
          .join(" ") || String(sentenceText || "").trim();
      termInput.value = initialTerm;
      updateTermBadge(initialTerm);
    }
  }

  function setFeedback(kind, htmlMessage) {
    if (!cardEl) return;
    const fb = cardEl.querySelector("[data-sm-feedback]");
    if (!fb) return;
    fb.className = `sm-feedback ${kind || ""}`;
    fb.innerHTML = htmlMessage || "";
  }

  function hideTrigger() {
    if (triggerBtn) triggerBtn.style.display = "none";
  }

  function hideCard() {
    if (cardEl) cardEl.style.display = "none";
  }

  function hideAll() {
    hideTrigger();
    hideCard();
  }

  function showTriggerNearRect(rect) {
    ensureShadowUI();
    hideCard();
    triggerBtn.style.display = "inline-flex";
    const margin = 8;
    const left = Math.min(
      Math.max(margin, rect.right + 6),
      window.innerWidth - 40
    );
    const top = Math.min(
      Math.max(margin, rect.bottom + 6),
      window.innerHeight - 40
    );
    triggerBtn.style.left = `${Math.round(left)}px`;
    triggerBtn.style.top = `${Math.round(top)}px`;
  }

  async function openClipperCard(rawText, rect = null) {
    const cleanText = String(rawText || "").replace(/\s+/g, " ").trim();
    if (!cleanText) return;

    ensureShadowUI();
    await loadStoredMode();
    ensureKnownWordsLoaded(false).then(() => {
      syncPopoverKnownButton();
    });
    hideTrigger();

    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");
    const termInput = cardEl.querySelector("[data-sm-term-input]");
    sentenceInput.value = cleanText;
    clearExamplesPanel();
    rebuildChips(cleanText, true);
    syncModeButtons();
    syncPopoverKnownButton();
    syncPopoverBulkKnownButton();
    setFeedback("", "");

    cardEl.style.display = "flex";
    const cardRect = cardEl.getBoundingClientRect();
    const margin = 12;

    let left;
    let top;
    if (rect && (rect.width > 0 || rect.height > 0)) {
      left = rect.left;
      top = rect.bottom + 10;
      if (top + cardRect.height > window.innerHeight - margin) {
        top = rect.top - cardRect.height - 10;
      }
    } else {
      left = (window.innerWidth - cardRect.width) / 2;
      top = Math.min(90, (window.innerHeight - cardRect.height) / 2);
    }

    left = Math.max(margin, Math.min(left, window.innerWidth - cardRect.width - margin));
    top = Math.max(margin, Math.min(top, window.innerHeight - cardRect.height - margin));

    cardEl.style.left = `${Math.round(left)}px`;
    cardEl.style.top = `${Math.round(top)}px`;

    // Auto-fetch real Reverso/Tatoeba examples when user selected an isolated word (no full sentence)
    const initialTerm = (termInput.value || "").replace(/\s+/g, " ").trim();
    const isIsolatedWordOrShortTerm =
      currentTokens.length >= 1 &&
      currentTokens.length <= 2 &&
      !/[.!?]/.test(cleanText) &&
      initialTerm.length >= 2;
    if (isIsolatedWordOrShortTerm) {
      fetchAndRenderExamples(initialTerm);
    }
  }

  function escapeRegExp(str) {
    return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function highlightTermInExampleHtml(term, sentence) {
    const cleanTerm = String(term || "").replace(/\s+/g, " ").trim();
    const safeSentence = escapeHtml(String(sentence || "").trim());
    const safeTerm = escapeHtml(cleanTerm);
    if (!safeTerm) return safeSentence;
    const prefix = /^[A-Za-z0-9]/.test(cleanTerm) ? "\\b" : "";
    const suffix = /[A-Za-z0-9]$/.test(cleanTerm) ? "\\b" : "";
    try {
      const re = new RegExp(`${prefix}(${escapeRegExp(safeTerm)})${suffix}`, "gi");
      return safeSentence.replace(re, "<b>$1</b>");
    } catch (_err) {
      return safeSentence;
    }
  }

  function clearExamplesPanel() {
    examplesRequestSeq += 1;
    selectedExampleTranslationOverride = "";
    if (!cardEl) return;
    const listEl = cardEl.querySelector("[data-sm-examples-list]");
    const sourceEl = cardEl.querySelector("[data-sm-examples-source]");
    const fetchBtn = cardEl.querySelector("[data-sm-fetch-examples]");
    if (listEl) {
      listEl.innerHTML = "";
      listEl.style.display = "none";
    }
    if (sourceEl) {
      sourceEl.textContent = "";
      sourceEl.style.display = "none";
    }
    if (fetchBtn) {
      fetchBtn.disabled = false;
    }
  }

  function fetchAndRenderExamples(rawTerm) {
    if (!cardEl) return;
    const term = String(rawTerm || "").replace(/\s+/g, " ").trim();
    if (!term) return;

    const reqId = ++examplesRequestSeq;
    const listEl = cardEl.querySelector("[data-sm-examples-list]");
    const sourceEl = cardEl.querySelector("[data-sm-examples-source]");
    const fetchBtn = cardEl.querySelector("[data-sm-fetch-examples]");
    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");

    if (fetchBtn) fetchBtn.disabled = true;
    if (sourceEl) {
      sourceEl.textContent = "";
      sourceEl.style.display = "none";
    }
    if (listEl) {
      listEl.style.display = "flex";
      listEl.innerHTML = `<div class="sm-examples-status">Buscando exemplos...</div>`;
    }

    chrome.runtime.sendMessage({ type: "FETCH_REVERSO_EXAMPLES", term }, (response) => {
      if (reqId !== examplesRequestSeq || !cardEl) return;
      if (fetchBtn) fetchBtn.disabled = false;

      if (chrome.runtime.lastError || !response) {
        if (listEl) {
          listEl.innerHTML = `<div class="sm-examples-status">Falha ao consultar exemplos. Verifique se o Sentence Miner está aberto.</div>`;
        }
        return;
      }

      if (!response.ok) {
        if (listEl) {
          listEl.innerHTML = `<div class="sm-examples-status">${escapeHtml(response.error || "Erro ao buscar exemplos.")}</div>`;
        }
        return;
      }

      const examples = Array.isArray(response.examples) ? response.examples.slice(0, 5) : [];
      if (!examples.length) {
        if (listEl) {
          listEl.innerHTML = `<div class="sm-examples-status">Nenhum exemplo encontrado para este termo.</div>`;
        }
        return;
      }

      if (sourceEl) {
        sourceEl.textContent = response.source === "tatoeba" ? "Tatoeba" : "Reverso";
        sourceEl.style.display = "inline-flex";
      }

      if (listEl) {
        listEl.innerHTML = "";
        examples.forEach((ex) => {
          const itemEl = document.createElement("div");
          itemEl.className = "sm-example-item";
          itemEl.innerHTML = `
            <div class="sm-example-body" role="button" tabindex="0" title="Usar esta frase como contexto principal">
              <span class="sm-example-en">${highlightTermInExampleHtml(term, ex.en)}</span>
              ${ex.pt ? `<span class="sm-example-pt">${escapeHtml(ex.pt)}</span>` : ""}
            </div>
            <div class="sm-example-actions">
              <button type="button" class="sm-ex-btn sm-ex-btn-queue" data-sm-ex-action="queue" title="Adicionar este exemplo diretamente à Fila de Pendentes sem fechar o popover">+ Fila</button>
              <button type="button" class="sm-ex-btn sm-ex-btn-anki" data-sm-ex-action="anki" title="Enviar este exemplo direto ao Anki sem fechar o popover">⚡ Anki</button>
              <span class="sm-ex-added-badge" data-sm-ex-badge>✓ Adicionado</span>
            </div>
          `;

          const bodyEl = itemEl.querySelector(".sm-example-body");
          const queueExBtn = itemEl.querySelector('[data-sm-ex-action="queue"]');
          const ankiExBtn = itemEl.querySelector('[data-sm-ex-action="anki"]');
          const badgeEl = itemEl.querySelector("[data-sm-ex-badge]");

          const applyExampleToForm = () => {
            if (sentenceInput) {
              sentenceInput.value = ex.en;
            }
            selectedExampleTranslationOverride = String(ex.pt || "").trim();
            syncPopoverBulkKnownButton();
            listEl.querySelectorAll(".sm-example-item").forEach((el) => el.classList.remove("active"));
            itemEl.classList.add("active");
          };

          bodyEl.addEventListener("click", applyExampleToForm);
          bodyEl.addEventListener("keydown", (ev) => {
            if (ev.key === "Enter" || ev.key === " ") {
              ev.preventDefault();
              applyExampleToForm();
            }
          });

          queueExBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const activeTerm =
              (cardEl && cardEl.querySelector("[data-sm-term-input]")?.value || term)
                .replace(/\s+/g, " ")
                .trim();
            captureExampleDirectly(activeTerm || term, ex, false, {
              queueBtn: queueExBtn,
              ankiBtn: ankiExBtn,
              badgeEl
            });
          });

          ankiExBtn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const activeTerm =
              (cardEl && cardEl.querySelector("[data-sm-term-input]")?.value || term)
                .replace(/\s+/g, " ")
                .trim();
            captureExampleDirectly(activeTerm || term, ex, true, {
              queueBtn: queueExBtn,
              ankiBtn: ankiExBtn,
              badgeEl
            });
          });

          listEl.appendChild(itemEl);
        });
      }
    });
  }

  function captureExampleDirectly(rawTerm, ex, sendImmediately, ui = {}) {
    if (!ex || !ex.en) return;
    const term = String(rawTerm || "").replace(/\s+/g, " ").trim();
    const sentence = String(ex.en || "").replace(/\s+/g, " ").trim();
    const translationOverride = String(ex.pt || "").trim();
    if (!term || !sentence) return;

    const { queueBtn = null, ankiBtn = null, badgeEl = null } = ui;
    const activeBtn = sendImmediately ? ankiBtn : queueBtn;
    const origLabel = activeBtn ? activeBtn.textContent : "";

    if (queueBtn) queueBtn.disabled = true;
    if (ankiBtn) ankiBtn.disabled = true;
    if (activeBtn) activeBtn.textContent = sendImmediately ? "Enviando..." : "Salvando...";

    const payload = {
      term,
      sentence,
      card_mode: currentCardMode,
      source_url: window.location.href || "",
      source_title: document.title || "",
      translation_override: translationOverride,
      send_immediately: Boolean(sendImmediately)
    };

    chrome.runtime.sendMessage({ type: "SM_CAPTURE", payload }, (response) => {
      if (queueBtn) queueBtn.disabled = false;
      if (ankiBtn) ankiBtn.disabled = false;
      if (activeBtn) activeBtn.textContent = origLabel;

      if (chrome.runtime.lastError || !response) {
        setFeedback(
          "error",
          "Não foi possível comunicar com o Sentence Miner. Verifique se o app está aberto."
        );
        return;
      }

      if (!response.ok) {
        setFeedback("error", escapeHtml(response.error || "Falha ao adicionar exemplo."));
        return;
      }

      const d = response.data || {};
      if (highlightEnabled) {
        refreshPageHighlightState(true, true);
      }

      if (badgeEl) {
        badgeEl.classList.toggle("warning", Boolean(d.warning));
        badgeEl.textContent = d.sent_to_anki ? "✓ No Anki" : "✓ Adicionado";
        badgeEl.style.display = "inline-flex";
      }

      if (d.warning) {
        setFeedback("warning", `⚠️ ${escapeHtml(d.warning)}`);
        return;
      }

      const headline = d.sent_to_anki
        ? `⚡ Exemplo enviado ao Anki (${escapeHtml(d.anki_model || currentCardMode)})!`
        : `✓ Exemplo adicionado à Fila de Pendentes (#${escapeHtml(d.id)})!`;
      setFeedback("success", `<strong>${headline}</strong>`);
    });
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toggleKnownWordViaBackground(normalizedWord, shouldMark, options = {}) {
    if (isTogglingKnown) return;
    if (!isValidExactSingleWord(normalizedWord)) return;

    const { closeCardOnMark = false, buttonEl = null } = options;
    isTogglingKnown = true;
    if (buttonEl) buttonEl.disabled = true;

    const msgType = shouldMark ? "MARK_KNOWN_WORD" : "UNMARK_KNOWN_WORD";
    chrome.runtime.sendMessage({ type: msgType, word: normalizedWord }, (response) => {
      isTogglingKnown = false;
      if (buttonEl) buttonEl.disabled = false;

      if (chrome.runtime.lastError || !response) {
        showPageToast(
          "Não foi possível comunicar com o Sentence Miner. Verifique se o app está aberto.",
          "error"
        );
        return;
      }

      if (!response.ok) {
        showPageToast(
          response.error || "Falha ao atualizar palavra conhecida.",
          response.offline ? "warning" : "error"
        );
        return;
      }

      const targetWord = response.word || normalizedWord;
      if (Array.isArray(response.known_words)) {
        pageKnownWordsSet = new Set(response.known_words);
      } else if (shouldMark) {
        pageKnownWordsSet.add(targetWord);
      } else {
        pageKnownWordsSet.delete(targetWord);
      }
      lexicalSyncedOnce = true;

      reapplyPageHighlightsFromMemory();
      syncPopoverKnownButton();

      if (shouldMark) {
        showPageToast(`Palavra '${targetWord}' salva como conhecida`, "success");
        if (closeCardOnMark) {
          hideAll();
        }
      } else {
        showPageToast(`Palavra '${targetWord}' desmarcada como conhecida`, "info");
      }
    });
  }

  function markBulkKnownWordsViaBackground(rawText, options = {}) {
    if (isBulkMarkingKnown) return;
    const cleanText = String(rawText || "").trim();
    const uniqueWords = extractUniqueWords(cleanText);
    if (!uniqueWords.length) {
      showPageToast("Nenhuma palavra válida encontrada na seleção.", "warning");
      return;
    }

    const { buttonEl = null } = options;
    const origText = buttonEl ? buttonEl.textContent : "";
    isBulkMarkingKnown = true;
    if (buttonEl) {
      buttonEl.disabled = true;
      buttonEl.textContent = "Salvando...";
    }

    chrome.runtime.sendMessage(
      { type: "MARK_BULK_KNOWN_WORDS", text: cleanText },
      (response) => {
        isBulkMarkingKnown = false;
        if (buttonEl) {
          buttonEl.disabled = false;
          buttonEl.textContent = origText;
        }

        if (chrome.runtime.lastError || !response) {
          showPageToast(
            "Não foi possível comunicar com o Sentence Miner. Verifique se o app está aberto.",
            "error"
          );
          return;
        }

        if (!response.ok) {
          showPageToast(
            response.error || "Falha ao salvar palavras conhecidas em lote.",
            response.offline ? "warning" : "error"
          );
          return;
        }

        if (Array.isArray(response.known_words)) {
          pageKnownWordsSet = new Set(response.known_words);
        } else if (Array.isArray(response.words)) {
          response.words.forEach((w) => pageKnownWordsSet.add(w));
        } else {
          uniqueWords.forEach((w) => pageKnownWordsSet.add(w));
        }
        lexicalSyncedOnce = true;

        reapplyPageHighlightsFromMemory();
        syncPopoverKnownButton();

        const addedCount = Number(response.added_count || 0);
        const processedCount = Number(response.words_processed || uniqueWords.length);
        const msg =
          addedCount > 0
            ? `${addedCount} palavra(s) adicionada(s) ao vocabulário conhecido`
            : `Todas as ${processedCount} palavras já estavam no vocabulário conhecido`;
        showPageToast(msg, "success");
        hideAll();
      }
    );
  }

  function getWordAtPoint(clientX, clientY, targetEl) {
    if (targetEl && typeof targetEl.closest === "function") {
      const knownSpan = targetEl.closest(`span.${KNOWN_SPAN_CLASS}`);
      if (knownSpan) {
        const direct = normalizeExactWord(knownSpan.textContent);
        if (isValidExactSingleWord(direct)) return direct;
      }
    }

    let textNode = null;
    let offset = 0;

    if (typeof document.caretRangeFromPoint === "function") {
      const range = document.caretRangeFromPoint(clientX, clientY);
      if (range && range.startContainer && range.startContainer.nodeType === Node.TEXT_NODE) {
        textNode = range.startContainer;
        offset = range.startOffset;
      }
    } else if (typeof document.caretPositionFromPoint === "function") {
      const pos = document.caretPositionFromPoint(clientX, clientY);
      if (pos && pos.offsetNode && pos.offsetNode.nodeType === Node.TEXT_NODE) {
        textNode = pos.offsetNode;
        offset = pos.offset;
      }
    }

    if (!textNode || hasSkippableAncestor(textNode)) return "";
    const str = textNode.textContent || "";
    if (!str) return "";

    const isWordChar = (ch) => /[A-Za-z'-]/.test(ch);
    let idx = Math.min(offset, str.length - 1);
    if (idx < 0) return "";
    if (!isWordChar(str[idx]) && idx > 0 && isWordChar(str[idx - 1])) {
      idx -= 1;
    }
    if (!isWordChar(str[idx])) return "";

    let start = idx;
    let end = idx;
    while (start > 0 && isWordChar(str[start - 1])) start -= 1;
    while (end < str.length && isWordChar(str[end])) end += 1;

    const extracted = normalizeExactWord(str.slice(start, end));
    return isValidExactSingleWord(extracted) ? extracted : "";
  }

  function submitCapture(sendImmediately) {
    if (isSubmitting || !cardEl) return;
    const termInput = cardEl.querySelector("[data-sm-term-input]");
    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");
    const queueBtn = cardEl.querySelector('[data-sm-send="queue"]');
    const ankiBtn = cardEl.querySelector('[data-sm-send="anki"]');

    const term = termInput.value.replace(/\s+/g, " ").trim();
    const sentence = sentenceInput.value.replace(/\s+/g, " ").trim();
    if (!term || !sentence) {
      setFeedback("warning", "Selecione uma palavra-chave e verifique a frase de contexto.");
      return;
    }

    isSubmitting = true;
    queueBtn.disabled = true;
    ankiBtn.disabled = true;
    const activeBtn = sendImmediately ? ankiBtn : queueBtn;
    const origText = activeBtn.textContent;
    activeBtn.textContent = sendImmediately ? "Enviando ao Anki..." : "Salvando...";
    setFeedback("", "");

    const payload = {
      term,
      sentence,
      card_mode: currentCardMode,
      source_url: window.location.href || "",
      source_title: document.title || "",
      translation_override: selectedExampleTranslationOverride || "",
      send_immediately: Boolean(sendImmediately)
    };

    chrome.runtime.sendMessage({ type: "SM_CAPTURE", payload }, (response) => {
      isSubmitting = false;
      queueBtn.disabled = false;
      ankiBtn.disabled = false;
      activeBtn.textContent = origText;

      if (chrome.runtime.lastError || !response) {
        setFeedback(
          "error",
          "Não foi possível comunicar com a extensão. Recarregue a página e verifique se o Sentence Miner está aberto."
        );
        return;
      }

      if (!response.ok) {
        setFeedback("error", escapeHtml(response.error || "Falha ao enviar para o Sentence Miner."));
        return;
      }

      const d = response.data || {};
      const transHtml = d.translation
        ? `<div style="margin-top:4px;"><strong>PT:</strong> ${escapeHtml(d.translation)}</div>`
        : "";
      const defHtml = d.definition
        ? `<div style="margin-top:2px;"><strong>EN:</strong> ${escapeHtml(d.definition)}</div>`
        : "";

      if (highlightEnabled) {
        refreshPageHighlightState(true, true);
      }

      if (d.warning) {
        setFeedback("warning", `⚠️ ${escapeHtml(d.warning)}${transHtml}${defHtml}`);
        return;
      }

      const headline = d.sent_to_anki
        ? `⚡ Enviado direto ao Anki (${escapeHtml(d.anki_model || currentCardMode)})!`
        : `✓ Adicionado à Fila de Pendentes (#${escapeHtml(d.id)})!`;
      setFeedback("success", `<strong>${headline}</strong>${transHtml}${defHtml}`);
    });
  }

  function isIgnoredTarget(target) {
    if (!target) return false;
    if (hostEl && (target === hostEl || hostEl.contains(target))) return true;
    if (target.tagName === "INPUT" && target.type === "password") return true;
    return false;
  }

  // Alt + Click shortcut directly on page text (skipping editable fields, buttons, and links)
  document.addEventListener(
    "click",
    async (event) => {
      if (!event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
        return;
      }
      if (isInteractiveElementOrAncestor(event.target, event)) {
        return;
      }
      const word = getWordAtPoint(event.clientX, event.clientY, event.target);
      if (!word) return;

      event.preventDefault();
      event.stopPropagation();
      hideAll();

      await ensureKnownWordsLoaded(false);
      const alreadyKnown = pageKnownWordsSet.has(word);
      toggleKnownWordViaBackground(word, !alreadyKnown, { closeCardOnMark: false });
    },
    true
  );

  document.addEventListener("mouseup", (event) => {
    if (event.button !== 0 || event.altKey) return;
    if (isIgnoredTarget(event.target)) return;

    setTimeout(() => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed) {
        hideTrigger();
        return;
      }
      const text = sel.toString().replace(/\s+/g, " ").trim();
      if (text.length < 1 || text.length > 2500) {
        hideTrigger();
        return;
      }
      try {
        const range = sel.getRangeAt(0);
        const rect = range.getBoundingClientRect();
        if (!rect || (rect.width === 0 && rect.height === 0)) {
          hideTrigger();
          return;
        }
        currentSelectionText = text;
        currentSelectionRect = rect;
        showTriggerNearRect(rect);
      } catch (_err) {
        hideTrigger();
      }
    }, 10);
  });

  document.addEventListener("mousedown", (event) => {
    if (hostEl && (event.target === hostEl || event.composedPath().includes(hostEl))) {
      return;
    }
    hideAll();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      hideAll();
    }
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (!message || typeof message !== "object") return;

    if (message.type === "SM_OPEN_CLIPPER") {
      const sel = window.getSelection();
      const selText = sel ? sel.toString() : "";
      const text = (message.text || selText || "").replace(/\s+/g, " ").trim();
      let rect = null;
      try {
        if (sel && !sel.isCollapsed && sel.rangeCount > 0) {
          rect = sel.getRangeAt(0).getBoundingClientRect();
        }
      } catch (_err) {
        rect = null;
      }
      if (text) {
        openClipperCard(text, rect);
      }
      return;
    }

    if (message.type === "SM_KNOWN_WORDS_UPDATED") {
      if (Array.isArray(message.known_words)) {
        pageKnownWordsSet = new Set(
          message.known_words.map((w) => String(w || "").trim().toLowerCase()).filter(Boolean)
        );
      } else if (message.word) {
        const norm = normalizeExactWord(message.word);
        if (message.action === "removed") {
          pageKnownWordsSet.delete(norm);
        } else if (norm) {
          pageKnownWordsSet.add(norm);
        }
      }
      lexicalSyncedOnce = true;
      reapplyPageHighlightsFromMemory();
      syncPopoverKnownButton();
      return;
    }

    if (message.type === "SM_KNOWN_WORD_RESULT") {
      if (!message.ok) {
        showPageToast(
          message.error || "Falha ao marcar palavra como conhecida.",
          message.offline ? "warning" : "error"
        );
        return;
      }
      const savedWord = message.word || "";
      if (Array.isArray(message.known_words)) {
        pageKnownWordsSet = new Set(message.known_words);
      } else if (savedWord) {
        pageKnownWordsSet.add(savedWord);
      }
      lexicalSyncedOnce = true;
      reapplyPageHighlightsFromMemory();
      syncPopoverKnownButton();
      showPageToast(`Palavra '${savedWord}' salva como conhecida`, "success");
      return;
    }

    if (message.type === "SM_BULK_KNOWN_RESULT") {
      if (!message.ok) {
        showPageToast(
          message.error || "Falha ao marcar palavras como conhecidas.",
          message.offline ? "warning" : "error"
        );
        return;
      }
      if (Array.isArray(message.known_words)) {
        pageKnownWordsSet = new Set(message.known_words);
      } else if (Array.isArray(message.words)) {
        message.words.forEach((w) => pageKnownWordsSet.add(w));
      }
      lexicalSyncedOnce = true;
      reapplyPageHighlightsFromMemory();
      syncPopoverKnownButton();
      const addedCount = Number(message.added_count || 0);
      const processedCount = Number(message.words_processed || 0);
      const msg =
        addedCount > 0
          ? `${addedCount} palavra(s) adicionada(s) ao vocabulário conhecido`
          : `Todas as ${processedCount} palavras já estavam no vocabulário conhecido`;
      showPageToast(msg, "success");
    }
  });

  initOptionalPageHighlighting();
})();
