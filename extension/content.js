(() => {
  if (window.__SM_CLIPPER_INITIALIZED__) return;
  window.__SM_CLIPPER_INITIALIZED__ = true;

  const STORAGE_MODE_KEY = "sm_card_mode";
  const STORAGE_HIGHLIGHT_KEY = "sm_highlight_known";
  const STORAGE_KNOWN_CACHE_KEY = "sm_known_words_cache";
  const STORAGE_THEME_MODE_KEY = "sm_theme_mode";
  const STORAGE_OVERLAY_ENABLED_KEY = "sm_cinema_overlay_enabled";
  const STORAGE_OVERLAY_SHOW_PT_KEY = "sm_cinema_show_pt";
  const STORAGE_OVERLAY_KNOWN_PILLS_KEY = "sm_cinema_highlight_known";
  const HOST_ID = "sm-clipper-shadow-host";
  const OVERLAY_HOST_ID = "sm-video-overlay-host";
  const OVERLAY_ACTIVE_HTML_CLASS = "sm-video-overlay-active";
  const KNOWN_SPAN_CLASS = "sm-known-word";
  const XRAY_SPAN_CLASS = "sm-xray-unknown";

  let themeModePreference = "auto"; // "auto" | "light" | "dark"
  let cinemaOverlayEnabled = true;
  const darkMediaQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function resolveEffectiveTheme() {
    if (themeModePreference === "dark") return "dark";
    if (themeModePreference === "light") return "light";
    return darkMediaQuery && darkMediaQuery.matches ? "dark" : "light";
  }

  function applyThemeToAllExtensionRoots() {
    const effective = resolveEffectiveTheme();
    if (hostEl) hostEl.setAttribute("data-sm-theme", effective);
    const ovHost = document.getElementById(OVERLAY_HOST_ID);
    if (ovHost) ovHost.setAttribute("data-sm-theme", effective);
  }

  if (darkMediaQuery) {
    const onSysThemeChange = () => {
      if (themeModePreference === "auto") {
        applyThemeToAllExtensionRoots();
      }
    };
    if (typeof darkMediaQuery.addEventListener === "function") {
      darkMediaQuery.addEventListener("change", onSysThemeChange);
    } else if (typeof darkMediaQuery.addListener === "function") {
      darkMediaQuery.addListener(onSysThemeChange);
    }
  }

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

  const WORD_SPLIT_RE = /([\p{L}]+(?:['’-][\p{L}]+)*)/gu;
  const WORD_EXACT_RE = /^[\p{L}]+(?:['’-][\p{L}]+)*$/u;
  const BULK_WORD_TOKEN_RE = /[\p{L}]+(?:['’-][\p{L}]+)*/gu;

  let hostEl = null;
  let shadowRoot = null;
  let triggerBtn = null;
  let cardEl = null;
  let hoverTooltipEl = null;
  let toastContainerEl = null;

  let currentSelectionText = "";
  let currentSelectionRect = null;
  let currentSourceUrlOverride = "";
  let currentCardMode = "shangrila";
  let currentTokens = [];
  let selectedIndices = new Set();
  let isSubmitting = false;
  let isTogglingKnown = false;
  let isBulkMarkingKnown = false;
  let selectedExampleTranslationOverride = "";
  let examplesRequestSeq = 0;
  let cardFalseFriendSeq = 0;
  let highlightEnabled = false;
  let xrayEnabled = false;
  let xrayStats = { unknownCount: 0, totalUnique: 0, comprehensionPct: 0 };
  let lexicalSyncedOnce = false;
  let pageKnownWordsSet = new Set();
  let pageCommonWordsSet = new Set();
  const quickLookupCache = new Map();
  let altHoverTimer = null;
  let altHoverSeq = 0;
  let lastHoveredWord = "";
  let isPointerInsideHoverTooltip = false;

  let siteDisabled = false;
  let desktopTargetLang = "en";
  let tabLang = "";
  let detectedLang = "";
  let detectedLangConfidence = 0;
  let activeTargetLang = "en";
  let pageFalseFriendsMap = {};
  let langBannerIgnored = false;
  let langBannerDismissedCode = "";
  let langBannerEl = null;

  function getEffectiveTabLang() {
    return tabLang || detectedLang || desktopTargetLang || activeTargetLang || "en";
  }

  const EXT_LANG_NAMES = {
    en: "Inglês", es: "Espanhol", fr: "Francês", de: "Alemão", it: "Italiano",
    ru: "Russo", ko: "Coreano", nl: "Holandês", pl: "Polonês", ja: "Japonês", zh: "Chinês", pt: "Português",
  };

  function normalizeExactWord(rawWord) {
    return String(rawWord || "")
      .replace(/’/g, "'")
      .trim()
      .toLowerCase()
      .replace(/^[^\p{L}'-]+|[^\p{L}'-]+$/gu, "");
  }

  function isValidExactSingleWord(word) {
    return (
      typeof word === "string" &&
      word.length >= 1 &&
      !/\s/.test(word) &&
      /\p{L}/u.test(word) &&
      !/\d/.test(word)
    );
  }

  let langDetectCaptionBuffer = [];

  function clearEl(el) {
    while (el && el.firstChild) el.removeChild(el.firstChild);
  }

  function clearLangDetectBuffer() {
    langDetectCaptionBuffer = [];
  }

  function isYoutubeUiCaptionNoise(text) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return true;
    const lower = clean.toLowerCase();
    if (
      /\b(clique\s+em|para\s+configura[çc][õo]es|click\s+(here|on|for)|for\s+settings|gerad[ao]s?\s+automaticamente|auto-?generated|subtitles\/cc)\b/i.test(
        lower
      )
    ) {
      return true;
    }
    const standaloneLangNames = new Set([
      "english", "inglês", "ingles",
      "french", "français", "francês", "frances",
      "german", "deutsch", "alemão", "alemao",
      "spanish", "español", "espanhol",
      "italian", "italiano",
      "portuguese", "português", "portugues",
      "russian", "русский", "russo",
      "korean", "한국어", "coreano",
      "japanese", "日本語", "japonês", "japones",
      "dutch", "nederlands", "holandês", "holandes",
      "polish", "polski", "polonês", "polones",
    ]);
    const stripped = lower.replace(/[\(\)\[\]\.:;!\?]/g, "").trim();
    if (standaloneLangNames.has(stripped)) {
      return true;
    }
    return false;
  }

  function pushCaptionToLangBuffer(text) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (isYoutubeUiCaptionNoise(clean)) return "";
    if (!langDetectCaptionBuffer.length || langDetectCaptionBuffer[langDetectCaptionBuffer.length - 1] !== clean) {
      langDetectCaptionBuffer.push(clean);
      if (langDetectCaptionBuffer.length > 3) {
        langDetectCaptionBuffer = langDetectCaptionBuffer.slice(-3);
      }
    }
    return langDetectCaptionBuffer.join(" ");
  }

  function detectContentLanguage(textSample, videoEl = null) {
    // (a) Check ONLY active showing video.textTracks language (never disabled track[0])
    try {
      if (videoEl && videoEl.textTracks && videoEl.textTracks.length) {
        for (let i = 0; i < videoEl.textTracks.length; i++) {
          const tr = videoEl.textTracks[i];
          if (tr && tr.language && tr.mode === "showing") {
            const code = String(tr.language).trim().toLowerCase().split("-")[0];
            if (code && /^[a-z]{2,3}$/.test(code) && code !== "und") {
              return { lang: code, confidence: 0.92 };
            }
          }
        }
      }
    } catch (_e) {
      // ignore
    }

    const rawInput = String(textSample || "").trim();
    if (videoEl && isYoutubeUiCaptionNoise(rawInput)) {
      return { lang: "", confidence: 0.0 };
    }
    const bufferedSample = videoEl ? pushCaptionToLangBuffer(rawInput) : rawInput;
    const sample = bufferedSample || rawInput;

    // (c) Script / Stopwords heuristic on sample text
    if (sample.length >= 8) {
      let cyr = 0, hangul = 0, kana = 0, cjk = 0, lat = 0;
      for (const ch of sample) {
        const cp = ch.codePointAt(0) || 0;
        if (cp >= 0x0400 && cp <= 0x04ff) cyr += 1;
        else if ((cp >= 0xac00 && cp <= 0xd7af) || (cp >= 0x1100 && cp <= 0x11ff)) hangul += 1;
        else if ((cp >= 0x3040 && cp <= 0x309f) || (cp >= 0x30a0 && cp <= 0x30ff)) kana += 1;
        else if (cp >= 0x4e00 && cp <= 0x9fff) cjk += 1;
        else if (/\p{L}/u.test(ch)) lat += 1;
      }
      if (cyr > lat && cyr >= 3) return { lang: "ru", confidence: 0.95 };
      if (hangul > lat && hangul >= 2) return { lang: "ko", confidence: 0.95 };
      if (kana > 0 && kana + cjk >= lat) return { lang: "ja", confidence: 0.95 };
      if (cjk > lat && cjk >= 2) return { lang: "zh", confidence: 0.9 };

      const toks = (sample.toLowerCase().match(BULK_WORD_TOKEN_RE) || []);
      const sw = {
        en: new Set(["the", "and", "is", "in", "to", "of", "that", "it", "for", "you", "with", "this", "have"]),
        es: new Set([
          "el", "la", "los", "las", "que", "de", "en", "un", "una", "por", "para", "con", "es", "sí", "si",
          "y", "hay", "sino", "más", "mas", "está", "esta", "este", "esto", "hace", "del", "al", "se",
          "su", "lo", "no", "me", "te", "le", "como", "pero", "todo", "muy", "qué", "ya", "entre",
          "sobre", "tiene", "son", "ser", "fue", "también", "porque",
        ]),
        fr: new Set(["le", "la", "les", "de", "des", "du", "un", "une", "et", "est", "dans", "pour", "pas", "avec", "je", "tu", "il", "elle", "qui", "nous", "vous", "mais"]),
        de: new Set(["der", "die", "das", "und", "ist", "ein", "eine", "nicht", "mit", "auf", "für", "zu", "ich", "er", "sie", "um", "auch", "wie", "aber"]),
        it: new Set(["il", "lo", "la", "gli", "di", "che", "è", "non", "un", "una", "per", "con", "sono"]),
        nl: new Set(["de", "het", "een", "van", "en", "in", "is", "op", "dat", "te", "voor", "met", "niet"]),
        pl: new Set(["w", "na", "z", "do", "nie", "się", "to", "jest", "że", "jak", "za", "ale", "tak"]),
        pt: new Set(["o", "a", "os", "as", "que", "de", "do", "da", "em", "um", "uma", "não", "para", "com"]),
      };
      const scores = { en: 0, es: 0, fr: 0, de: 0, it: 0, nl: 0, pl: 0, pt: 0 };
      toks.forEach((t) => {
        Object.keys(sw).forEach((k) => { if (sw[k].has(t)) scores[k] += 2; });
      });
      if (/[ñ¿¡]/i.test(sample)) scores.es += 5;
      if (/[áéíóú]/i.test(sample) && !/[çœàèêîôû]/i.test(sample)) scores.es += 2;
      if (/[ßäöü]/i.test(sample)) scores.de += 5;
      if (/[łąęśćźżń]/i.test(sample)) scores.pl += 4;
      if (/[çœàèêîôû]/i.test(sample) || /\b(?:d|l|j|qu|c|n|s|m|t)['’]/i.test(sample)) scores.fr += 3;
      if (/[ãõç]/i.test(sample)) scores.pt += 4;
      const ranked = Object.entries(scores).sort((a, b) => b[1] - a[1]);
      if (ranked[0][1] >= 4 && ranked[0][1] - ranked[1][1] >= 2) {
        return { lang: ranked[0][0], confidence: 0.78 };
      }
    }

    // (b) Fallback to document.documentElement.lang only on non-video web pages
    if (!videoEl) {
      const docLang = String((document.documentElement && document.documentElement.lang) || "")
        .trim()
        .toLowerCase()
        .split("-")[0];
      if (docLang && /^[a-z]{2,3}$/.test(docLang) && docLang !== "pt") {
        return { lang: docLang, confidence: 0.7 };
      }
    }
    return { lang: "", confidence: 0.0 };
  }

  function showLangDetectBanner(detectedLang) {
    if (langBannerIgnored || detectedLang === langBannerDismissedCode || detectedLang === activeTargetLang) {
      return;
    }
    if (
      langBannerEl &&
      langBannerEl.isConnected &&
      langBannerEl.style.display !== "none" &&
      langBannerEl.dataset.smLang === detectedLang
    ) {
      return;
    }
    const mountTarget = document.body || document.documentElement;
    if (!mountTarget) return;
    if (!langBannerEl) {
      langBannerEl = document.createElement("div");
      langBannerEl.id = "sm-lang-detect-toast";
      langBannerEl.style.cssText =
        "position:fixed !important;left:20px !important;bottom:20px !important;right:auto !important;" +
        "z-index:2147483647 !important;pointer-events:auto !important;box-sizing:border-box !important;" +
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif !important;" +
        "background:#0f172a !important;color:#f8fafc !important;border:1px solid #DF7337 !important;" +
        "border-radius:10px !important;padding:10px 12px !important;font-size:12.5px !important;" +
        "display:flex !important;align-items:center !important;gap:8px !important;flex-wrap:wrap !important;" +
        "box-shadow:0 8px 24px rgba(0,0,0,.35) !important;max-width:360px !important;";
      const stopBubble = (e) => {
        e.stopPropagation();
      };
      ["pointerdown", "mousedown", "mouseup", "click", "auxclick"].forEach((evtName) => {
        langBannerEl.addEventListener(evtName, stopBubble, { capture: false });
      });
      mountTarget.appendChild(langBannerEl);
    } else if (!langBannerEl.isConnected) {
      mountTarget.appendChild(langBannerEl);
    }
    langBannerEl.dataset.smLang = detectedLang;
    clearEl(langBannerEl);
    const langName = EXT_LANG_NAMES[detectedLang] || detectedLang.toUpperCase();
    const txt = document.createElement("span");
    txt.style.cssText = "color:#f8fafc !important;pointer-events:auto !important;";
    const isVideoCtx = Boolean(document.querySelector("video"));
    txt.textContent = isVideoCtx
      ? `Foi identificado um vídeo em ${langName}, alterar idioma alvo?`
      : `Esta página parece ser em ${langName}. Alterar idioma?`;
    langBannerEl.appendChild(txt);

    const switchBtn = document.createElement("button");
    switchBtn.type = "button";
    switchBtn.textContent = `Alterar para ${langName}`;
    switchBtn.style.cssText =
      "pointer-events:auto !important;cursor:pointer !important;z-index:2147483647 !important;position:relative !important;" +
      "background:#DF7337 !important;color:#fff !important;border:none !important;border-radius:6px !important;" +
      "padding:5px 9px !important;font-weight:700 !important;font-size:11.5px !important;";
    switchBtn.addEventListener("click", (e) => {
      switchBtn.disabled = true;
      tabLang = detectedLang;
      activeTargetLang = detectedLang;
      desktopTargetLang = detectedLang;
      if (langBannerEl) langBannerEl.style.setProperty("display", "none", "important");
      chrome.runtime.sendMessage({ type: "SET_TARGET_LANG", lang: detectedLang }, () => {
        if (chrome.runtime.lastError) {
          // Offline or background unavailable: tabLang is already updated locally
        }
        showPageToast(`Idioma alterado para ${langName}!`, "success");
      });
      e.stopPropagation();
    });
    langBannerEl.appendChild(switchBtn);

    const ignoreBtn = document.createElement("button");
    ignoreBtn.type = "button";
    ignoreBtn.textContent = "Ignorar";
    ignoreBtn.style.cssText =
      "pointer-events:auto !important;cursor:pointer !important;z-index:2147483647 !important;position:relative !important;" +
      "background:transparent !important;color:#94a3b8 !important;border:1px solid #475569 !important;" +
      "border-radius:6px !important;padding:5px 8px !important;font-size:11.5px !important;";
    ignoreBtn.addEventListener("click", (e) => {
      langBannerIgnored = true;
      langBannerDismissedCode = detectedLang;
      if (langBannerEl) langBannerEl.style.setProperty("display", "none", "important");
      e.stopPropagation();
    });
    langBannerEl.appendChild(ignoreBtn);
    langBannerEl.style.setProperty("display", "flex", "important");
  }

  function detectAndPromptLanguage(textSample, videoEl = null) {
    try {
      if (siteDisabled || langBannerIgnored) return;
      const det = detectContentLanguage(textSample, videoEl);
      if (det && det.lang && det.confidence >= 0.65 && det.lang !== "pt") {
        detectedLang = det.lang;
        detectedLangConfidence = det.confidence;
        if (det.lang !== getEffectiveTabLang()) {
          showLangDetectBanner(det.lang);
        }
      }
    } catch (err) {
      console.warn("[SentenceMiner] detectAndPromptLanguage error:", err);
    }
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
      if (norm && /\p{L}/u.test(norm)) {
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
                .map((w) => String(typeof w === "object" && w !== null ? w.word || "" : w || "").trim().toLowerCase())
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
    if (el.classList && (el.classList.contains(KNOWN_SPAN_CLASS) || el.classList.contains(XRAY_SPAN_CLASS))) return true;
    if (el.isContentEditable) return true;
    if (typeof el.getAttribute === "function") {
      const role = el.getAttribute("role");
      if (role === "button" || role === "textbox" || role === "combobox") return true;
    }
    return false;
  }

  function hasSkippableAncestor(node) {
    let cur = node.parentElement;
    if (cur && window.getComputedStyle) {
      try {
        const disp = window.getComputedStyle(cur).display || "";
        if (disp.includes("flex") || disp.includes("grid")) {
          return true;
        }
      } catch (_e) {}
    }
    while (cur) {
      if (isElementSkippable(cur)) return true;
      cur = cur.parentElement;
    }
    return false;
  }

  function isInteractiveElementOrAncestor(target, event = null) {
    if (!target) return true;
    const ovHost = document.getElementById(OVERLAY_HOST_ID);
    if (ovHost) {
      if (target === ovHost || (typeof ovHost.contains === "function" && ovHost.contains(target))) {
        return true;
      }
      if (event && typeof event.composedPath === "function" && event.composedPath().includes(ovHost)) {
        return true;
      }
    }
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
        const ffDesc = pageFalseFriendsMap && normalizedPart ? pageFalseFriendsMap[normalizedPart] : "";
        if (WORD_EXACT_RE.test(part) && ffDesc) {
          const span = document.createElement("span");
          span.className = "sm-false-friend";
          span.title = `⚠️ Falso cognato: '${part}' significa ${ffDesc}`;
          span.textContent = part;
          frag.appendChild(span);
        } else if (WORD_EXACT_RE.test(part) && pageKnownWordsSet.has(normalizedPart)) {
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
    const htmlLang = String(document.documentElement?.lang || "").trim().toLowerCase().split("-")[0];
    if (htmlLang === "pt") {
      clearPageKnownHighlights(false);
      return;
    }

    const ok = await ensureKnownWordsLoaded(forceRefresh);
    if (!ok && pageKnownWordsSet.size === 0) return;
    clearPageKnownHighlights(false);
    highlightKnownWordsOnPage();
  }

  function initOptionalPageHighlighting() {
    try {
      chrome.storage.local.get(
        [STORAGE_HIGHLIGHT_KEY, STORAGE_KNOWN_CACHE_KEY, STORAGE_THEME_MODE_KEY],
        (res) => {
          if (chrome.runtime.lastError) return;
          if (res && res[STORAGE_THEME_MODE_KEY]) {
            themeModePreference = res[STORAGE_THEME_MODE_KEY];
            applyThemeToAllExtensionRoots();
          }
          if (res && Array.isArray(res[STORAGE_KNOWN_CACHE_KEY])) {
            pageKnownWordsSet = new Set(
              res[STORAGE_KNOWN_CACHE_KEY]
                .map((w) => String(typeof w === "object" && w !== null ? w.word || "" : w || "").trim().toLowerCase())
                .filter(Boolean)
            );
          }
          const enabled = Boolean(res && res[STORAGE_HIGHLIGHT_KEY]);
          if (enabled) {
            refreshPageHighlightState(true, true);
          }
          chrome.runtime.sendMessage({ type: "GET_EXTENSION_STATE" }, (stResp) => {
            if (chrome.runtime.lastError || !stResp) return;
            if (stResp.target_lang) {
              activeTargetLang = String(stResp.target_lang).trim().toLowerCase();
            }
            if (Array.isArray(stResp.known_words) && stResp.known_words.length > 0) {
              pageKnownWordsSet = new Set(
                stResp.known_words
                  .map((w) => String(typeof w === "object" && w !== null ? w.word || "" : w || "").trim().toLowerCase())
                  .filter(Boolean)
              );
              lexicalSyncedOnce = true;
              if (highlightEnabled) {
                reapplyPageHighlightsFromMemory();
              }
            }
          });
        }
      );

      chrome.storage.onChanged.addListener((changes, areaName) => {
        if (areaName !== "local") return;
        if (changes[STORAGE_THEME_MODE_KEY]) {
          themeModePreference = changes[STORAGE_THEME_MODE_KEY].newValue || "auto";
          applyThemeToAllExtensionRoots();
        }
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
    hostEl.setAttribute("data-sm-theme", resolveEffectiveTheme());

    shadowRoot = hostEl.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = `
      :host {
        --sm-bg: #ffffff;
        --sm-surface: #f8fafc;
        --sm-surface-alt: #f1f5f9;
        --sm-text: #0f172a;
        --sm-text-muted: #64748b;
        --sm-border: #cbd5e1;
        --sm-border-soft: #e2e8f0;
        --sm-accent: #DF7337;
      }

      :host([data-sm-theme="dark"]) {
        --sm-bg: #0f172a;
        --sm-surface: #1e293b;
        --sm-surface-alt: #162033;
        --sm-text: #f8fafc;
        --sm-text-muted: #94a3b8;
        --sm-border: #334155;
        --sm-border-soft: #263348;
        --sm-accent: #DF7337;
      }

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
        background: var(--sm-bg);
        color: var(--sm-text);
        border: 1.5px solid var(--sm-accent);
        border-radius: 14px;
        padding: 14px 15px;
        box-shadow: 0 16px 40px rgba(15, 23, 42, 0.34), 0 4px 12px rgba(223, 115, 55, 0.16);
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
        color: var(--sm-text);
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
        background: var(--sm-surface);
        border: 1px solid var(--sm-border-soft);
        border-radius: 9px;
      }

      .sm-chip {
        background: var(--sm-bg);
        color: var(--sm-text);
        border: 1px solid var(--sm-border);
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
        background: rgba(223, 115, 55, 0.14);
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
        border: 1px solid var(--sm-border);
        border-radius: 8px;
        padding: 7px 9px;
        font-size: 12.5px;
        color: var(--sm-text);
        background: var(--sm-bg);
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

      .sm-false-friend-box {
        display: none;
        background: #fffbeb;
        color: #92400e;
        border: 1px solid #f59e0b;
        border-radius: 8px;
        padding: 6px 9px;
        font-size: 11.5px;
        font-weight: 600;
        line-height: 1.38;
      }

      /* Alt + Hover Instant Lookup Tooltip */
      .sm-hover-tooltip {
        position: fixed;
        z-index: 2147483647;
        pointer-events: auto;
        display: none;
        flex-direction: column;
        gap: 6px;
        width: 300px;
        max-width: calc(100vw - 20px);
        background: var(--sm-bg);
        color: var(--sm-text);
        border: 1.5px solid var(--sm-accent);
        border-radius: 12px;
        padding: 10px 12px;
        box-shadow: 0 14px 32px rgba(15, 23, 42, 0.34);
        font-size: 12px;
        line-height: 1.4;
      }

      .sm-ht-head {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 6px;
      }

      .sm-ht-word {
        font-size: 14px;
        font-weight: 800;
        color: var(--sm-text);
      }

      .sm-ht-ipa {
        font-size: 11.5px;
        color: var(--sm-text-muted);
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      }

      .sm-ht-pt {
        font-size: 12px;
        font-weight: 700;
        color: #df7337;
      }

      .sm-ht-def {
        font-size: 11.5px;
        color: var(--sm-text);
      }

      .sm-ht-actions {
        display: flex;
        align-items: center;
        gap: 6px;
        flex-wrap: wrap;
        margin-top: 2px;
      }

      .sm-ht-btn {
        border-radius: 7px;
        padding: 4px 8px;
        font-size: 11px;
        font-weight: 700;
        cursor: pointer;
        border: 1px solid var(--sm-border);
        background: var(--sm-surface);
        color: var(--sm-text);
      }

      .sm-ht-btn:hover {
        border-color: #df7337;
        background: #fff7ed;
      }

      .sm-ht-btn.primary {
        background: #df7337;
        border-color: #df7337;
        color: #ffffff;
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
            title="Marcar ou desmarcar só esta forma exata como conhecida (walk não marca walked)"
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
        <div class="sm-false-friend-box" data-sm-false-friend style="margin-top: 6px;"></div>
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

    hoverTooltipEl = document.createElement("div");
    hoverTooltipEl.className = "sm-hover-tooltip";
    hoverTooltipEl.addEventListener("mouseenter", () => {
      isPointerInsideHoverTooltip = true;
    });
    hoverTooltipEl.addEventListener("mouseleave", () => {
      isPointerInsideHoverTooltip = false;
      hideHoverTooltip();
    });
    hoverTooltipEl.addEventListener("mousedown", (ev) => ev.stopPropagation());

    toastContainerEl = document.createElement("div");
    toastContainerEl.className = "sm-toast-container";

    shadowRoot.appendChild(style);
    shadowRoot.appendChild(triggerBtn);
    shadowRoot.appendChild(cardEl);
    shadowRoot.appendChild(hoverTooltipEl);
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
      checkCardFalseFriend(termInput.value.trim());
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
      : `Salvar "${normalized}" como conhecida. Vale só esta forma exata (walk não marca walked)`;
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
        checkCardFalseFriend(combined);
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

  function hideHoverTooltip() {
    if (hoverTooltipEl) hoverTooltipEl.style.display = "none";
    lastHoveredWord = "";
  }

  function hideAll() {
    hideTrigger();
    hideCard();
    hideHoverTooltip();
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

  function checkCardFalseFriend(rawTerm) {
    if (!cardEl) return;
    const box = cardEl.querySelector("[data-sm-false-friend]");
    if (!box) return;
    const clean = String(rawTerm || "").replace(/\s+/g, " ").trim();
    if (!clean) {
      box.style.display = "none";
      box.textContent = "";
      return;
    }
    const seq = ++cardFalseFriendSeq;
    const cached = quickLookupCache.get(clean.toLowerCase());
    if (cached) {
      if (cached.false_friend_warning) {
        box.textContent = cached.false_friend_warning;
        box.style.display = "block";
      } else {
        box.style.display = "none";
      }
      return;
    }
    chrome.runtime.sendMessage({ type: "SM_QUICK_LOOKUP", word: clean, lang: getEffectiveTabLang() }, (resp) => {
      if (seq !== cardFalseFriendSeq || !cardEl) return;
      if (chrome.runtime.lastError || !resp || !resp.ok || !resp.data) {
        box.style.display = "none";
        return;
      }
      quickLookupCache.set(clean.toLowerCase(), resp.data);
      if (resp.data.false_friend_warning) {
        box.textContent = resp.data.false_friend_warning;
        box.style.display = "block";
      } else {
        box.style.display = "none";
      }
    });
  }

  async function openClipperCard(rawText, rect = null, options = {}) {
    const cleanText = String(rawText || "").replace(/\s+/g, " ").trim();
    if (!cleanText) return;

    ensureShadowUI();
    hideHoverTooltip();
    await loadStoredMode();
    ensureKnownWordsLoaded(false).then(() => {
      syncPopoverKnownButton();
    });
    hideTrigger();

    currentSourceUrlOverride = String((options && options.sourceUrl) || "").trim();

    const sentenceInput = cardEl.querySelector("[data-sm-sentence-input]");
    const termInput = cardEl.querySelector("[data-sm-term-input]");
    sentenceInput.value = cleanText;
    clearExamplesPanel();
    rebuildChips(cleanText, true);

    if (options && options.preselectWord) {
      const targetNorm = normalizeExactWord(options.preselectWord);
      const matchIdx = currentTokens.findIndex(
        (tok) => normalizeExactWord(tok.replace(/’/g, "'")) === targetNorm
      );
      if (matchIdx >= 0) {
        selectedIndices = new Set([matchIdx]);
        const chipsWrap = cardEl.querySelector("[data-sm-chips]");
        if (chipsWrap) {
          chipsWrap.querySelectorAll(".sm-chip").forEach((el, i) => {
            el.classList.toggle("selected", i === matchIdx);
          });
        }
        termInput.value = currentTokens[matchIdx];
        updateTermBadge(currentTokens[matchIdx]);
      } else if (targetNorm) {
        termInput.value = options.preselectWord;
        updateTermBadge(options.preselectWord);
      }
    }

    syncModeButtons();
    syncPopoverKnownButton();
    syncPopoverBulkKnownButton();
    setFeedback("", "");
    checkCardFalseFriend(termInput.value.trim());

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

    chrome.runtime.sendMessage({ type: "FETCH_REVERSO_EXAMPLES", term, lang: getEffectiveTabLang() }, (response) => {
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
      if (shouldMark) unwrapXrayWord(targetWord);
      syncPopoverKnownButton();

      if (response.queued_offline) {
        showPageToast(
          `🟠 Offline — '${targetWord}' salva na fila local (${response.queue_length || 1} pendente(s))`,
          "warning"
        );
        if (shouldMark && closeCardOnMark) hideAll();
      } else if (shouldMark) {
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
        uniqueWords.forEach((w) => unwrapXrayWord(w));
        syncPopoverKnownButton();

        const addedCount = Number(response.added_count || 0);
        const processedCount = Number(response.words_processed || uniqueWords.length);
        const msg = response.queued_offline
          ? `🟠 Offline — ${processedCount} palavra(s) na fila local (${response.queue_length || 1} ação pendente)`
          : addedCount > 0
            ? `${addedCount} palavra(s) adicionada(s) ao vocabulário conhecido`
            : `Todas as ${processedCount} palavras já estavam no vocabulário conhecido`;
        showPageToast(msg, response.queued_offline ? "warning" : "success");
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
      const xraySpan = targetEl.closest(`span.${XRAY_SPAN_CLASS}`);
      if (xraySpan) {
        const directX = normalizeExactWord(xraySpan.dataset.word || xraySpan.textContent);
        if (isValidExactSingleWord(directX)) return directX;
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
      source_url: currentSourceUrlOverride || window.location.href || "",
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
      const ffHtml = d.false_friend_warning
        ? `<div style="margin-top:4px;color:#92400e;"><strong>${escapeHtml(d.false_friend_warning)}</strong></div>`
        : "";

      if (highlightEnabled) {
        refreshPageHighlightState(true, true);
      }
      if (xrayEnabled && term) {
        unwrapXrayWord(normalizeExactWord(term));
      }

      if (d.warning) {
        setFeedback("warning", `⚠️ ${escapeHtml(d.warning)}${ffHtml}${transHtml}${defHtml}`);
        return;
      }

      const headline = d.sent_to_anki
        ? `⚡ Enviado direto ao Anki (${escapeHtml(d.anki_model || currentCardMode)})!`
        : `✓ Adicionado à Fila de Pendentes (#${escapeHtml(d.id)})!`;
      setFeedback("success", `<strong>${headline}</strong>${ffHtml}${transHtml}${defHtml}`);
    });
  }

  function isIgnoredTarget(target) {
    if (!target) return false;
    if (hostEl && (target === hostEl || hostEl.contains(target))) return true;
    const ovHost = document.getElementById(OVERLAY_HOST_ID);
    if (ovHost && (target === ovHost || ovHost.contains(target))) return true;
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

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== "object") return;

    if (message.type === "SM_TOGGLE_XRAY") {
      const targetState = typeof message.enabled === "boolean" ? message.enabled : !xrayEnabled;
      togglePageXrayScanner(targetState).then((res) => {
        if (typeof sendResponse === "function") sendResponse(res);
      });
      return true;
    }

    if (message.type === "SM_GET_XRAY_STATE") {
      if (typeof sendResponse === "function") {
        sendResponse({ enabled: xrayEnabled, ...xrayStats });
      }
      return false;
    }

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
        detectAndPromptLanguage(text, null);
      }
      return;
    }

    if (message.type === "SM_GET_TAB_LANG_DIAG") {
      const detectedOrSelected = tabLang || detectedLang || "";
      sendResponse({
        tab_lang: detectedOrSelected,
        desktop_target_lang: desktopTargetLang,
        confidence: detectedOrSelected ? (detectedLangConfidence || 0) : 0,
      });
      return;
    }

    if (message.type === "SM_SET_SITE_DISABLED") {
      siteDisabled = Boolean(message.disabled);
      if (siteDisabled) {
        try { setOvHtmlActive(false); } catch (_e) {}
        try {
          if (ovHostEl) ovHostEl.style.setProperty("display", "none", "important");
        } catch (_e) {}
        try { if (typeof clearPageXrayScanner === "function") clearPageXrayScanner(); } catch (_e) {}
        try { if (typeof clearPageKnownHighlights === "function") clearPageKnownHighlights(true); } catch (_e) {}
        try { if (langBannerEl) langBannerEl.style.display = "none"; } catch (_e) {}
        try { if (cardEl) cardEl.style.display = "none"; } catch (_e) {}
      } else {
        try { initOptionalPageHighlighting(); } catch (_e) {}
        try { initYoutubeIntegration(); } catch (_e) {}
        try { initUniversalVideoOverlay(); } catch (_e) {}
      }
      sendResponse({ ok: true, disabled: siteDisabled });
      return;
    }

    if (message.type === "SM_TARGET_LANG_UPDATED") {
      const next = String(message.target_lang || "en").trim().toLowerCase();
      desktopTargetLang = next;
      tabLang = next;
      activeTargetLang = next;
      quickLookupCache.clear();
      if (langBannerEl) langBannerEl.style.display = "none";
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
      if (message.word && message.action !== "removed") {
        unwrapXrayWord(normalizeExactWord(message.word));
      } else if (message.action === "bulk_added" && xrayEnabled) {
        pageKnownWordsSet.forEach((w) => unwrapXrayWord(w));
      }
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

  // --- C. Page i+1 X-Ray Scanner (🔍 Raio-X i+1 na Página / Alt+Shift+X) ---

  function extractSentenceAroundElement(el, fallbackWord = "") {
    if (!el) return fallbackWord;
    const block =
      el.closest("p, li, blockquote, h1, h2, h3, h4, td, dd, figcaption, div") || el.parentElement;
    const rawBlock = String((block && block.textContent) || fallbackWord || "")
      .replace(/\s+/g, " ")
      .trim();
    if (!rawBlock) return fallbackWord;
    if (rawBlock.length <= 220) return rawBlock;

    const sentences = rawBlock.split(/(?<=[.!?])\s+/);
    const low = String(fallbackWord || "").toLowerCase();
    const match = sentences.find((s) => low && s.toLowerCase().includes(low));
    return (match || rawBlock.slice(0, 220)).trim();
  }

  function clearPageXrayScanner() {
    const spans = document.querySelectorAll(`span.${XRAY_SPAN_CLASS}`);
    spans.forEach((span) => {
      const parent = span.parentNode;
      if (!parent) return;
      parent.replaceChild(document.createTextNode(span.textContent || ""), span);
      parent.normalize();
    });
    xrayEnabled = false;
    xrayStats = { unknownCount: 0, totalUnique: 0, comprehensionPct: 0 };
  }

  function unwrapXrayWord(normalizedWord) {
    if (!normalizedWord) return;
    const spans = document.querySelectorAll(`span.${XRAY_SPAN_CLASS}`);
    spans.forEach((span) => {
      if ((span.dataset.word || "").toLowerCase() === normalizedWord.toLowerCase()) {
        const parent = span.parentNode;
        if (!parent) return;
        parent.replaceChild(document.createTextNode(span.textContent || ""), span);
        parent.normalize();
      }
    });
  }

  async function runPageXrayScanner() {
    if (!document.body) return { enabled: false, ...xrayStats };
    clearPageXrayScanner();
    try {
      const sampleText = (document.body.innerText || "").replace(/\s+/g, " ").trim().slice(0, 1500);
      const htmlLang = String(document.documentElement?.lang || "").trim().toLowerCase().split("-")[0];
      if (htmlLang === "pt") {
        showPageToast("Raio-X i+1 ignorado: página em Português.", "info");
        return { enabled: false, ...xrayStats };
      }
      if (sampleText.length >= 20) {
        const det = detectContentLanguage(sampleText, null);
        if (det && det.lang === "pt" && det.confidence >= 0.65) {
          showPageToast("Raio-X i+1 ignorado: página em Português.", "info");
          return { enabled: false, ...xrayStats };
        }
        detectAndPromptLanguage(sampleText, null);
      } else if (htmlLang && /^[a-z]{2,3}$/.test(htmlLang) && htmlLang !== activeTargetLang && htmlLang !== "pt") {
        showLangDetectBanner(htmlLang);
      }
    } catch (_e) {}

    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, {
      acceptNode(node) {
        if (!node.nodeValue || !/[A-Za-z]/.test(node.nodeValue)) {
          return NodeFilter.FILTER_REJECT;
        }
        if (hasSkippableAncestor(node)) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      }
    });

    const textNodes = [];
    const maxNodes = 2500;
    const uniqueWordsSet = new Set();
    let cur;
    while ((cur = walker.nextNode()) && textNodes.length < maxNodes) {
      textNodes.push(cur);
      const matches = (cur.nodeValue || "").match(WORD_SPLIT_RE) || [];
      for (const m of matches) {
        const norm = normalizeExactWord(m.replace(/’/g, "'"));
        if (norm && /[a-zA-Z]/.test(norm)) {
          uniqueWordsSet.add(norm);
        }
      }
    }

    const uniqueWordsList = Array.from(uniqueWordsSet);
    if (!uniqueWordsList.length) {
      xrayEnabled = true;
      xrayStats = { unknownCount: 0, totalUnique: 0, comprehensionPct: 100 };
      showPageToast("🔍 Raio-X i+1: nenhuma palavra em inglês encontrada.", "info");
      return { enabled: true, ...xrayStats };
    }

    const scanResp = await new Promise((resolve) => {
      chrome.runtime.sendMessage({ type: "SM_PAGE_SCAN", words: uniqueWordsList }, (r) => {
        if (chrome.runtime.lastError || !r || !r.ok) {
          resolve(null);
          return;
        }
        resolve(r.data);
      });
    });

    if (!scanResp || scanResp.offline) {
      showPageToast("Não foi possível executar o Raio-X i+1 nesta página (backend offline).", "warning");
      return { enabled: false, ...xrayStats };
    }

    const unknownSet = new Set(
      (scanResp.unknown_words || []).map((w) => String(w || "").toLowerCase())
    );

    for (const textNode of textNodes) {
      if (!textNode.parentNode) continue;
      const raw = textNode.nodeValue || "";
      const parts = raw.split(WORD_SPLIT_RE);
      let hasUnknown = false;
      for (const part of parts) {
        if (!part || !WORD_EXACT_RE.test(part)) continue;
        const norm = normalizeExactWord(part.replace(/’/g, "'"));
        if (norm && unknownSet.has(norm)) {
          hasUnknown = true;
          break;
        }
      }
      if (!hasUnknown) continue;

      const frag = document.createDocumentFragment();
      for (const part of parts) {
        if (!part) continue;
        const norm = WORD_EXACT_RE.test(part) ? normalizeExactWord(part.replace(/’/g, "'")) : "";
        if (norm && unknownSet.has(norm)) {
          const span = document.createElement("span");
          span.className = `${XRAY_SPAN_CLASS} sm-xray-word`;
          span.style.cssText =
            "display:inline !important;width:auto !important;height:auto !important;float:none !important;" +
            "margin:0 !important;padding:0 2px !important;font-size:inherit !important;font-weight:inherit !important;" +
            "line-height:inherit !important;vertical-align:baseline !important;border-radius:3px !important;";
          span.dataset.word = norm;
          span.title = "Clique para capturar card · Alt+Clique marca como conhecida";
          span.textContent = part;
          frag.appendChild(span);
        } else {
          frag.appendChild(document.createTextNode(part));
        }
      }
      textNode.parentNode.replaceChild(frag, textNode);
    }

    xrayEnabled = true;
    xrayStats = {
      unknownCount: unknownSet.size,
      totalUnique: Number(scanResp.total_unique || uniqueWordsList.length),
      comprehensionPct: Number(scanResp.comprehension_pct || 0)
    };
    showPageToast(
      `🔍 Raio-X i+1 ativo: ${Math.round(xrayStats.comprehensionPct)}% compreendido · ${xrayStats.unknownCount} palavra(s) desconhecida(s)`,
      "info"
    );
    return { enabled: true, ...xrayStats };
  }

  async function togglePageXrayScanner(forceState = null) {
    const next = forceState === null ? !xrayEnabled : Boolean(forceState);
    if (!next) {
      clearPageXrayScanner();
      showPageToast("Raio-X i+1 desativado nesta aba.", "info");
      return { enabled: false, ...xrayStats };
    }
    return await runPageXrayScanner();
  }

  // Click handler for X-Ray underlined unknown words
  document.addEventListener("click", (ev) => {
    if (!xrayEnabled || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    if (isIgnoredTarget(ev.target)) return;
    const xrayEl = ev.target && typeof ev.target.closest === "function"
      ? ev.target.closest(`span.${XRAY_SPAN_CLASS}`)
      : null;
    if (!xrayEl) return;
    if (window.getSelection && window.getSelection().toString().trim().length > 0) return;

    ev.preventDefault();
    ev.stopPropagation();
    const word = xrayEl.dataset.word || xrayEl.textContent || "";
    const sentence = extractSentenceAroundElement(xrayEl, word);
    openClipperCard(sentence, xrayEl.getBoundingClientRect(), { preselectWord: word });
  });

  // Fallback keyboard shortcut Alt + Shift + X inside page
  document.addEventListener("keydown", (ev) => {
    if (ev.altKey && ev.shiftKey && !ev.ctrlKey && !ev.metaKey && (ev.key === "X" || ev.key === "x")) {
      ev.preventDefault();
      togglePageXrayScanner(null);
    }
  });

  // --- D. Instant Lookup (Alt + Hover with 250ms debounce) ---

  function speakWordFallback(word) {
    try {
      if ("speechSynthesis" in window) {
        window.speechSynthesis.cancel();
        const utt = new SpeechSynthesisUtterance(word);
        utt.lang = "en-US";
        window.speechSynthesis.speak(utt);
      }
    } catch (_err) {
      // ignore
    }
  }

  function playHoverWordAudio(word) {
    chrome.runtime.sendMessage({ type: "SM_FETCH_TTS_AUDIO", text: word }, (resp) => {
      if (!chrome.runtime.lastError && resp && resp.ok && resp.dataUrl) {
        const audio = new Audio(resp.dataUrl);
        audio.play().catch(() => speakWordFallback(word));
        return;
      }
      speakWordFallback(word);
    });
  }

  function positionHoverTooltip(x, y) {
    if (!hoverTooltipEl) return;
    hoverTooltipEl.style.display = "flex";
    const r = hoverTooltipEl.getBoundingClientRect();
    const margin = 10;
    let left = x + 12;
    let top = y + 16;
    if (left + r.width > window.innerWidth - margin) {
      left = Math.max(margin, window.innerWidth - r.width - margin);
    }
    if (top + r.height > window.innerHeight - margin) {
      top = Math.max(margin, y - r.height - 12);
    }
    hoverTooltipEl.style.left = `${Math.round(left)}px`;
    hoverTooltipEl.style.top = `${Math.round(top)}px`;
  }

  function renderHoverTooltip(word, data, clientX, clientY, sourceTarget) {
    ensureShadowUI();
    if (!hoverTooltipEl) return;

    const ipaHtml = data && data.ipa ? `<span class="sm-ht-ipa">${escapeHtml(data.ipa)}</span>` : "";
    const ffHtml =
      data && data.false_friend_warning
        ? `<div class="sm-false-friend-box" style="display:block;">${escapeHtml(data.false_friend_warning)}</div>`
        : "";
    const ptHtml =
      data && data.term_translation
        ? `<div class="sm-ht-pt">🇧🇷 ${escapeHtml(data.term_translation)}</div>`
        : "";
    const defHtml =
      data && data.definition
        ? `<div class="sm-ht-def">${escapeHtml(data.definition)}</div>`
        : `<div class="sm-ht-def" style="color:#64748b;">Sem definição curta disponível.</div>`;

    hoverTooltipEl.innerHTML = `
      <div class="sm-ht-head">
        <span class="sm-ht-word">${escapeHtml(word)}</span>
        ${ipaHtml}
      </div>
      ${ffHtml}
      ${ptHtml}
      ${defHtml}
      <div class="sm-ht-actions">
        <button type="button" class="sm-ht-btn" data-ht-audio>🔊 Ouvir</button>
        <button type="button" class="sm-ht-btn primary" data-ht-capture>+ Capturar Card</button>
        <button type="button" class="sm-ht-btn" data-ht-known>✓ Já conheço</button>
      </div>
    `;

    hoverTooltipEl.querySelector("[data-ht-audio]")?.addEventListener("click", () => {
      playHoverWordAudio(word);
    });
    hoverTooltipEl.querySelector("[data-ht-capture]")?.addEventListener("click", () => {
      const sentence = extractSentenceAroundElement(sourceTarget, word);
      const rect = new DOMRect(clientX, clientY, 10, 18);
      hideHoverTooltip();
      openClipperCard(sentence, rect, { preselectWord: word });
    });
    hoverTooltipEl.querySelector("[data-ht-known]")?.addEventListener("click", () => {
      hideHoverTooltip();
      toggleKnownWordViaBackground(normalizeExactWord(word), true, { closeCardOnMark: false });
    });

    positionHoverTooltip(clientX, clientY);
  }

  document.addEventListener(
    "mousemove",
    (ev) => {
      if (!ev.altKey) {
        if (altHoverTimer) {
          clearTimeout(altHoverTimer);
          altHoverTimer = null;
        }
        if (!isPointerInsideHoverTooltip && hoverTooltipEl && hoverTooltipEl.style.display !== "none") {
          hideHoverTooltip();
        }
        return;
      }
      if (isIgnoredTarget(ev.target)) return;

      const x = ev.clientX;
      const y = ev.clientY;
      const target = ev.target;

      if (altHoverTimer) clearTimeout(altHoverTimer);
      altHoverTimer = setTimeout(() => {
        altHoverTimer = null;
        const word = getWordAtPoint(x, y, target);
        if (!word) return;
        if (word === lastHoveredWord && hoverTooltipEl && hoverTooltipEl.style.display !== "none") {
          return;
        }
        lastHoveredWord = word;
        const seq = ++altHoverSeq;

        if (quickLookupCache.has(word)) {
          renderHoverTooltip(word, quickLookupCache.get(word), x, y, target);
          return;
        }

        ensureShadowUI();
        hoverTooltipEl.innerHTML = `<div class="sm-ht-head"><span class="sm-ht-word">${escapeHtml(word)}</span><span class="sm-ht-ipa">consultando...</span></div>`;
        positionHoverTooltip(x, y);

        chrome.runtime.sendMessage({ type: "SM_QUICK_LOOKUP", word, lang: getEffectiveTabLang() }, (resp) => {
          if (seq !== altHoverSeq) return;
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            hoverTooltipEl.innerHTML = `<div class="sm-ht-head"><span class="sm-ht-word">${escapeHtml(word)}</span></div><div class="sm-ht-def" style="color:#92400e;">Sentence Miner offline — use + Capturar Card para enfileirar.</div><div class="sm-ht-actions"><button type="button" class="sm-ht-btn" data-ht-audio>🔊 Ouvir</button><button type="button" class="sm-ht-btn primary" data-ht-capture>+ Capturar Card</button></div>`;
            hoverTooltipEl.querySelector("[data-ht-audio]")?.addEventListener("click", () => speakWordFallback(word));
            hoverTooltipEl.querySelector("[data-ht-capture]")?.addEventListener("click", () => {
              const sentence = extractSentenceAroundElement(target, word);
              hideHoverTooltip();
              openClipperCard(sentence, new DOMRect(x, y, 10, 18), { preselectWord: word });
            });
            positionHoverTooltip(x, y);
            return;
          }
          quickLookupCache.set(word, resp.data);
          renderHoverTooltip(word, resp.data, x, y, target);
        });
      }, 250);
    },
    { passive: true }
  );

  // --- E. YouTube Integration (Action Bar Button + Interactive Captions) ---

  function isYoutubeHost() {
    return /(^|\.)youtube\.com$/i.test(window.location.hostname || "");
  }

  function buildYoutubeTimestampUrl(seconds) {
    try {
      const u = new URL(window.location.href);
      const sec = Math.max(0, Math.floor(Number(seconds) || 0));
      u.searchParams.set("t", `${sec}s`);
      return u.toString();
    } catch (_err) {
      return window.location.href || "";
    }
  }

  function detectYoutubeContentType() {
    try {
      if (window.location.hostname === "music.youtube.com") return "music";
      const genreMeta = document.querySelector('meta[itemprop="genre"]');
      if (genreMeta && /music/i.test(genreMeta.getAttribute("content") || "")) return "music";
      const titleEl =
        document.querySelector("ytd-watch-metadata h1 yt-formatted-string") ||
        document.querySelector("h1.ytd-watch-metadata");
      const titleTxt = String((titleEl && titleEl.textContent) || document.title || "");
      if (/\b(official\s*(music\s*)?video|lyrics?|official\s*audio|clip\s*officiel|videoclipe|mv|feat\.|ft\.)\b/i.test(titleTxt)) {
        return "music";
      }
      const descText = String((document.querySelector("ytd-watch-metadata #description-inner") || {}).textContent || "").slice(0, 600);
      if (/\b(provided to youtube by|auto-generated by youtube|music in this video)\b/i.test(descText)) {
        return "music";
      }
    } catch (_e) {}
    return "video";
  }

  function injectYoutubeStudyButton() {
    if (!isYoutubeHost()) return;
    if (!window.location.pathname.startsWith("/watch")) return;
    if (document.getElementById("sm-yt-music-import-btn")) return;

    const actionsContainer =
      document.querySelector("ytd-watch-metadata #actions #top-level-buttons-computed") ||
      document.querySelector("#actions-inner #top-level-buttons-computed") ||
      document.querySelector("#top-level-buttons-computed");
    if (!actionsContainer) return;

    const detectedType = detectYoutubeContentType();
    const btn = document.createElement("button");
    btn.id = "sm-yt-music-import-btn";
    btn.type = "button";
    btn.className = "sm-yt-study-btn";
    btn.textContent = detectedType === "music" ? "🎵 Estudar no SentenceMiner" : "🎬 Estudar no SentenceMiner";
    btn.title =
      detectedType === "music"
        ? "Importar áudio, capa e letra sincronizada desta música no Sentence Miner"
        : "Importar legendas sincronizadas deste vídeo para o Leitor Interativo do Sentence Miner";

    btn.addEventListener("click", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      if (btn.disabled) return;
      const contentType = detectYoutubeContentType();
      const ytTitleEl =
        document.querySelector("ytd-watch-metadata h1 yt-formatted-string") ||
        document.querySelector("h1.ytd-watch-metadata");
      const ytTitle = String((ytTitleEl && ytTitleEl.textContent) || document.title || "")
        .replace(/\s*-\s*YouTube\s*$/i, "")
        .trim();
      btn.disabled = true;
      btn.textContent = "⏳ Importando...";
      chrome.runtime.sendMessage(
        {
          type: "SM_IMPORT_YOUTUBE_MUSIC",
          url: window.location.href,
          contentType,
          lang: activeTargetLang,
          title: ytTitle,
        },
        (resp) => {
          btn.disabled = false;
          const resetLabel = contentType === "music" ? "🎵 Estudar no SentenceMiner" : "🎬 Estudar no SentenceMiner";
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            btn.textContent = resetLabel;
            showPageToast(
              (resp && resp.error) || "Erro ao importar vídeo no Sentence Miner.",
              resp && resp.offline ? "warning" : "error"
            );
            return;
          }
          const isVideo = resp.data && resp.data.content_type === "video";
          const title = (resp.data && resp.data.title) || (isVideo ? "Vídeo" : "Música");
          btn.textContent = "✓ Enviado ao SentenceMiner";
          showPageToast(
            isVideo
              ? `🎬 "${title}" importado para o Leitor Interativo (Vídeo)!`
              : `🎵 "${title}" importada para estudo no Sentence Miner!`,
            "success"
          );
          setTimeout(() => {
            btn.textContent = resetLabel;
          }, 4000);
        }
      );
    });

    actionsContainer.appendChild(btn);
  }

  function initYoutubeIntegration() {
    if (!isYoutubeHost()) return;

    injectYoutubeStudyButton();
    let ytInjectTimer = null;
    const observer = new MutationObserver(() => {
      if (ytInjectTimer) return;
      ytInjectTimer = setTimeout(() => {
        ytInjectTimer = null;
        injectYoutubeStudyButton();
      }, 450);
    });
    if (document.body) {
      observer.observe(document.body, { childList: true, subtree: true });
    }
    window.addEventListener("yt-navigate-finish", () => {
      setTimeout(injectYoutubeStudyButton, 600);
    });

    // Legacy YouTube native caption hover/click fallback (active only if Cinema Overlay is disabled)
    document.addEventListener(
      "mouseover",
      (ev) => {
        if (cinemaOverlayEnabled) return;
        const seg = ev.target && typeof ev.target.closest === "function"
          ? ev.target.closest(".ytp-caption-segment")
          : null;
        if (!seg) return;
        const video = document.querySelector("video.html5-main-video, video");
        if (video && !video.paused) {
          video.pause();
        }
      },
      true
    );

    document.addEventListener(
      "click",
      (ev) => {
        if (cinemaOverlayEnabled) return;
        const seg = ev.target && typeof ev.target.closest === "function"
          ? ev.target.closest(".ytp-caption-segment")
          : null;
        if (!seg) return;

        ev.preventDefault();
        ev.stopPropagation();

        const video = document.querySelector("video.html5-main-video, video");
        if (video && !video.paused) {
          video.pause();
        }
        const tsUrl = buildYoutubeTimestampUrl(video ? video.currentTime : 0);

        const captionContainer =
          seg.closest(".captions-text") ||
          seg.closest(".ytp-caption-window-bottom") ||
          seg.parentElement;
        const allSegs = captionContainer
          ? Array.from(captionContainer.querySelectorAll(".ytp-caption-segment"))
          : [seg];
        const fullCaption = allSegs
          .map((s) => (s.textContent || "").trim())
          .filter(Boolean)
          .join(" ")
          .replace(/\s+/g, " ")
          .trim();

        const clickedWord = getWordAtPoint(ev.clientX, ev.clientY, seg);
        if (fullCaption) {
          openClipperCard(fullCaption, seg.getBoundingClientRect(), {
            preselectWord: clickedWord || "",
            sourceUrl: tsUrl
          });
        }
      },
      true
    );
  }

  // --- F. Multi-Platform Interactive Video Subtitle Overlay (YouTube, Netflix, Prime Video, Disney+ & Universal HTML5 <video>) ---

  function stripVttTagsToPlainText(raw) {
    return String(raw || "")
      .replace(/<[^>]+>/g, " ")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/&#39;|&apos;/g, "'")
      .replace(/&nbsp;/g, " ")
      .replace(/\s+/g, " ")
      .trim();
  }

  function findLargestVisibleVideoEl() {
    const videos = Array.from(document.querySelectorAll("video"));
    let best = null;
    let bestArea = 0;
    for (let i = 0; i < videos.length; i++) {
      const v = videos[i];
      if (!v || !v.isConnected) continue;
      let rect = null;
      try {
        rect = v.getBoundingClientRect();
      } catch (_err) {
        continue;
      }
      if (!rect || rect.width < 180 || rect.height < 100) continue;
      try {
        const cs = window.getComputedStyle(v);
        if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) === 0) {
          continue;
        }
      } catch (_err) {
        // ignore
      }
      const area = rect.width * rect.height;
      if (area > bestArea) {
        bestArea = area;
        best = v;
      }
    }
    return best;
  }

  function findSuitablePlayerParent(videoEl) {
    if (!videoEl || !videoEl.parentElement) return null;
    let cur = videoEl.parentElement;
    let fallbackParent = cur;
    for (let depth = 0; depth < 6 && cur && cur !== document.body && cur !== document.documentElement; depth++) {
      try {
        const cs = window.getComputedStyle(cur);
        const rect = cur.getBoundingClientRect();
        if (rect.width >= 180 && rect.height >= 100) {
          fallbackParent = cur;
          if (cs.position === "relative" || cs.position === "absolute" || cs.position === "fixed") {
            return cur;
          }
        }
      } catch (_err) {
        // ignore
      }
      cur = cur.parentElement;
    }
    return fallbackParent && fallbackParent !== document.body && fallbackParent !== document.documentElement
      ? fallbackParent
      : videoEl.parentElement;
  }

  function readElementsJoinedText(nodeList) {
    if (!nodeList || !nodeList.length) return "";
    return Array.from(nodeList)
      .map((el) => (el && el.textContent ? el.textContent.trim() : ""))
      .filter(Boolean)
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
  }

  const VIDEO_ADAPTERS = {
    youtube: {
      id: "youtube",
      label: "YouTube",
      isDrm: false,
      matchHost: (host) => /(^|\.)youtube\.com$/i.test(host),
      isActivePage: () => window.location.pathname === "/watch",
      getPlayerContainer: () => document.getElementById("movie_player"),
      getVideo: () =>
        document.querySelector("#movie_player video.html5-main-video") ||
        document.querySelector("#movie_player video") ||
        document.querySelector("video"),
      getObserveRoot: (player) => player || document.getElementById("movie_player"),
      readDomCaptionText: (player) => {
        const root = player || document.getElementById("movie_player");
        if (!root) return "";
        const segs = root.querySelectorAll(".ytp-caption-window-container .ytp-caption-segment");
        const txt = readElementsJoinedText(segs);
        if (txt) return txt;
        return readElementsJoinedText(
          root.querySelectorAll(".ytp-caption-window-container .caption-visual-line")
        );
      },
      getSourceUrl: (video) => buildYoutubeTimestampUrl(video ? video.currentTime : 0),
      getSourceTitle: () => document.title || "YouTube"
    },
    netflix: {
      id: "netflix",
      label: "Netflix",
      isDrm: true,
      matchHost: (host) => /(^|\.)netflix\.com$/i.test(host),
      isActivePage: () =>
        window.location.pathname.startsWith("/watch") ||
        Boolean(document.querySelector(".watch-video--player-view")),
      getPlayerContainer: () =>
        document.querySelector(".watch-video--player-view") ||
        document.querySelector(".watch-video") ||
        findSuitablePlayerParent(document.querySelector("video")),
      getVideo: () =>
        document.querySelector(".watch-video--player-view video") ||
        document.querySelector("video"),
      getObserveRoot: (player) =>
        document.querySelector(".watch-video") || player || document.body,
      readDomCaptionText: () => {
        const containers = document.querySelectorAll(".player-timedtext .player-timedtext-text-container");
        if (containers.length) return readElementsJoinedText(containers);
        const spans = document.querySelectorAll(".player-timedtext span");
        return readElementsJoinedText(spans);
      },
      getSourceUrl: () => window.location.href,
      getSourceTitle: () => {
        const uiaTitle = document.querySelector('[data-uia="video-title"]');
        if (uiaTitle && uiaTitle.textContent && uiaTitle.textContent.trim()) {
          return uiaTitle.textContent.replace(/\s+/g, " ").trim();
        }
        const ellip = document.querySelector(".watch-video .ellipsize-text, .ellipsize-text");
        if (ellip && ellip.textContent && ellip.textContent.trim()) {
          return ellip.textContent.replace(/\s+/g, " ").trim();
        }
        return document.title || "Netflix";
      }
    },
    prime: {
      id: "prime",
      label: "Prime Video",
      isDrm: true,
      matchHost: (host) => /(^|\.)(primevideo\.com|amazon\.[a-z.]+)$/i.test(host),
      isActivePage: () =>
        Boolean(
          document.querySelector(
            ".webPlayerUIContainer, .atvwebplayersdk-overlays-container, .atvwebplayersdk-captions-overlay"
          )
        ) || Boolean(findLargestVisibleVideoEl()),
      getPlayerContainer: () =>
        document.querySelector(".webPlayerUIContainer") ||
        document.querySelector(".atvwebplayersdk-overlays-container") ||
        findSuitablePlayerParent(findLargestVisibleVideoEl()),
      getVideo: () =>
        document.querySelector(".webPlayerUIContainer video") || findLargestVisibleVideoEl(),
      getObserveRoot: (player) =>
        document.querySelector(".webPlayerUIContainer") || player || document.body,
      readDomCaptionText: () => {
        const texts = document.querySelectorAll(".atvwebplayersdk-captions-text");
        if (texts.length) return readElementsJoinedText(texts);
        const spans = document.querySelectorAll(".atvwebplayersdk-captions-overlay span");
        return readElementsJoinedText(spans);
      },
      getSourceUrl: () => window.location.href,
      getSourceTitle: () => {
        const mainTitle = document.querySelector(".atvwebplayersdk-title-text");
        const subTitle = document.querySelector(".atvwebplayersdk-subtitle-text");
        const parts = [
          mainTitle && mainTitle.textContent ? mainTitle.textContent.trim() : "",
          subTitle && subTitle.textContent ? subTitle.textContent.trim() : ""
        ].filter(Boolean);
        if (parts.length) return parts.join(" — ").replace(/\s+/g, " ").trim();
        return document.title || "Prime Video";
      }
    },
    disney: {
      id: "disney",
      label: "Disney+",
      isDrm: true,
      matchHost: (host) => /(^|\.)disneyplus\.com$/i.test(host),
      isActivePage: () =>
        Boolean(
          document.querySelector(
            ".btm-media-client-element, .dss-subtitle-renderer-wrapper"
          )
        ) || Boolean(findLargestVisibleVideoEl()),
      getPlayerContainer: () =>
        document.querySelector(".btm-media-client-element") ||
        document.querySelector(".btm-media-overlays-container") ||
        findSuitablePlayerParent(findLargestVisibleVideoEl()),
      getVideo: () =>
        document.querySelector(".btm-media-client-element video") || findLargestVisibleVideoEl(),
      getObserveRoot: (player) =>
        document.querySelector(".btm-media-client-element") || player || document.body,
      readDomCaptionText: () => {
        const cues = document.querySelectorAll(".dss-subtitle-renderer-cue");
        if (cues.length) return readElementsJoinedText(cues);
        const spans = document.querySelectorAll(".dss-subtitle-renderer-wrapper span");
        return readElementsJoinedText(spans);
      },
      getSourceUrl: () => window.location.href,
      getSourceTitle: () => {
        const titleEl = document.querySelector(".title-field");
        const subEl = document.querySelector(".subtitle-field");
        const parts = [
          titleEl && titleEl.textContent ? titleEl.textContent.trim() : "",
          subEl && subEl.textContent ? subEl.textContent.trim() : ""
        ].filter(Boolean);
        if (parts.length) return parts.join(" — ").replace(/\s+/g, " ").trim();
        return document.title || "Disney+";
      }
    },
    generic: {
      id: "generic",
      label: "Video",
      isDrm: false,
      matchHost: () => true,
      isActivePage: () => Boolean(findLargestVisibleVideoEl()),
      getPlayerContainer: () => findSuitablePlayerParent(findLargestVisibleVideoEl()),
      getVideo: () => findLargestVisibleVideoEl(),
      getObserveRoot: (player) => player || document.body,
      readDomCaptionText: () => "",
      getSourceUrl: () => window.location.href,
      getSourceTitle: () => document.title || window.location.hostname || "Video"
    }
  };

  function detectVideoAdapter() {
    const host = (window.location.hostname || "").toLowerCase();
    if (VIDEO_ADAPTERS.youtube.matchHost(host)) return VIDEO_ADAPTERS.youtube;
    if (VIDEO_ADAPTERS.netflix.matchHost(host)) return VIDEO_ADAPTERS.netflix;
    if (VIDEO_ADAPTERS.prime.matchHost(host)) return VIDEO_ADAPTERS.prime;
    if (VIDEO_ADAPTERS.disney.matchHost(host)) return VIDEO_ADAPTERS.disney;
    return VIDEO_ADAPTERS.generic;
  }

  function initUniversalVideoOverlay() {
    const adapter = detectVideoAdapter();

    let ovShowPt = false;
    let ovHighlightKnownPills = true;
    let ovAutoPausePerCue = false;

    let ovPlayerEl = null;
    let ovMountTargetEl = null;
    let ovHostEl = null;
    let ovShadowRoot = null;
    let ovWrapEl = null;
    let ovSubBoxEl = null;
    let ovControlsRowEl = null;
    let ovPtToggleBtnEl = null;
    let ovKnownToggleBtnEl = null;
    let ovAutoPauseBadgeEl = null;
    let ovSelectionBarEl = null;
    let ovEnLineEl = null;
    let ovPtLineEl = null;
    let ovPopoverEl = null;
    let ovToastEl = null;

    let ovCaptionObserver = null;
    let ovObservedRootEl = null;
    let ovObservedVideoEl = null;
    let ovMountRetryTimer = null;
    let ovHoverDebounceTimer = null;
    let ovResumeGraceTimer = null;
    let ovToastTimer = null;
    let ovLastHref = window.location.href;

    // Generic HTML5 textTracks & DOM caption tracking
    const ovBoundTracks = new WeakSet();
    const ovHiddenTrackOriginals = new WeakMap();
    const ovHiddenGenericNodes = new Set();
    let ovActiveTextTrackCueText = "";

    let ovCurrentSubtitle = "";
    let ovCurrentCueStart = 0;
    let ovCueHistory = [];
    let ovLastAutoPausedCue = "";

    // Explicit Hover-to-Pause / Hover-Out Play state
    let pausedByHover = false;
    let isPinned = false;
    let internalPauseFlag = false;
    let ovLookupSeq = 0;

    // Multi-word selection state inside subtitle
    let ovSelectedWordIndices = new Set();
    let ovCurrentWordSpans = [];
    let ovSelectedPhraseText = "";

    const ovKnownMap = new Map();
    const ovLookupCache = new Map();
    const ovSentencePtCache = new Map();
    const ovReversoCache = new Map();

    function isWatchPage() {
      return Boolean(adapter.isActivePage());
    }

    function getVideoEl() {
      return adapter.getVideo();
    }

    function getOverlaySourceUrl(video) {
      return adapter.getSourceUrl(video || getVideoEl());
    }

    function getOverlaySourceTitle() {
      return adapter.getSourceTitle();
    }

    function getFullscreenElement() {
      return (
        document.fullscreenElement ||
        document.webkitFullscreenElement ||
        document.mozFullScreenElement ||
        null
      );
    }

    function resolveOverlayMountTarget(playerEl) {
      const fsEl = getFullscreenElement();
      if (fsEl && fsEl.tagName !== "VIDEO") {
        if (playerEl && (fsEl === playerEl || fsEl.contains(playerEl))) {
          return playerEl;
        }
        return fsEl;
      }
      return playerEl;
    }

    function restoreHiddenGenericNodes() {
      ovHiddenGenericNodes.forEach((node) => {
        try {
          if (node && node.removeAttribute) {
            node.removeAttribute("data-sm-hidden-native-caption");
          }
        } catch (_err) {
          // ignore
        }
      });
      ovHiddenGenericNodes.clear();
    }

    function restoreNativeTextTracks(video) {
      const targetVideo = video || ovObservedVideoEl || getVideoEl();
      if (!targetVideo || !targetVideo.textTracks) return;
      try {
        for (let i = 0; i < targetVideo.textTracks.length; i++) {
          const track = targetVideo.textTracks[i];
          if (ovHiddenTrackOriginals.has(track)) {
            const origMode = ovHiddenTrackOriginals.get(track);
            if (track.mode === "hidden" && origMode === "showing") {
              track.mode = "showing";
            }
            ovHiddenTrackOriginals.delete(track);
          }
        }
      } catch (_err) {
        // ignore
      }
    }

    function syncVideoTextTracks(video) {
      if (!video || !video.textTracks) return;
      try {
        const tracks = video.textTracks;
        for (let i = 0; i < tracks.length; i++) {
          const track = tracks[i];
          const kind = String(track.kind || "").toLowerCase();
          if (kind && kind !== "subtitles" && kind !== "captions") continue;

          if (!ovBoundTracks.has(track)) {
            ovBoundTracks.add(track);
            track.addEventListener("cuechange", () => {
              ovActiveTextTrackCueText = readTextTracksCaptionText(video);
              onCaptionMutation();
            });
          }

          if (cinemaOverlayEnabled && isWatchPage()) {
            if (track.mode === "showing") {
              ovHiddenTrackOriginals.set(track, "showing");
              track.mode = "hidden";
            }
          } else if (ovHiddenTrackOriginals.has(track)) {
            const origMode = ovHiddenTrackOriginals.get(track);
            if (track.mode === "hidden" && origMode === "showing") {
              track.mode = "showing";
            }
            ovHiddenTrackOriginals.delete(track);
          }
        }
      } catch (_err) {
        // ignore cross-origin or browser-restricted textTracks
      }
    }

    function readTextTracksCaptionText(video) {
      if (!video || !video.textTracks) return "";
      const chunks = [];
      try {
        const tracks = video.textTracks;
        for (let i = 0; i < tracks.length; i++) {
          const track = tracks[i];
          const kind = String(track.kind || "").toLowerCase();
          if (kind && kind !== "subtitles" && kind !== "captions") continue;
          if (track.mode === "disabled") continue;
          const activeCues = track.activeCues;
          if (!activeCues || !activeCues.length) continue;
          for (let j = 0; j < activeCues.length; j++) {
            const cue = activeCues[j];
            const raw = cue && typeof cue.text === "string" ? cue.text : "";
            const cleaned = stripVttTagsToPlainText(raw);
            if (cleaned) chunks.push(cleaned);
          }
        }
      } catch (_err) {
        return "";
      }
      return chunks.join(" ").replace(/\s+/g, " ").trim();
    }

    function readGenericDomCaptionText(playerEl, videoEl) {
      const root = playerEl || document.body;
      if (!root || !videoEl) return "";
      let vRect = null;
      try {
        vRect = videoEl.getBoundingClientRect();
      } catch (_err) {
        return "";
      }
      if (!vRect || vRect.width < 120 || vRect.height < 80) return "";

      const candidates = root.querySelectorAll(
        '[class*="caption" i], [id*="caption" i], [class*="subtitle" i], [id*="subtitle" i], [data-testid*="subtitle" i], [data-testid*="caption" i]'
      );
      const matchedTexts = [];
      const currentMatchedNodes = new Set();

      for (let i = 0; i < candidates.length; i++) {
        const el = candidates[i];
        if (!el || !el.isConnected) continue;
        if (el.id === OVERLAY_HOST_ID || el.id === HOST_ID) continue;
        if (ovHostEl && (el === ovHostEl || ovHostEl.contains(el))) continue;
        if (el.closest(`#${OVERLAY_HOST_ID}, #${HOST_ID}`)) continue;

        const tag = (el.tagName || "").toUpperCase();
        if (
          tag === "BUTTON" ||
          tag === "INPUT" ||
          tag === "SELECT" ||
          tag === "OPTION" ||
          tag === "LABEL" ||
          tag === "UL" ||
          tag === "MENU" ||
          tag === "NAV" ||
          tag === "SCRIPT" ||
          tag === "STYLE"
        ) {
          continue;
        }
        if (el.closest("button, [role='menu'], [role='menuitem'], [role='listbox'], [role='dialog']")) {
          continue;
        }

        let rect = null;
        try {
          rect = el.getBoundingClientRect();
        } catch (_err) {
          continue;
        }
        if (!rect || rect.width < 10 || rect.height < 8) continue;
        if (rect.height > vRect.height * 0.55) continue;

        const overlaps =
          rect.right > vRect.left &&
          rect.left < vRect.right &&
          rect.bottom > vRect.top &&
          rect.top < vRect.bottom;
        if (!overlaps) continue;

        try {
          const cs = window.getComputedStyle(el);
          if (cs.display === "none" || cs.visibility === "hidden") continue;
        } catch (_err) {
          // ignore
        }

        let parentCaptured = false;
        currentMatchedNodes.forEach((existing) => {
          if (existing.contains(el)) parentCaptured = true;
        });
        if (parentCaptured) continue;

        const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
        if (!txt || txt.length > 280) continue;

        currentMatchedNodes.add(el);
        matchedTexts.push(txt);
      }

      ovHiddenGenericNodes.forEach((oldNode) => {
        if (!currentMatchedNodes.has(oldNode)) {
          try {
            oldNode.removeAttribute("data-sm-hidden-native-caption");
          } catch (_err) {
            // ignore
          }
          ovHiddenGenericNodes.delete(oldNode);
        }
      });
      currentMatchedNodes.forEach((node) => {
        if (!ovHiddenGenericNodes.has(node)) {
          try {
            node.setAttribute("data-sm-hidden-native-caption", "1");
            ovHiddenGenericNodes.add(node);
          } catch (_err) {
            // ignore
          }
        }
      });

      return matchedTexts.join(" ").replace(/\s+/g, " ").trim();
    }

    function showOvToast(msg) {
      if (!ovToastEl) return;
      ovToastEl.textContent = String(msg || "");
      ovToastEl.style.display = "block";
      if (ovToastTimer) clearTimeout(ovToastTimer);
      ovToastTimer = setTimeout(() => {
        if (ovToastEl) ovToastEl.style.display = "none";
      }, 2400);
    }

    function setOvHtmlActive(active) {
      document.documentElement.classList.toggle(OVERLAY_ACTIVE_HTML_CLASS, Boolean(active));
    }

    function bindVideoManualListeners() {
      const video = getVideoEl();
      if (!video || video === ovObservedVideoEl) {
        if (video) syncVideoTextTracks(video);
        return;
      }
      if (ovObservedVideoEl) {
        restoreNativeTextTracks(ovObservedVideoEl);
      }
      ovObservedVideoEl = video;
      video.addEventListener("pause", () => {
        if (!internalPauseFlag) pausedByHover = false;
      });
      video.addEventListener("play", () => {
        pausedByHover = false;
      });
      if (video.textTracks && typeof video.textTracks.addEventListener === "function") {
        video.textTracks.addEventListener("addtrack", () => {
          clearLangDetectBuffer();
          syncVideoTextTracks(video);
          onCaptionMutation();
        });
        video.textTracks.addEventListener("change", () => {
          clearLangDetectBuffer();
          syncVideoTextTracks(video);
          ovActiveTextTrackCueText = readTextTracksCaptionText(video);
          onCaptionMutation();
        });
      }
      syncVideoTextTracks(video);
    }

    function isInsideOvUI(node) {
      if (!node) return false;
      if (ovWrapEl && (node === ovWrapEl || ovWrapEl.contains(node))) return true;
      if (ovPopoverEl && (node === ovPopoverEl || ovPopoverEl.contains(node))) return true;
      return false;
    }

    function isHoveringOvUI() {
      try {
        const overWrap = Boolean(ovWrapEl && ovWrapEl.matches(":hover"));
        const overPop = Boolean(
          ovPopoverEl && ovPopoverEl.style.display !== "none" && ovPopoverEl.matches(":hover")
        );
        return overWrap || overPop;
      } catch (_err) {
        return false;
      }
    }

    function pauseForOvHover() {
      bindVideoManualListeners();
      const video = getVideoEl();
      if (!video) return;
      if (!pausedByHover && !video.paused) {
        pausedByHover = true;
        internalPauseFlag = true;
        video.pause();
        setTimeout(() => {
          internalPauseFlag = false;
        }, 80);
      }
    }

    function cancelOvResume() {
      if (ovResumeGraceTimer) {
        clearTimeout(ovResumeGraceTimer);
        ovResumeGraceTimer = null;
      }
    }

    function clearOvHoverDebounce() {
      if (ovHoverDebounceTimer) {
        clearTimeout(ovHoverDebounceTimer);
        ovHoverDebounceTimer = null;
      }
    }

    function scheduleOvHoverOutResume(relatedTarget = null) {
      if (isInsideOvUI(relatedTarget)) return;
      cancelOvResume();
      ovResumeGraceTimer = setTimeout(() => {
        ovResumeGraceTimer = null;
        if (isPinned || ovSelectedPhraseText || isHoveringOvUI()) return;
        hideOvPopover(false);
        if (pausedByHover) {
          pausedByHover = false;
          const video = getVideoEl();
          if (video && video.paused) {
            video.play().catch(() => {});
          }
        }
      }, 150);
    }

    function hideOvPopover(releasePin = true) {
      if (releasePin) isPinned = false;
      if (ovPopoverEl) ovPopoverEl.style.display = "none";
      if (ovEnLineEl) {
        ovEnLineEl
          .querySelectorAll(".sm-cue-word.sm-active")
          .forEach((el) => el.classList.remove("sm-active"));
      }
    }

    function getOvSelectedText() {
      let text = "";
      try {
        if (ovShadowRoot && typeof ovShadowRoot.getSelection === "function") {
          const sSel = ovShadowRoot.getSelection();
          if (sSel && !sSel.isCollapsed) {
            text = sSel.toString().replace(/\s+/g, " ").trim();
          }
        }
      } catch (_err) {
        // fallback to window.getSelection
      }
      if (!text && typeof window.getSelection === "function") {
        try {
          const wSel = window.getSelection();
          if (wSel && !wSel.isCollapsed) {
            text = wSel.toString().replace(/\s+/g, " ").trim();
          }
        } catch (_err) {
          // ignore
        }
      }
      return text;
    }

    function clearOvSelectionBar() {
      ovSelectedWordIndices.clear();
      ovSelectedPhraseText = "";
      ovCurrentWordSpans.forEach((sp) => sp.classList.remove("sm-selected-multi"));
      if (ovSelectionBarEl) {
        ovSelectionBarEl.style.display = "none";
        clearEl(ovSelectionBarEl);
      }
    }

    function renderOvSelectionBar(phraseText, anchorEl) {
      if (!ovSelectionBarEl) return;
      const clean = String(phraseText || "").replace(/\s+/g, " ").trim();
      const words = extractUniqueWords(clean);
      if (words.length < 2) {
        clearOvSelectionBar();
        return;
      }
      isPinned = true;
      ovSelectedPhraseText = clean;
      clearEl(ovSelectionBarEl);

      const badge = document.createElement("span");
      badge.className = "sm-sel-badge";
      badge.textContent = clean.length > 30 ? `${clean.slice(0, 30)}…` : clean;
      ovSelectionBarEl.appendChild(badge);

      const knownSelBtn = document.createElement("button");
      knownSelBtn.type = "button";
      knownSelBtn.className = "sm-sel-btn green";
      knownSelBtn.textContent = `✓ Conheço seleção`;
      knownSelBtn.title = `Marcar todas as ${words.length} palavras da seleção como conhecidas`;
      knownSelBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        knownSelBtn.disabled = true;
        chrome.runtime.sendMessage({ type: "MARK_BULK_KNOWN_WORDS", words }, (resp) => {
          knownSelBtn.disabled = false;
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            showOvToast("Erro ao salvar seleção como conhecida.");
            return;
          }
          words.forEach((w) => {
            ovKnownMap.set(w, true);
            pageKnownWordsSet.add(w);
            markWordKnownInOverlay(w);
          });
          showOvToast(
            resp.queued_offline
              ? `🟠 Offline — ${words.length} palavra(s) na fila local`
              : `✓ ${words.length} palavra(s) marcadas como conhecidas!`
          );
          clearOvSelectionBar();
          isPinned = false;
          scheduleOvHoverOutResume(null);
        });
      });

      const sendSelectionQuick = (mode, btnEl, label) => {
        btnEl.disabled = true;
        const orig = btnEl.textContent;
        btnEl.textContent = "Salvando...";
        const video = getVideoEl();
        const payload = {
          term: clean,
          sentence: ovCurrentSubtitle || clean,
          card_mode: mode,
          source_url: getOverlaySourceUrl(video),
          source_title: getOverlaySourceTitle(),
          translation_override: ovSentencePtCache.get((ovCurrentSubtitle || "").toLowerCase()) || "",
          send_immediately: false
        };
        chrome.runtime.sendMessage({ type: "SM_CAPTURE", payload }, (resp) => {
          btnEl.disabled = false;
          btnEl.textContent = orig;
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            showOvToast((resp && resp.error) || `Erro ao adicionar (${label}).`);
            return;
          }
          showOvToast(
            resp.queued_offline
              ? `🟠 Offline — ${label} na fila local`
              : `✓ "${clean}" adicionado à Fila (${label})!`
          );
        });
      };

      const shangrilaSelBtn = document.createElement("button");
      shangrilaSelBtn.type = "button";
      shangrilaSelBtn.className = "sm-sel-btn primary";
      shangrilaSelBtn.textContent = "+ Shangrila";
      shangrilaSelBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        sendSelectionQuick("shangrila", shangrilaSelBtn, "Shangrila");
      });

      const monoSelBtn = document.createElement("button");
      monoSelBtn.type = "button";
      monoSelBtn.className = "sm-sel-btn mono";
      monoSelBtn.textContent = "+ Monolíngue i+1";
      monoSelBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        sendSelectionQuick("monolingue", monoSelBtn, "Monolíngue i+1");
      });

      const reversoSelBtn = document.createElement("button");
      reversoSelBtn.type = "button";
      reversoSelBtn.className = "sm-sel-btn";
      reversoSelBtn.textContent = "🔍 Reverso";
      reversoSelBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        pauseForOvHover();
        const targetSpan = anchorEl || ovCurrentWordSpans[0] || ovEnLineEl;
        openOvWordPopover(clean, targetSpan, ovCurrentSubtitle, true, { autoOpenReverso: true });
      });

      const closeSelBtn = document.createElement("button");
      closeSelBtn.type = "button";
      closeSelBtn.className = "sm-sel-btn";
      closeSelBtn.textContent = "×";
      closeSelBtn.title = "Limpar seleção";
      closeSelBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        clearOvSelectionBar();
        isPinned = false;
        try {
          if (ovShadowRoot && typeof ovShadowRoot.getSelection === "function") {
            ovShadowRoot.getSelection().removeAllRanges();
          }
          if (window.getSelection) window.getSelection().removeAllRanges();
        } catch (_e) {
          // ignore
        }
        scheduleOvHoverOutResume(null);
      });

      ovSelectionBarEl.appendChild(knownSelBtn);
      ovSelectionBarEl.appendChild(shangrilaSelBtn);
      ovSelectionBarEl.appendChild(monoSelBtn);
      ovSelectionBarEl.appendChild(reversoSelBtn);
      ovSelectionBarEl.appendChild(closeSelBtn);
      ovSelectionBarEl.style.display = "flex";
    }

    function markWordKnownInOverlay(normWord) {
      if (!ovEnLineEl || !normWord) return;
      ovEnLineEl.querySelectorAll(".sm-cue-word").forEach((sp) => {
        if ((sp.dataset.norm || "") === normWord) {
          sp.classList.remove("sm-unknown", "sm-active");
          sp.classList.add("sm-known");
        }
      });
    }

    function stopYoutubeEventPropagation(el) {
      if (!el) return;
      ["click", "mousedown", "mouseup", "dblclick", "pointerdown"].forEach((evtName) => {
        el.addEventListener(evtName, (ev) => {
          ev.stopPropagation();
        });
      });
    }

    function applyHostPositionMode(mountTarget) {
      if (!ovHostEl || !mountTarget) return;
      let isStatic = false;
      try {
        const cs = window.getComputedStyle(mountTarget);
        isStatic = cs.position === "static";
      } catch (_err) {
        isStatic = false;
      }
      if (isStatic) {
        ovHostEl.setAttribute("data-sm-fixed-fallback", "1");
        ovHostEl.style.position = "fixed";
      } else {
        ovHostEl.removeAttribute("data-sm-fixed-fallback");
        ovHostEl.style.position = "absolute";
      }
    }

    function buildOvDom(targetPlayer) {
      const mountTarget = resolveOverlayMountTarget(targetPlayer);
      if (!mountTarget) return;

      // Preserve existing Shadow DOM & active popover seamlessly across Fullscreen / wrapper moves
      if (ovHostEl && ovShadowRoot) {
        ovPlayerEl = targetPlayer;
        ovHostEl.setAttribute("data-sm-theme", resolveEffectiveTheme());
        if (ovHostEl.parentElement !== mountTarget) {
          mountTarget.appendChild(ovHostEl);
        }
        ovMountTargetEl = mountTarget;
        applyHostPositionMode(mountTarget);
        bindVideoManualListeners();
        return;
      }

      teardownOvDom();

      ovPlayerEl = targetPlayer;
      ovMountTargetEl = mountTarget;
      ovHostEl = document.createElement("div");
      ovHostEl.id = OVERLAY_HOST_ID;
      ovHostEl.setAttribute("data-sm-theme", resolveEffectiveTheme());
      ovHostEl.style.position = "absolute";
      ovHostEl.style.bottom = "68px";
      ovHostEl.style.left = "50%";
      ovHostEl.style.transform = "translateX(-50%)";
      ovHostEl.style.zIndex = "2147483647";
      ovHostEl.style.pointerEvents = "auto";
      ovHostEl.style.display = "none";
      mountTarget.appendChild(ovHostEl);
      applyHostPositionMode(mountTarget);
      stopYoutubeEventPropagation(ovHostEl);

      ovShadowRoot = ovHostEl.attachShadow({ mode: "open" });

      const styleEl = document.createElement("style");
      styleEl.textContent = `
        :host {
          --sm-bg: #ffffff;
          --sm-surface: #f8fafc;
          --sm-surface-alt: #f1f5f9;
          --sm-text: #0f172a;
          --sm-text-muted: #475569;
          --sm-border: #cbd5e1;
          --sm-accent: #DF7337;
          --sm-sub-bg: rgba(248, 250, 252, 0.93);
          --sm-sub-bg-hover: rgba(255, 255, 255, 0.97);
          --sm-sub-border: rgba(148, 163, 184, 0.45);
          --sm-sub-text: #0f172a;
          --sm-sub-pt: #475569;
          --sm-known-bg: rgba(16, 185, 129, 0.16);
          --sm-known-border: rgba(16, 185, 129, 0.55);
          --sm-known-text: #065f46;
          --sm-pill-bg: rgba(15, 23, 42, 0.06);
          --sm-pill-text: #334155;
          --sm-pop-bg: rgba(255, 255, 255, 0.98);
          --sm-pop-sent-bg: #f1f5f9;
          --sm-pop-btn-known-bg: #ecfdf5;
          --sm-pop-btn-known-text: #065f46;
          --sm-pop-btn-mono-bg: #eef2ff;
          --sm-pop-btn-mono-text: #3730a3;
        }

        :host([data-sm-theme="dark"]) {
          --sm-bg: #0f172a;
          --sm-surface: #1e293b;
          --sm-surface-alt: #162033;
          --sm-text: #f8fafc;
          --sm-text-muted: #94a3b8;
          --sm-border: #334155;
          --sm-accent: #DF7337;
          --sm-sub-bg: rgba(15, 23, 42, 0.88);
          --sm-sub-bg-hover: rgba(15, 23, 42, 0.95);
          --sm-sub-border: rgba(148, 163, 184, 0.24);
          --sm-sub-text: #f8fafc;
          --sm-sub-pt: #cbd5e1;
          --sm-known-bg: rgba(16, 185, 129, 0.16);
          --sm-known-border: rgba(16, 185, 129, 0.45);
          --sm-known-text: #ecfdf5;
          --sm-pill-bg: rgba(255, 255, 255, 0.08);
          --sm-pill-text: #e2e8f0;
          --sm-pop-bg: rgba(15, 23, 42, 0.96);
          --sm-pop-sent-bg: rgba(255, 255, 255, 0.06);
          --sm-pop-btn-known-bg: rgba(16, 185, 129, 0.16);
          --sm-pop-btn-known-text: #86efac;
          --sm-pop-btn-mono-bg: rgba(99, 102, 241, 0.24);
          --sm-pop-btn-mono-text: #c7d2fe;
        }

        * {
          box-sizing: border-box;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
        }

        .sm-overlay-wrap {
          position: relative;
          max-width: min(88vw, 880px);
          display: flex;
          flex-direction: column;
          align-items: center;
          gap: 5px;
          pointer-events: auto;
          z-index: 10;
          user-select: text;
          -webkit-user-select: text;
        }

        .sm-sub-box {
          background: var(--sm-sub-bg, rgba(15, 23, 42, 0.88)) !important;
          backdrop-filter: blur(8px) !important;
          -webkit-backdrop-filter: blur(8px) !important;
          border: 1px solid var(--sm-sub-border, rgba(148, 163, 184, 0.28)) !important;
          border-radius: 12px !important;
          padding: 10px 16px 11px !important;
          box-shadow: 0 12px 32px rgba(0, 0, 0, 0.42) !important;
          display: flex !important;
          flex-direction: column !important;
          align-items: center !important;
          gap: 5px !important;
          visibility: visible !important;
          opacity: 1 !important;
          transition: border-color 0.15s ease, background 0.15s ease;
        }

        .sm-sub-box:hover {
          border-color: rgba(223, 115, 55, 0.72);
          background: var(--sm-sub-bg-hover);
        }

        .sm-controls-row {
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 6px;
          width: 100%;
          flex-wrap: wrap;
        }

        .sm-mini-pill {
          display: inline-flex;
          align-items: center;
          gap: 4px;
          padding: 2px 8px;
          border-radius: 999px;
          border: 1px solid var(--sm-sub-border);
          background: var(--sm-pill-bg);
          color: var(--sm-pill-text);
          font-size: 10.5px;
          font-weight: 700;
          cursor: pointer;
          user-select: none;
        }

        .sm-mini-pill:hover {
          border-color: #df7337;
          background: rgba(223, 115, 55, 0.2);
        }

        .sm-mini-pill.active {
          border-color: #df7337;
          background: rgba(223, 115, 55, 0.25);
          color: var(--sm-accent);
        }

        .sm-mini-pill.green-active {
          border-color: var(--sm-known-border);
          background: var(--sm-known-bg);
          color: var(--sm-known-text);
        }

        .sm-autopause-badge {
          display: none;
          align-items: center;
          padding: 2px 8px;
          border-radius: 999px;
          background: rgba(223, 115, 55, 0.24);
          border: 1px solid #df7337;
          color: var(--sm-accent);
          font-size: 10.5px;
          font-weight: 800;
          user-select: none;
        }

        .sm-selection-bar {
          display: none;
          align-items: center;
          justify-content: center;
          gap: 6px;
          flex-wrap: wrap;
          padding: 5px 8px;
          border-radius: 9px;
          background: var(--sm-surface-alt);
          border: 1px solid var(--sm-accent);
          margin-top: 2px;
        }

        .sm-sel-badge {
          font-size: 11px;
          font-weight: 800;
          color: var(--sm-accent);
          padding: 0 4px;
        }

        .sm-sel-btn {
          border-radius: 7px;
          padding: 3px 8px;
          font-size: 11px;
          font-weight: 700;
          cursor: pointer;
          border: 1px solid var(--sm-border);
          background: var(--sm-bg);
          color: var(--sm-text);
        }

        .sm-sel-btn.green {
          background: var(--sm-pop-btn-known-bg);
          color: var(--sm-pop-btn-known-text);
          border-color: var(--sm-known-border);
        }

        .sm-sel-btn.primary {
          background: #df7337;
          color: #ffffff;
          border-color: #df7337;
        }

        .sm-sel-btn.mono {
          background: var(--sm-pop-btn-mono-bg);
          color: var(--sm-pop-btn-mono-text);
          border-color: rgba(129, 140, 248, 0.55);
        }

        .sm-en-line {
          color: var(--sm-sub-text);
          font-size: clamp(18px, 2.2vw, 25px);
          font-weight: 600;
          line-height: 1.5;
          text-align: center;
          letter-spacing: -0.01em;
          user-select: text;
          -webkit-user-select: text;
        }

        .sm-cue-word {
          display: inline;
          border-radius: 5px;
          padding: 1px 4px;
          margin: 0 1px;
          cursor: pointer;
          user-select: text;
          -webkit-user-select: text;
          border: 1px solid transparent;
          transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
        }

        .sm-cue-word.sm-known {
          background: rgba(16, 185, 129, 0.18);
          border: 1px solid rgba(16, 185, 129, 0.45);
          color: var(--sm-known-text);
          border-radius: 5px;
          padding: 1px 5px;
        }
        .sm-cue-word.sm-false-friend {
          background: rgba(168, 85, 247, 0.24) !important;
          border: 1px solid rgba(192, 132, 252, 0.75) !important;
          border-bottom: 2px solid #c084fc !important;
          border-radius: 5px;
          padding: 1px 5px;
        }

        .sm-sub-box.sm-clean-known .sm-cue-word.sm-known {
          background: transparent;
          border-color: transparent;
          color: var(--sm-sub-text);
          padding: 1px 2px;
        }

        .sm-cue-word.sm-unknown {
          color: var(--sm-sub-text);
          border-bottom: 2px dotted #DF7337;
          border-radius: 4px;
          padding: 1px 3px;
        }

        .sm-cue-word:hover,
        .sm-cue-word.sm-active,
        .sm-cue-word.sm-selected-multi {
          background: #DF7337 !important;
          color: #ffffff !important;
          border-color: #DF7337 !important;
          border-bottom-color: #DF7337 !important;
          border-radius: 6px !important;
          font-weight: 600;
        }

        .sm-pt-line {
          display: none;
          color: var(--sm-sub-pt);
          font-size: clamp(12.5px, 1.35vw, 15.5px);
          font-weight: 500;
          line-height: 1.35;
          text-align: center;
          margin-top: 2px;
        }

        .sm-popover {
          position: absolute;
          bottom: calc(100% + 10px);
          left: 50%;
          transform: translateX(-50%);
          display: none;
          flex-direction: column;
          gap: 7px;
          width: 376px;
          max-width: min(92vw, 420px);
          max-height: 360px;
          overflow-y: auto;
          background: var(--sm-pop-bg);
          backdrop-filter: blur(8px);
          -webkit-backdrop-filter: blur(8px);
          color: var(--sm-text);
          border: 1.5px solid var(--sm-accent);
          border-radius: 12px;
          padding: 11px 13px;
          box-shadow: 0 18px 42px rgba(0, 0, 0, 0.52);
          pointer-events: auto;
          z-index: 25;
          font-size: 12.5px;
          line-height: 1.42;
        }

        .sm-popover::after {
          content: "";
          position: absolute;
          left: 0;
          right: 0;
          bottom: -14px;
          height: 14px;
        }

        .sm-pop-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 6px;
          flex-wrap: wrap;
        }

        .sm-pop-head-left {
          display: flex;
          align-items: baseline;
          gap: 7px;
          flex-wrap: wrap;
        }

        .sm-pop-word {
          font-size: 15.5px;
          font-weight: 800;
          color: var(--sm-text);
        }

        .sm-pop-ipa {
          font-size: 11.5px;
          color: var(--sm-text-muted);
          font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        }

        .sm-pop-head-right {
          display: flex;
          align-items: center;
          gap: 5px;
        }

        .sm-pop-icon-btn {
          background: var(--sm-surface-alt);
          color: var(--sm-text);
          border: 1px solid var(--sm-border);
          border-radius: 7px;
          padding: 3px 7px;
          font-size: 12px;
          font-weight: 700;
          cursor: pointer;
        }

        .sm-pop-icon-btn:hover {
          background: rgba(223, 115, 55, 0.25);
          border-color: #df7337;
        }

        .sm-pop-ff-badge {
          background: rgba(245, 158, 11, 0.2);
          color: #d97706;
          border: 1px solid #f59e0b;
          border-radius: 999px;
          padding: 1px 7px;
          font-size: 10.5px;
          font-weight: 800;
        }

        .sm-pop-ff-box {
          background: rgba(245, 158, 11, 0.14);
          color: #b45309;
          border: 1px solid rgba(245, 158, 11, 0.55);
          border-radius: 8px;
          padding: 5px 8px;
          font-size: 11.5px;
          font-weight: 600;
        }

        :host([data-sm-theme="dark"]) .sm-pop-ff-badge {
          color: #fcd34d;
        }

        :host([data-sm-theme="dark"]) .sm-pop-ff-box {
          color: #fde68a;
        }

        .sm-pop-term-pt {
          color: #df7337;
          font-size: 13.5px;
          font-weight: 700;
        }

        .sm-pop-def-en {
          color: var(--sm-text);
          font-size: 12px;
        }

        .sm-pop-sent-pt {
          color: var(--sm-text-muted);
          font-size: 11.5px;
          background: var(--sm-pop-sent-bg);
          border-left: 2.5px solid #df7337;
          border-radius: 5px;
          padding: 5px 8px;
        }

        .sm-pop-actions {
          display: flex;
          flex-wrap: wrap;
          gap: 5px;
          margin-top: 2px;
        }

        .sm-pop-btn {
          flex: 1 1 auto;
          border-radius: 8px;
          padding: 6px 8px;
          font-size: 11px;
          font-weight: 700;
          cursor: pointer;
          border: 1px solid transparent;
          text-align: center;
          white-space: nowrap;
        }

        .sm-pop-btn:disabled {
          opacity: 0.6;
          cursor: default;
        }

        .sm-pop-btn-known {
          background: var(--sm-pop-btn-known-bg);
          color: var(--sm-pop-btn-known-text);
          border-color: var(--sm-known-border);
        }

        .sm-pop-btn-shangrila {
          background: #df7337;
          color: #ffffff;
          border-color: #df7337;
        }

        .sm-pop-btn-mono {
          background: var(--sm-pop-btn-mono-bg);
          color: var(--sm-pop-btn-mono-text);
          border-color: rgba(129, 140, 248, 0.55);
        }

        .sm-pop-btn-neutral {
          background: var(--sm-surface-alt);
          color: var(--sm-text);
          border-color: var(--sm-border);
        }

        .sm-pop-status {
          font-size: 11px;
          font-weight: 700;
          color: #16a34a;
          display: flex;
          flex-direction: column;
          gap: 4px;
        }

        .sm-pop-status.warn {
          color: #d97706;
        }

        .sm-pop-status.err {
          color: #ef4444;
        }

        .sm-pop-reverso-link {
          align-self: flex-start;
          background: transparent;
          border: none;
          padding: 0;
          color: #df7337;
          font-size: 11.5px;
          font-weight: 800;
          text-decoration: underline;
          cursor: pointer;
        }

        .sm-pop-reverso-wrap {
          display: flex;
          flex-direction: column;
          gap: 5px;
          margin-top: 2px;
          border-top: 1px solid var(--sm-border);
          padding-top: 6px;
        }

        .sm-pop-reverso-toggle {
          align-self: flex-start;
          background: transparent;
          border: none;
          padding: 2px 0;
          color: var(--sm-text-muted);
          font-size: 11.5px;
          font-weight: 700;
          cursor: pointer;
        }

        .sm-pop-reverso-toggle:hover {
          color: #df7337;
        }

        .sm-pop-reverso-list {
          display: none;
          flex-direction: column;
          gap: 6px;
          max-height: 170px;
          overflow-y: auto;
        }

        .sm-pop-reverso-item {
          background: var(--sm-surface-alt);
          border: 1px solid var(--sm-border);
          border-radius: 8px;
          padding: 6px 8px;
          display: flex;
          flex-direction: column;
          gap: 3px;
        }

        .sm-pop-reverso-item.active {
          border-color: #df7337;
          box-shadow: inset 3px 0 0 #df7337;
        }

        .sm-pop-reverso-en {
          font-size: 11.5px;
          color: var(--sm-text);
          font-weight: 600;
        }

        .sm-pop-reverso-pt {
          font-size: 11px;
          color: var(--sm-text-muted);
        }

        .sm-pop-reverso-btns {
          display: flex;
          gap: 5px;
          margin-top: 3px;
          flex-wrap: wrap;
        }

        .sm-toast {
          position: absolute;
          top: 14px;
          right: 16px;
          display: none;
          background: rgba(15, 23, 42, 0.92);
          color: #f8fafc;
          border: 1px solid #df7337;
          border-radius: 999px;
          padding: 5px 12px;
          font-size: 11.5px;
          font-weight: 700;
          pointer-events: none;
          z-index: 30;
          box-shadow: 0 8px 20px rgba(0, 0, 0, 0.4);
        }
      `;

      ovWrapEl = document.createElement("div");
      ovWrapEl.className = "sm-overlay-wrap";

      ovSubBoxEl = document.createElement("div");
      ovSubBoxEl.className = "sm-sub-box";

      ovControlsRowEl = document.createElement("div");
      ovControlsRowEl.className = "sm-controls-row";

      ovPtToggleBtnEl = document.createElement("button");
      ovPtToggleBtnEl.type = "button";
      ovPtToggleBtnEl.className = "sm-mini-pill";
      ovPtToggleBtnEl.textContent = "👁️ PT (T)";
      ovPtToggleBtnEl.addEventListener("click", (ev) => {
        ev.stopPropagation();
        toggleOvPtLine();
      });

      ovKnownToggleBtnEl = document.createElement("button");
      ovKnownToggleBtnEl.type = "button";
      ovKnownToggleBtnEl.className = "sm-mini-pill";
      ovKnownToggleBtnEl.textContent = "🌿 Conhecidas";
      ovKnownToggleBtnEl.addEventListener("click", (ev) => {
        ev.stopPropagation();
        ovHighlightKnownPills = !ovHighlightKnownPills;
        try {
          chrome.storage.local.set({ [STORAGE_OVERLAY_KNOWN_PILLS_KEY]: ovHighlightKnownPills });
        } catch (_err) {
          // ignore
        }
        syncOvKnownPillUI();
      });

      ovAutoPauseBadgeEl = document.createElement("span");
      ovAutoPauseBadgeEl.className = "sm-autopause-badge";
      ovAutoPauseBadgeEl.textContent = "⏸ Auto-Pause: ON";

      ovControlsRowEl.appendChild(ovPtToggleBtnEl);
      ovControlsRowEl.appendChild(ovKnownToggleBtnEl);
      ovControlsRowEl.appendChild(ovAutoPauseBadgeEl);

      ovEnLineEl = document.createElement("div");
      ovEnLineEl.className = "sm-en-line";

      // Support mouse drag selection across multiple words inside Shadow DOM subtitle
      ovEnLineEl.addEventListener("mouseup", (ev) => {
        ev.stopPropagation();
        setTimeout(() => {
          const txt = getOvSelectedText();
          const uniq = extractUniqueWords(txt);
          if (uniq.length >= 2) {
            isPinned = true;
            pauseForOvHover();
            hideOvPopover(false);
            renderOvSelectionBar(txt, ovEnLineEl);
          }
        }, 12);
      });

      ovPtLineEl = document.createElement("div");
      ovPtLineEl.className = "sm-pt-line";

      ovSelectionBarEl = document.createElement("div");
      ovSelectionBarEl.className = "sm-selection-bar";

      ovSubBoxEl.appendChild(ovControlsRowEl);
      ovSubBoxEl.appendChild(ovEnLineEl);
      ovSubBoxEl.appendChild(ovPtLineEl);
      ovSubBoxEl.appendChild(ovSelectionBarEl);
      ovWrapEl.appendChild(ovSubBoxEl);

      ovPopoverEl = document.createElement("div");
      ovPopoverEl.className = "sm-popover";

      ovToastEl = document.createElement("div");
      ovToastEl.className = "sm-toast";

      ovShadowRoot.appendChild(styleEl);
      ovShadowRoot.appendChild(ovWrapEl);
      ovShadowRoot.appendChild(ovPopoverEl);
      ovShadowRoot.appendChild(ovToastEl);

      // Block click/mousedown/mouseup/dblclick/pointerdown propagation to YouTube player
      stopYoutubeEventPropagation(ovWrapEl);
      stopYoutubeEventPropagation(ovPopoverEl);

      // Hover-to-Pause & Hover-Out Play (150ms micro-debounce)
      ovWrapEl.addEventListener("mouseenter", () => {
        cancelOvResume();
        pauseForOvHover();
      });
      ovWrapEl.addEventListener("mouseleave", (ev) => {
        clearOvHoverDebounce();
        scheduleOvHoverOutResume(ev.relatedTarget);
      });

      ovPopoverEl.addEventListener("mouseenter", () => {
        cancelOvResume();
        pauseForOvHover();
      });
      ovPopoverEl.addEventListener("mouseleave", (ev) => {
        scheduleOvHoverOutResume(ev.relatedTarget);
      });

      syncOvPtUI();
      syncOvKnownPillUI();
      syncOvAutoPauseUI();
      bindVideoManualListeners();
    }

    function teardownOvDom() {
      restoreHiddenGenericNodes();
      restoreNativeTextTracks(ovObservedVideoEl);
      if (ovHostEl && ovHostEl.parentNode) {
        ovHostEl.parentNode.removeChild(ovHostEl);
      }
      ovHostEl = null;
      ovShadowRoot = null;
      ovWrapEl = null;
      ovSubBoxEl = null;
      ovControlsRowEl = null;
      ovPtToggleBtnEl = null;
      ovKnownToggleBtnEl = null;
      ovAutoPauseBadgeEl = null;
      ovSelectionBarEl = null;
      ovEnLineEl = null;
      ovPtLineEl = null;
      ovPopoverEl = null;
      ovToastEl = null;
      ovPlayerEl = null;
      ovMountTargetEl = null;
      pausedByHover = false;
      isPinned = false;
      clearOvSelectionBar();
      setOvHtmlActive(false);
    }

    function positionOvPopover(anchorEl) {
      if (!ovPopoverEl || !ovHostEl || !anchorEl) return;
      ovPopoverEl.style.display = "flex";
      const hostRect = ovHostEl.getBoundingClientRect();
      const playerRect = ovPlayerEl ? ovPlayerEl.getBoundingClientRect() : hostRect;
      const wordRect = anchorEl.getBoundingClientRect();
      const popRect = ovPopoverEl.getBoundingClientRect();

      let leftInHost = wordRect.left - hostRect.left + wordRect.width / 2 - popRect.width / 2;
      const minLeftInHost = playerRect.left - hostRect.left + 10;
      const maxLeftInHost = playerRect.right - hostRect.left - popRect.width - 10;
      leftInHost = Math.max(minLeftInHost, Math.min(leftInHost, maxLeftInHost));

      ovPopoverEl.style.transform = "none";
      ovPopoverEl.style.left = `${Math.round(leftInHost)}px`;
      ovPopoverEl.style.bottom = "calc(100% + 10px)";
    }

    function renderOvPopoverContent(rawTerm, initialSentence, data, anchorEl, offlineErr = false, options = {}) {
      if (!ovPopoverEl) return;
      clearEl(ovPopoverEl);

      let activeSentence = initialSentence;
      let activeSentencePt = (data && data.sentence_translation_pt) || "";
      let lastCardModeUsed = currentCardMode || "shangrila";
      const normTerm = normalizeExactWord(rawTerm);
      const isSingleWord = isValidExactSingleWord(normTerm);
      const isKnown =
        isSingleWord &&
        (ovKnownMap.has(normTerm)
          ? Boolean(ovKnownMap.get(normTerm))
          : pageKnownWordsSet.has(normTerm) || Boolean(data && data.is_known));

      const sentenceWords = extractUniqueWords(ovCurrentSubtitle || initialSentence);

      // Header
      const head = document.createElement("div");
      head.className = "sm-pop-head";

      const headLeft = document.createElement("div");
      headLeft.className = "sm-pop-head-left";
      const wordEl = document.createElement("span");
      wordEl.className = "sm-pop-word";
      wordEl.textContent = rawTerm;
      headLeft.appendChild(wordEl);

      if (data && data.ipa) {
        const ipaEl = document.createElement("span");
        ipaEl.className = "sm-pop-ipa";
        ipaEl.textContent = data.ipa;
        headLeft.appendChild(ipaEl);
      }
      if (data && data.false_friend_warning) {
        const ffBadge = document.createElement("span");
        ffBadge.className = "sm-pop-ff-badge";
        ffBadge.textContent = "⚠️ Falso Cognato";
        headLeft.appendChild(ffBadge);
      }

      const headRight = document.createElement("div");
      headRight.className = "sm-pop-head-right";

      const ttsBtn = document.createElement("button");
      ttsBtn.type = "button";
      ttsBtn.className = "sm-pop-icon-btn";
      ttsBtn.textContent = "🔊";
      ttsBtn.title = "Ouvir pronúncia";
      ttsBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        playHoverWordAudio(rawTerm);
      });
      headRight.appendChild(ttsBtn);

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "sm-pop-icon-btn";
      closeBtn.textContent = "×";
      closeBtn.title = "Fechar (Esc)";
      closeBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        hideOvPopover(true);
        scheduleOvHoverOutResume(null);
      });
      headRight.appendChild(closeBtn);

      head.appendChild(headLeft);
      head.appendChild(headRight);
      ovPopoverEl.appendChild(head);

      if (data && data.false_friend_warning) {
        const ffBox = document.createElement("div");
        ffBox.className = "sm-pop-ff-box";
        ffBox.textContent = data.false_friend_warning;
        ovPopoverEl.appendChild(ffBox);
      }

      const sentPtEl = document.createElement("div");
      sentPtEl.className = "sm-pop-sent-pt";

      if (offlineErr) {
        const offEl = document.createElement("div");
        offEl.className = "sm-pop-def-en";
        offEl.textContent = "SentenceMiner offline — capturas e palavras ficam na fila local.";
        ovPopoverEl.appendChild(offEl);
      } else {
        if (data && (data.word_translation_pt || data.term_translation)) {
          const ptEl = document.createElement("div");
          ptEl.className = "sm-pop-term-pt";
          ptEl.textContent = `🇧🇷 ${data.word_translation_pt || data.term_translation}`;
          ovPopoverEl.appendChild(ptEl);
        }
        if (data && (data.definition_en || data.definition)) {
          const defEl = document.createElement("div");
          defEl.className = "sm-pop-def-en";
          defEl.textContent = data.definition_en || data.definition;
          ovPopoverEl.appendChild(defEl);
        }
        if (activeSentencePt) {
          ovSentencePtCache.set(initialSentence.toLowerCase(), activeSentencePt);
          if (ovShowPt && ovPtLineEl && ovCurrentSubtitle.toLowerCase() === initialSentence.toLowerCase()) {
            ovPtLineEl.textContent = activeSentencePt;
          }
          sentPtEl.textContent = `Frase (PT): ${activeSentencePt}`;
          ovPopoverEl.appendChild(sentPtEl);
        } else {
          sentPtEl.style.display = "none";
          ovPopoverEl.appendChild(sentPtEl);
        }
      }

      const statusBox = document.createElement("div");
      statusBox.className = "sm-pop-status";

      // Row 1: Known Word + Know Entire Sentence (N)
      const knownRow = document.createElement("div");
      knownRow.className = "sm-pop-actions";

      if (isSingleWord) {
        const knownBtn = document.createElement("button");
        knownBtn.type = "button";
        knownBtn.className = "sm-pop-btn sm-pop-btn-known";
        knownBtn.textContent = isKnown ? "✓ Já conhecida" : "✓ Já conheço";
        knownBtn.disabled = isKnown;
        knownBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          knownBtn.disabled = true;
          chrome.runtime.sendMessage({ type: "MARK_KNOWN_WORD", word: normTerm }, (resp) => {
            if (chrome.runtime.lastError || !resp || !resp.ok) {
              knownBtn.disabled = false;
              statusBox.className = "sm-pop-status err";
              statusBox.textContent = (resp && resp.error) || "Erro ao salvar palavra.";
              return;
            }
            ovKnownMap.set(normTerm, true);
            pageKnownWordsSet.add(normTerm);
            markWordKnownInOverlay(normTerm);
            knownBtn.textContent = "✓ Já conhecida";
            statusBox.className = resp.queued_offline ? "sm-pop-status warn" : "sm-pop-status";
            statusBox.textContent = resp.queued_offline
              ? `🟠 Offline — '${normTerm}' na fila local (${resp.queue_length || 1})`
              : `✓ '${normTerm}' marcada como conhecida!`;
          });
        });
        knownRow.appendChild(knownBtn);
      }

      if (sentenceWords.length >= 2) {
        const knownAllBtn = document.createElement("button");
        knownAllBtn.type = "button";
        knownAllBtn.className = "sm-pop-btn sm-pop-btn-known";
        knownAllBtn.textContent = `✓ Conheço a frase toda (${sentenceWords.length})`;
        knownAllBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          knownAllBtn.disabled = true;
          chrome.runtime.sendMessage(
            { type: "MARK_BULK_KNOWN_WORDS", words: sentenceWords },
            (resp) => {
              if (chrome.runtime.lastError || !resp || !resp.ok) {
                knownAllBtn.disabled = false;
                statusBox.className = "sm-pop-status err";
                statusBox.textContent = (resp && resp.error) || "Erro ao salvar frase.";
                return;
              }
              sentenceWords.forEach((w) => {
                ovKnownMap.set(w, true);
                pageKnownWordsSet.add(w);
                markWordKnownInOverlay(w);
              });
              knownAllBtn.textContent = "✓ Frase conhecida!";
              statusBox.className = resp.queued_offline ? "sm-pop-status warn" : "sm-pop-status";
              statusBox.textContent = resp.queued_offline
                ? `🟠 Offline — ${sentenceWords.length} palavra(s) na fila local`
                : `✓ Todas as ${sentenceWords.length} palavras marcadas como conhecidas!`;
            }
          );
        });
        knownRow.appendChild(knownAllBtn);
      }

      // Row 2: Capture to Shangrila / Monolíngue i+1 / Reverso
      const captureRow = document.createElement("div");
      captureRow.className = "sm-pop-actions";

      let reversoOpen = false;
      const reversoWrap = document.createElement("div");
      reversoWrap.className = "sm-pop-reverso-wrap";

      const reversoToggleBtn = document.createElement("button");
      reversoToggleBtn.type = "button";
      reversoToggleBtn.className = "sm-pop-reverso-toggle";
      reversoToggleBtn.textContent = "▸ Ver exemplos extras do Reverso";

      const reversoListEl = document.createElement("div");
      reversoListEl.className = "sm-pop-reverso-list";

      function loadAndShowReversoExamples() {
        isPinned = true;
        reversoOpen = true;
        reversoToggleBtn.textContent = "▾ Ocultar exemplos do Reverso";
        reversoListEl.style.display = "flex";

        const key = rawTerm.toLowerCase();
        const renderExamplesList = (examples) => {
          clearEl(reversoListEl);
          const sliced = (Array.isArray(examples) ? examples : []).slice(0, 4);
          if (!sliced.length) {
            const empty = document.createElement("div");
            empty.className = "sm-pop-reverso-pt";
            empty.textContent = "Nenhum exemplo encontrado no Reverso para este termo.";
            reversoListEl.appendChild(empty);
            positionOvPopover(anchorEl);
            return;
          }
          sliced.forEach((ex) => {
            const item = document.createElement("div");
            item.className = "sm-pop-reverso-item";

            const enEl = document.createElement("div");
            enEl.className = "sm-pop-reverso-en";
            enEl.textContent = ex.en || "";
            item.appendChild(enEl);

            if (ex.pt) {
              const ptEl = document.createElement("div");
              ptEl.className = "sm-pop-reverso-pt";
              ptEl.textContent = ex.pt;
              item.appendChild(ptEl);
            }

            const btnRow = document.createElement("div");
            btnRow.className = "sm-pop-reverso-btns";

            const useBtn = document.createElement("button");
            useBtn.type = "button";
            useBtn.className = "sm-sel-btn";
            useBtn.textContent = "Usar este exemplo";
            useBtn.addEventListener("click", (ev) => {
              ev.stopPropagation();
              activeSentence = ex.en || activeSentence;
              activeSentencePt = ex.pt || "";
              sentPtEl.style.display = "block";
              sentPtEl.textContent = `Exemplo selecionado: ${activeSentence}${activeSentencePt ? ` — ${activeSentencePt}` : ""}`;
              reversoListEl
                .querySelectorAll(".sm-pop-reverso-item")
                .forEach((el) => el.classList.remove("active"));
              item.classList.add("active");
              statusBox.className = "sm-pop-status";
              statusBox.textContent = "✓ Frase trocada pelo exemplo do Reverso. Clique em + Shangrila ou + Monolíngue!";
            });

            const sendAlsoBtn = document.createElement("button");
            sendAlsoBtn.type = "button";
            sendAlsoBtn.className = "sm-sel-btn primary";
            sendAlsoBtn.textContent = "+ Enviar este também";
            sendAlsoBtn.addEventListener("click", (ev) => {
              ev.stopPropagation();
              sendAlsoBtn.disabled = true;
              sendAlsoBtn.textContent = "Salvando...";
              const video = getVideoEl();
              const exPayload = {
                term: rawTerm,
                sentence: ex.en || "",
                card_mode: lastCardModeUsed,
                source_url: getOverlaySourceUrl(video),
                source_title: getOverlaySourceTitle(),
                translation_override: ex.pt || "",
                send_immediately: false
              };
              chrome.runtime.sendMessage({ type: "SM_CAPTURE", payload: exPayload }, (resp) => {
                if (chrome.runtime.lastError || !resp || !resp.ok) {
                  sendAlsoBtn.disabled = false;
                  sendAlsoBtn.textContent = "+ Enviar este também";
                  return;
                }
                sendAlsoBtn.textContent = resp.queued_offline ? "🟠 Na fila offline" : "✓ Enviado";
              });
            });

            btnRow.appendChild(useBtn);
            btnRow.appendChild(sendAlsoBtn);
            item.appendChild(btnRow);
            reversoListEl.appendChild(item);
          });
          positionOvPopover(anchorEl);
        };

        if (ovReversoCache.has(key)) {
          renderExamplesList(ovReversoCache.get(key));
          return;
        }

        clearEl(reversoListEl);
        const loading = document.createElement("div");
        loading.className = "sm-pop-reverso-pt";
        loading.textContent = "Buscando exemplos reais no Reverso Context...";
        reversoListEl.appendChild(loading);
        positionOvPopover(anchorEl);

        chrome.runtime.sendMessage({ type: "FETCH_REVERSO_EXAMPLES", term: rawTerm, lang: getEffectiveTabLang() }, (resp) => {
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            clearEl(reversoListEl);
            const errEl = document.createElement("div");
            errEl.className = "sm-pop-reverso-pt";
            errEl.textContent = (resp && resp.error) || "Erro ao consultar Reverso Context.";
            reversoListEl.appendChild(errEl);
            return;
          }
          const exList = Array.isArray(resp.examples) ? resp.examples : [];
          ovReversoCache.set(key, exList);
          renderExamplesList(exList);
        });
      }

      reversoToggleBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (reversoOpen) {
          reversoOpen = false;
          reversoToggleBtn.textContent = "▸ Ver exemplos extras do Reverso";
          reversoListEl.style.display = "none";
          positionOvPopover(anchorEl);
        } else {
          loadAndShowReversoExamples();
        }
      });

      const sendOvCard = (mode, btnEl, label) => {
        lastCardModeUsed = mode;
        btnEl.disabled = true;
        const orig = btnEl.textContent;
        btnEl.textContent = "Salvando...";
        const video = getVideoEl();
        const payload = {
          term: rawTerm,
          sentence: activeSentence,
          card_mode: mode,
          lang: getEffectiveTabLang(),
          source_url: getOverlaySourceUrl(video),
          source_title: getOverlaySourceTitle(),
          translation_override: activeSentencePt || "",
          send_immediately: false
        };
        chrome.runtime.sendMessage({ type: "SM_CAPTURE", payload }, (resp) => {
          btnEl.disabled = false;
          btnEl.textContent = orig;
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            statusBox.className = "sm-pop-status err";
            clearEl(statusBox);
            statusBox.textContent = (resp && resp.error) || "Erro ao enviar card.";
            return;
          }
          if (isSingleWord) {
            ovKnownMap.set(normTerm, true);
            pageKnownWordsSet.add(normTerm);
            markWordKnownInOverlay(normTerm);
          }
          statusBox.className = resp.queued_offline ? "sm-pop-status warn" : "sm-pop-status";
          clearEl(statusBox);
          const msgSpan = document.createElement("span");
          msgSpan.textContent = resp.queued_offline
            ? `🟠 Offline — ${label} na fila local (${resp.queue_length || 1})`
            : `✓ Adicionado à Fila (${label})!`;
          statusBox.appendChild(msgSpan);

          const postReversoBtn = document.createElement("button");
          postReversoBtn.type = "button";
          postReversoBtn.className = "sm-pop-reverso-link";
          postReversoBtn.textContent = "🔍 Ver exemplos do Reverso para esta palavra";
          postReversoBtn.addEventListener("click", (e) => {
            e.stopPropagation();
            loadAndShowReversoExamples();
          });
          statusBox.appendChild(postReversoBtn);
          positionOvPopover(anchorEl);
        });
      };

      const shangrilaBtn = document.createElement("button");
      shangrilaBtn.type = "button";
      shangrilaBtn.className = "sm-pop-btn sm-pop-btn-shangrila";
      shangrilaBtn.textContent = `+ Shangrila (PT→${String(getEffectiveTabLang()).toUpperCase()})`;
      shangrilaBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        sendOvCard("shangrila", shangrilaBtn, "Shangrila");
      });

      const monoBtn = document.createElement("button");
      monoBtn.type = "button";
      monoBtn.className = "sm-pop-btn sm-pop-btn-mono";
      monoBtn.textContent = "+ Monolíngue i+1";
      monoBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        sendOvCard("monolingue", monoBtn, "Monolíngue i+1");
      });

      const reversoEditBtn = document.createElement("button");
      reversoEditBtn.type = "button";
      reversoEditBtn.className = "sm-pop-btn sm-pop-btn-neutral";
      reversoEditBtn.textContent = "🔍 Reverso / Editar";
      reversoEditBtn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        loadAndShowReversoExamples();
      });

      captureRow.appendChild(shangrilaBtn);
      captureRow.appendChild(monoBtn);
      captureRow.appendChild(reversoEditBtn);

      reversoWrap.appendChild(reversoToggleBtn);
      reversoWrap.appendChild(reversoListEl);

      if (knownRow.childElementCount > 0) ovPopoverEl.appendChild(knownRow);
      ovPopoverEl.appendChild(captureRow);
      ovPopoverEl.appendChild(statusBox);
      ovPopoverEl.appendChild(reversoWrap);

      positionOvPopover(anchorEl);
      if (options && options.autoOpenReverso) {
        loadAndShowReversoExamples();
      }
    }

    function openOvWordPopover(rawTerm, anchorEl, sentence, pin = false, options = {}) {
      const cleanTerm = String(rawTerm || "").replace(/\s+/g, " ").trim();
      if (!cleanTerm) return;
      if (pin) isPinned = true;

      if (ovEnLineEl) {
        ovEnLineEl
          .querySelectorAll(".sm-cue-word.sm-active")
          .forEach((el) => el.classList.remove("sm-active"));
      }
      if (anchorEl && anchorEl.classList && anchorEl.classList.contains("sm-cue-word")) {
        anchorEl.classList.add("sm-active");
      }

      const key = `${cleanTerm.toLowerCase()}||${String(sentence || "").toLowerCase()}`;
      const seq = ++ovLookupSeq;

      if (ovLookupCache.has(key)) {
        renderOvPopoverContent(cleanTerm, sentence, ovLookupCache.get(key), anchorEl, false, options);
        return;
      }

      if (ovPopoverEl) {
        clearEl(ovPopoverEl);
        const loadingHead = document.createElement("div");
        loadingHead.className = "sm-pop-head";
        const w = document.createElement("span");
        w.className = "sm-pop-word";
        w.textContent = cleanTerm;
        const st = document.createElement("span");
        st.className = "sm-pop-ipa";
        st.textContent = "Consultando...";
        loadingHead.appendChild(w);
        loadingHead.appendChild(st);
        ovPopoverEl.appendChild(loadingHead);
        positionOvPopover(anchorEl);
      }

      chrome.runtime.sendMessage(
        { type: "SM_OVERLAY_QUICK_LOOKUP", word: cleanTerm, sentence, lang: getEffectiveTabLang() },
        (resp) => {
          if (seq !== ovLookupSeq) return;
          if (chrome.runtime.lastError || !resp || !resp.ok) {
            renderOvPopoverContent(cleanTerm, sentence, null, anchorEl, true, options);
            return;
          }
          const d = resp.data || {};
          const norm = normalizeExactWord(cleanTerm);
          if (isValidExactSingleWord(norm) && typeof d.is_known === "boolean") {
            ovKnownMap.set(norm, d.is_known);
            if (d.is_known) markWordKnownInOverlay(norm);
          }
          ovLookupCache.set(key, d);
          renderOvPopoverContent(cleanTerm, sentence, d, anchorEl, false, options);
        }
      );
    }

    function syncOvPtUI() {
      if (ovPtToggleBtnEl) {
        ovPtToggleBtnEl.classList.toggle("active", ovShowPt);
        ovPtToggleBtnEl.textContent = ovShowPt ? "👁️ PT: ON (T)" : "👁️ PT (T)";
      }
      if (ovPtLineEl) {
        ovPtLineEl.style.display = ovShowPt ? "block" : "none";
        if (ovShowPt && ovCurrentSubtitle) fetchOvSentencePt(ovCurrentSubtitle);
      }
    }

    function syncOvKnownPillUI() {
      if (ovSubBoxEl) {
        ovSubBoxEl.classList.toggle("sm-clean-known", !ovHighlightKnownPills);
      }
      if (ovKnownToggleBtnEl) {
        ovKnownToggleBtnEl.classList.toggle("green-active", ovHighlightKnownPills);
        ovKnownToggleBtnEl.textContent = ovHighlightKnownPills
          ? "🌿 Conhecidas: ON"
          : "🌿 Conhecidas: OFF";
      }
    }

    function syncOvAutoPauseUI() {
      if (ovAutoPauseBadgeEl) {
        ovAutoPauseBadgeEl.style.display = ovAutoPausePerCue ? "inline-flex" : "none";
      }
    }

    function toggleOvPtLine() {
      ovShowPt = !ovShowPt;
      try {
        chrome.storage.local.set({ [STORAGE_OVERLAY_SHOW_PT_KEY]: ovShowPt });
      } catch (_err) {
        // ignore
      }
      syncOvPtUI();
      showOvToast(ovShowPt ? "👁️ Tradução PT ativada (T)" : "Tradução PT oculta (T)");
    }

    function fetchOvSentencePt(sentence) {
      const clean = String(sentence || "").trim();
      if (!clean || !ovPtLineEl) return;
      const key = clean.toLowerCase();
      if (ovSentencePtCache.has(key)) {
        ovPtLineEl.textContent = ovSentencePtCache.get(key);
        return;
      }
      ovPtLineEl.textContent = "Traduzindo...";
      const firstMatch = clean.match(/[A-Za-zÀ-ÿ]+(?:['’-][A-Za-zÀ-ÿ]+)*/);
      const probe = firstMatch ? firstMatch[0] : clean.slice(0, 30);
      chrome.runtime.sendMessage(
        { type: "SM_OVERLAY_QUICK_LOOKUP", word: probe, sentence: clean },
        (resp) => {
          if (ovCurrentSubtitle.toLowerCase() !== key) return;
          if (!chrome.runtime.lastError && resp && resp.ok && resp.data && resp.data.sentence_translation_pt) {
            ovSentencePtCache.set(key, resp.data.sentence_translation_pt);
            ovPtLineEl.textContent = resp.data.sentence_translation_pt;
          } else {
            ovPtLineEl.textContent = "";
          }
        }
      );
    }

    function renderOvSubtitle(text) {
      if (!ovHostEl || !ovWrapEl || !ovEnLineEl) return;
      const clean = String(text || "").replace(/\s+/g, " ").trim();
      clearOvSelectionBar();
      ovCurrentWordSpans = [];

      if (!cinemaOverlayEnabled || !isWatchPage() || !clean) {
        ovHostEl.style.display = "none";
        setOvHtmlActive(false);
        if (!isPinned) hideOvPopover(false);
        return;
      }

      ovHostEl.style.setProperty("display", "block", "important");
      ovHostEl.style.setProperty("visibility", "visible", "important");
      ovHostEl.style.setProperty("opacity", "1", "important");
      ovWrapEl.style.display = "flex";
      clearEl(ovEnLineEl);
      try {
        detectAndPromptLanguage(clean, ovObservedVideoEl);
      } catch (err) {
        console.warn("[SentenceMiner] detectAndPromptLanguage error:", err);
      }

      const parts = clean.split(WORD_SPLIT_RE);
      const unseenNorms = [];
      const seenInLine = new Set();

      parts.forEach((part) => {
        if (!part) return;
        if (!WORD_EXACT_RE.test(part)) {
          ovEnLineEl.appendChild(document.createTextNode(part));
          return;
        }
        const norm = normalizeExactWord(part.replace(/’/g, "'"));
        const wordIdx = ovCurrentWordSpans.length;
        const span = document.createElement("span");
        span.className = "sm-cue-word";
        span.dataset.norm = norm;
        span.dataset.widx = String(wordIdx);
        span.textContent = part;

        if (norm) {
          if (pageFalseFriendsMap && pageFalseFriendsMap[norm]) {
            span.classList.add("sm-false-friend");
            span.title = `⚠️ Falso cognato: '${part}' significa ${pageFalseFriendsMap[norm]}`;
          }
          if (ovKnownMap.has(norm)) {
            span.classList.add(ovKnownMap.get(norm) ? "sm-known" : "sm-unknown");
          } else if (pageKnownWordsSet.has(norm)) {
            ovKnownMap.set(norm, true);
            span.classList.add("sm-known");
          } else {
            span.classList.add("sm-unknown");
            if (!seenInLine.has(norm)) {
              seenInLine.add(norm);
              unseenNorms.push(norm);
            }
          }
        }

        span.addEventListener("mouseenter", () => {
          if (isPinned || ovSelectedPhraseText) return;
          clearOvHoverDebounce();
          ovHoverDebounceTimer = setTimeout(() => {
            ovHoverDebounceTimer = null;
            openOvWordPopover(part, span, clean, false);
          }, 250);
        });

        span.addEventListener("mouseleave", () => {
          clearOvHoverDebounce();
        });

        span.addEventListener("click", (ev) => {
          ev.stopPropagation();
          // If the user just dragged to select 2+ words, let the mouseup selection bar handle it
          const dragged = getOvSelectedText();
          if (dragged && extractUniqueWords(dragged).length >= 2) {
            return;
          }

          clearOvHoverDebounce();
          pauseForOvHover();

          if (ev.shiftKey || ovSelectedWordIndices.size > 0) {
            if (ovSelectedWordIndices.has(wordIdx)) {
              ovSelectedWordIndices.delete(wordIdx);
              span.classList.remove("sm-selected-multi");
            } else {
              ovSelectedWordIndices.add(wordIdx);
              span.classList.add("sm-selected-multi");
            }
            const sorted = Array.from(ovSelectedWordIndices).sort((a, b) => a - b);
            if (sorted.length >= 2) {
              const phrase = sorted.map((i) => ovCurrentWordSpans[i]?.textContent || "").join(" ").trim();
              renderOvSelectionBar(phrase, span);
            } else if (sorted.length === 1) {
              const singleSpan = ovCurrentWordSpans[sorted[0]];
              if (ovSelectionBarEl) ovSelectionBarEl.style.display = "none";
              ovSelectedPhraseText = "";
              openOvWordPopover(singleSpan.textContent || part, singleSpan, clean, true);
            } else {
              clearOvSelectionBar();
            }
            return;
          }

          openOvWordPopover(part, span, clean, true);
        });

        ovCurrentWordSpans.push(span);
        ovEnLineEl.appendChild(span);
      });

      if (ovShowPt) fetchOvSentencePt(clean);

      if (unseenNorms.length > 0) {
        chrome.runtime.sendMessage({ type: "SM_PAGE_SCAN", words: unseenNorms }, (resp) => {
          if (chrome.runtime.lastError || !resp || !resp.ok || !resp.data) return;
          const unkSet = new Set(
            (resp.data.unknown_words || []).map((w) => String(w || "").toLowerCase())
          );
          unseenNorms.forEach((w) => {
            const known = !unkSet.has(w);
            ovKnownMap.set(w, known);
            if (known) {
              pageKnownWordsSet.add(w);
              markWordKnownInOverlay(w);
            }
          });
        });
      }
      if (ovEnLineEl.textContent && ovEnLineEl.textContent.trim().length > 0 && ovHostEl.isConnected) {
        setOvHtmlActive(true);
      } else {
        setOvHtmlActive(false);
      }
    }

    function readNativeCaptionText() {
      const player = adapter.getPlayerContainer();
      const video = getVideoEl();

      // 1. Platform-specific DOM selector (YouTube, Netflix, Prime Video, Disney+)
      if (adapter.id !== "generic") {
        const domTxt = adapter.readDomCaptionText(player);
        if (domTxt) return domTxt;
        // Also fall back to HTML5 textTracks if platform exposes cues via track
        const ttTxt = readTextTracksCaptionText(video);
        if (ttTxt) return ttTxt;
        return "";
      }

      // 2. Universal fallback: prefer HTML5 video.textTracks, then generic DOM caption/subtitle overlays
      const ttTxt = ovActiveTextTrackCueText || readTextTracksCaptionText(video);
      if (ttTxt) {
        restoreHiddenGenericNodes();
        return ttTxt;
      }
      return readGenericDomCaptionText(player, video);
    }

    function onCaptionMutation() {
      if (window.location.href !== ovLastHref) {
        ovLastHref = window.location.href;
        ovCueHistory = [];
        ovCurrentSubtitle = "";
        ovLastAutoPausedCue = "";
        ovActiveTextTrackCueText = "";
        clearOvSelectionBar();
        hideOvPopover(true);
      }

      if (!cinemaOverlayEnabled || !isWatchPage()) {
        setOvHtmlActive(false);
        restoreHiddenGenericNodes();
        restoreNativeTextTracks(ovObservedVideoEl);
        if (ovHostEl) ovHostEl.style.display = "none";
        return;
      }

      const targetPlayer = adapter.getPlayerContainer();
      const video = getVideoEl();
      if (!targetPlayer || !video) {
        setOvHtmlActive(false);
        return;
      }
      const desiredMount = resolveOverlayMountTarget(targetPlayer);
      if (!ovHostEl || !ovHostEl.isConnected || ovHostEl.parentElement !== desiredMount) {
        buildOvDom(targetPlayer);
      } else {
        bindVideoManualListeners();
      }

      const nextText = readNativeCaptionText();
      if (!nextText && !isPinned && !ovSelectedPhraseText && !isHoveringOvUI()) {
        setOvHtmlActive(false);
        if (ovHostEl) ovHostEl.style.display = "none";
      }

      if (nextText === ovCurrentSubtitle) return;

      const nowTime = (video && video.currentTime) || 0;

      if (
        ovAutoPausePerCue &&
        ovCurrentSubtitle &&
        ovCurrentSubtitle !== ovLastAutoPausedCue &&
        video &&
        !video.paused &&
        nowTime - ovCurrentCueStart >= 0.35
      ) {
        ovLastAutoPausedCue = ovCurrentSubtitle;
        video.pause();
        showOvToast("⏸ Auto-Pause: fim da fala (S repetir · Espaço continuar)");
        return;
      }

      if (ovCurrentSubtitle && ovCueHistory.length > 0) {
        const last = ovCueHistory[ovCueHistory.length - 1];
        if (last.text === ovCurrentSubtitle) {
          last.endTime = Math.max(last.startTime + 0.5, nowTime);
        }
      }

      ovCurrentSubtitle = nextText;
      if (nextText) {
        ovCurrentCueStart = nowTime;
        const prev = ovCueHistory[ovCueHistory.length - 1];
        if (!prev || prev.text !== nextText) {
          ovCueHistory.push({
            text: nextText,
            startTime: Math.max(0, nowTime - 0.15),
            endTime: nowTime + 3.0
          });
          if (ovCueHistory.length > 80) ovCueHistory.shift();
        }
        if (!isPinned) hideOvPopover(false);
        renderOvSubtitle(nextText);
      } else if (!isPinned && !ovSelectedPhraseText && !isHoveringOvUI()) {
        if (ovHostEl) ovHostEl.style.display = "none";
        setOvHtmlActive(false);
      }
    }

    function attachOvObserver() {
      const targetPlayer = adapter.getPlayerContainer();
      const video = getVideoEl();
      if (!targetPlayer || !video || !isWatchPage()) {
        if (ovCaptionObserver) {
          ovCaptionObserver.disconnect();
          ovCaptionObserver = null;
          ovObservedRootEl = null;
        }
        setOvHtmlActive(false);
        return false;
      }
      buildOvDom(targetPlayer);

      const observeRoot = adapter.getObserveRoot(targetPlayer) || targetPlayer;
      if (ovCaptionObserver && ovObservedRootEl === observeRoot) {
        onCaptionMutation();
        return true;
      }
      if (ovCaptionObserver) {
        ovCaptionObserver.disconnect();
        ovCaptionObserver = null;
      }
      ovObservedRootEl = observeRoot;

      // Observe player container directly (ignoring mutations inside #sm-video-overlay-host and clipper host)
      // so late injection or replacement of native caption containers is NEVER missed
      ovCaptionObserver = new MutationObserver((mutations) => {
        for (let i = 0; i < mutations.length; i++) {
          const t = mutations[i].target;
          if (ovHostEl && (t === ovHostEl || ovHostEl.contains(t))) continue;
          if (hostEl && (t === hostEl || hostEl.contains(t))) continue;
          onCaptionMutation();
          break;
        }
      });
      ovCaptionObserver.observe(observeRoot, {
        childList: true,
        subtree: true,
        characterData: true
      });
      onCaptionMutation();
      return true;
    }

    let ovBodyObserver = null;
    function watchBodyForPlayer() {
      if (ovBodyObserver || !document.body) return;
      let bodyCheckTimer = null;
      ovBodyObserver = new MutationObserver(() => {
        if (!cinemaOverlayEnabled) return;
        const targetPlayer = adapter.getPlayerContainer();
        const desiredMount = targetPlayer ? resolveOverlayMountTarget(targetPlayer) : null;
        if (
          isWatchPage() &&
          ovHostEl &&
          ovHostEl.isConnected &&
          desiredMount &&
          ovHostEl.parentElement === desiredMount &&
          ovObservedVideoEl &&
          ovObservedVideoEl.isConnected
        ) {
          return;
        }
        if (bodyCheckTimer) return;
        bodyCheckTimer = setTimeout(() => {
          bodyCheckTimer = null;
          ensureOvMounted();
        }, 350);
      });
      ovBodyObserver.observe(document.body, { childList: true, subtree: true });
    }

    function ensureOvMounted() {
      if (ovMountRetryTimer) {
        clearTimeout(ovMountRetryTimer);
        ovMountRetryTimer = null;
      }
      watchBodyForPlayer();
      if (!cinemaOverlayEnabled) {
        setOvHtmlActive(false);
        restoreHiddenGenericNodes();
        restoreNativeTextTracks(ovObservedVideoEl);
        if (ovHostEl) ovHostEl.style.display = "none";
        return;
      }
      if (!isWatchPage()) {
        setOvHtmlActive(false);
        teardownOvDom();
        return;
      }
      if (!attachOvObserver() && adapter.id !== "generic") {
        ovMountRetryTimer = setTimeout(ensureOvMounted, 600);
      }
    }

    // Re-mount cleanly into document.fullscreenElement so overlay stays visible in Fullscreen on all players
    const onFullscreenChange = () => {
      if (!cinemaOverlayEnabled || !isWatchPage()) return;
      const targetPlayer = adapter.getPlayerContainer();
      if (!targetPlayer) return;
      buildOvDom(targetPlayer);
      onCaptionMutation();
    };
    document.addEventListener("fullscreenchange", onFullscreenChange);
    document.addEventListener("webkitfullscreenchange", onFullscreenChange);
    document.addEventListener("mozfullscreenchange", onFullscreenChange);

    // Language Reactor shortcuts (A / S / D / Q / T)
    document.addEventListener(
      "keydown",
      (ev) => {
        if (!isWatchPage() || !cinemaOverlayEnabled) return;
        if (ev.ctrlKey || ev.altKey || ev.metaKey) return;

        // On generic sites with a <video>, only hijack A/S/D/Q/T when subtitles are active or video is playing/fullscreen
        const video = getVideoEl();
        if (!video) return;
        if (
          adapter.id === "generic" &&
          !ovCurrentSubtitle &&
          video.paused &&
          !getFullscreenElement()
        ) {
          return;
        }

        if (ev.key === "Escape") {
          if (isPinned || ovSelectedPhraseText || (ovPopoverEl && ovPopoverEl.style.display !== "none")) {
            clearOvSelectionBar();
            hideOvPopover(true);
            scheduleOvHoverOutResume(null);
          }
          return;
        }

        const active = document.activeElement;
        if (active) {
          const tag = (active.tagName || "").toUpperCase();
          if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || active.isContentEditable) {
            return;
          }
        }

        const k = (ev.key || "").toLowerCase();
        if (!["a", "s", "d", "q", "t"].includes(k)) return;

        if (k === "t") {
          ev.preventDefault();
          ev.stopPropagation();
          toggleOvPtLine();
          return;
        }
        if (k === "q") {
          ev.preventDefault();
          ev.stopPropagation();
          ovAutoPausePerCue = !ovAutoPausePerCue;
          ovLastAutoPausedCue = "";
          syncOvAutoPauseUI();
          showOvToast(ovAutoPausePerCue ? "⏸ Auto-Pause por fala: ON (Q)" : "▶ Auto-Pause por fala: OFF (Q)");
          return;
        }

        if (k === "a") {
          ev.preventDefault();
          ev.stopPropagation();
          const cur = video.currentTime || 0;
          let prevCue = null;
          for (let i = ovCueHistory.length - 1; i >= 0; i--) {
            if (ovCueHistory[i].startTime < cur - 0.8) {
              prevCue = ovCueHistory[i];
              break;
            }
          }
          ovLastAutoPausedCue = "";
          video.currentTime = Math.max(0, prevCue ? prevCue.startTime : cur - 3.5);
          video.play().catch(() => {});
          showOvToast("⏮ Fala anterior (A)");
          return;
        }

        if (k === "s") {
          ev.preventDefault();
          ev.stopPropagation();
          const cur = video.currentTime || 0;
          ovLastAutoPausedCue = "";
          video.currentTime = ovCurrentSubtitle ? Math.max(0, ovCurrentCueStart) : Math.max(0, cur - 2.5);
          video.play().catch(() => {});
          showOvToast("🔁 Repetindo fala (S)");
          return;
        }

        if (k === "d") {
          ev.preventDefault();
          ev.stopPropagation();
          const cur = video.currentTime || 0;
          let nextCue = null;
          for (let i = 0; i < ovCueHistory.length; i++) {
            if (ovCueHistory[i].startTime > cur + 0.4) {
              nextCue = ovCueHistory[i];
              break;
            }
          }
          ovLastAutoPausedCue = "";
          video.currentTime = nextCue
            ? nextCue.startTime
            : Math.min(video.duration || cur + 3.5, cur + 3.5);
          video.play().catch(() => {});
          showOvToast("⏭ Próxima fala (D)");
        }
      },
      true
    );

    document.addEventListener("mousedown", (ev) => {
      if (!isPinned && !ovSelectedPhraseText) return;
      if (ovHostEl && (ev.target === ovHostEl || (ev.composedPath && ev.composedPath().includes(ovHostEl)))) {
        return;
      }
      clearOvSelectionBar();
      hideOvPopover(true);
      scheduleOvHoverOutResume(null);
    });

    try {
      chrome.storage.local.get(
        [
          STORAGE_OVERLAY_ENABLED_KEY,
          STORAGE_OVERLAY_SHOW_PT_KEY,
          STORAGE_OVERLAY_KNOWN_PILLS_KEY
        ],
        (res) => {
          if (!chrome.runtime.lastError && res) {
            cinemaOverlayEnabled =
              res[STORAGE_OVERLAY_ENABLED_KEY] === undefined
                ? true
                : Boolean(res[STORAGE_OVERLAY_ENABLED_KEY]);
            ovShowPt = Boolean(res[STORAGE_OVERLAY_SHOW_PT_KEY]);
            ovHighlightKnownPills =
              res[STORAGE_OVERLAY_KNOWN_PILLS_KEY] === undefined
                ? true
                : Boolean(res[STORAGE_OVERLAY_KNOWN_PILLS_KEY]);
          }
          ensureOvMounted();
        }
      );

      chrome.storage.onChanged.addListener((changes, areaName) => {
        if (areaName !== "local") return;
        if (changes[STORAGE_OVERLAY_ENABLED_KEY]) {
          cinemaOverlayEnabled = Boolean(changes[STORAGE_OVERLAY_ENABLED_KEY].newValue);
          if (!cinemaOverlayEnabled) {
            setOvHtmlActive(false);
            restoreHiddenGenericNodes();
            restoreNativeTextTracks(ovObservedVideoEl);
            if (ovHostEl) ovHostEl.style.display = "none";
            clearOvSelectionBar();
            hideOvPopover(true);
          } else {
            ensureOvMounted();
            onCaptionMutation();
          }
        }
        if (changes[STORAGE_OVERLAY_SHOW_PT_KEY]) {
          ovShowPt = Boolean(changes[STORAGE_OVERLAY_SHOW_PT_KEY].newValue);
          syncOvPtUI();
        }
        if (changes[STORAGE_OVERLAY_KNOWN_PILLS_KEY]) {
          ovHighlightKnownPills = Boolean(changes[STORAGE_OVERLAY_KNOWN_PILLS_KEY].newValue);
          syncOvKnownPillUI();
        }
      });
    } catch (_err) {
      ensureOvMounted();
    }

    const onSpaNav = () => {
      ovLastHref = window.location.href;
      ovCueHistory = [];
      ovCurrentSubtitle = "";
      ovLastAutoPausedCue = "";
      ovActiveTextTrackCueText = "";
      clearLangDetectBuffer();
      clearOvSelectionBar();
      hideOvPopover(true);
      setTimeout(ensureOvMounted, 350);
    };
    window.addEventListener("yt-navigate-finish", onSpaNav);
    window.addEventListener("yt-page-data-updated", onSpaNav);
    window.addEventListener("popstate", onSpaNav);
  }

  try {
    chrome.runtime.sendMessage({ type: "GET_EXTENSION_STATE" }, (res) => {
      if (!chrome.runtime.lastError && res && (res.desktop_target_lang || res.target_lang)) {
        desktopTargetLang = String(res.desktop_target_lang || res.target_lang).trim().toLowerCase();
        if (res.false_friends && typeof res.false_friends === "object") {
          pageFalseFriendsMap = res.false_friends;
        }
        if (!tabLang && !detectedLang) {
          activeTargetLang = desktopTargetLang;
        }
      }
    });
  } catch (_err) {
    // ignore
  }

  try {
    const curHost = String(window.location.hostname || "").toLowerCase();
    chrome.storage.local.get(["disabled_sites"], (res) => {
      const list = Array.isArray(res && res.disabled_sites) ? res.disabled_sites : [];
      if (curHost && list.includes(curHost)) {
        siteDisabled = true;
        return;
      }
      initOptionalPageHighlighting();
      initYoutubeIntegration();
      initUniversalVideoOverlay();
    });
  } catch (_err) {
    initOptionalPageHighlighting();
    initYoutubeIntegration();
    initUniversalVideoOverlay();
  }
})();
