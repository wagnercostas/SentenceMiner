const API_BASE = "http://127.0.0.1:8000";
const SM_CLIENT_HEADER = "X-SM-Client";
const SM_CLIENT_VALUE = "SentenceMiner";
const MENU_MINE_ID = "sm-mine-selection";
const MENU_KNOWN_ID = "mark-known-word";
const MENU_BULK_KNOWN_ID = "mark-all-known-words";
const STORAGE_KNOWN_CACHE_KEY = "sm_known_words_cache";
const LEXICAL_CACHE_TTL_MS = 5 * 60 * 1000;

let lexicalCache = {
  expiresAt: 0,
  knownWords: [],
  commonWords: []
};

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

function setupContextMenu() {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: MENU_MINE_ID,
      title: "Minerar com Sentence Miner",
      contexts: ["selection"]
    });
    chrome.contextMenus.create({
      id: MENU_KNOWN_ID,
      title: "✓ Marcar '%s' como conhecida (Sentence Miner)",
      contexts: ["selection"]
    });
    chrome.contextMenus.create({
      id: MENU_BULK_KNOWN_ID,
      title: "✓ Marcar TODAS as palavras da seleção como conhecidas",
      contexts: ["selection"]
    });
  });
}

chrome.runtime.onInstalled.addListener(() => {
  setupContextMenu();
});

chrome.runtime.onStartup.addListener(() => {
  setupContextMenu();
});

function sendMessageToTab(tabId, payload) {
  if (!tabId) return;
  chrome.tabs.sendMessage(tabId, payload, () => {
    void chrome.runtime.lastError;
  });
}

function persistKnownWordsCache(wordsArray) {
  const uniqueSorted = Array.from(
    new Set(
      (wordsArray || [])
        .map((w) => String(w || "").trim().toLowerCase())
        .filter(Boolean)
    )
  );
  lexicalCache.knownWords = uniqueSorted;
  try {
    chrome.storage.local.set({ [STORAGE_KNOWN_CACHE_KEY]: uniqueSorted });
  } catch (_err) {
    // ignore storage errors
  }
  return uniqueSorted;
}

function broadcastKnownWordsUpdate(word, action, knownWords) {
  try {
    chrome.tabs.query({}, (tabs) => {
      if (chrome.runtime.lastError || !Array.isArray(tabs)) return;
      tabs.forEach((tab) => {
        if (!tab || !tab.id) return;
        sendMessageToTab(tab.id, {
          type: "SM_KNOWN_WORDS_UPDATED",
          word,
          action,
          known_words: knownWords
        });
      });
    });
  } catch (_err) {
    // ignore
  }
}

async function handleMarkKnownWord(rawWord) {
  const normalized = normalizeExactWord(rawWord);
  if (!isValidExactSingleWord(normalized)) {
    return {
      ok: false,
      offline: false,
      error: "Selecione uma única palavra válida (com letras) para marcar como conhecida."
    };
  }

  try {
    const response = await fetch(`${API_BASE}/api/known-words`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify({ word: normalized })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return {
        ok: false,
        offline: false,
        error: data.detail || `Erro HTTP ${response.status} ao salvar palavra conhecida.`
      };
    }

    const savedWord = normalizeExactWord(data.word || normalized) || normalized;
    const updatedSet = new Set(lexicalCache.knownWords || []);
    updatedSet.add(savedWord);
    const updatedList = persistKnownWordsCache(Array.from(updatedSet));
    broadcastKnownWordsUpdate(savedWord, "added", updatedList);

    return {
      ok: true,
      word: savedWord,
      status: "added",
      known_words: updatedList
    };
  } catch (_err) {
    return {
      ok: false,
      offline: true,
      error: "Sentence Miner offline. Abra o aplicativo (http://127.0.0.1:8000) para salvar palavras conhecidas."
    };
  }
}

async function handleUnmarkKnownWord(rawWord) {
  const normalized = normalizeExactWord(rawWord);
  if (!isValidExactSingleWord(normalized)) {
    return {
      ok: false,
      offline: false,
      error: "Informe uma palavra válida para desmarcar."
    };
  }

  try {
    const response = await fetch(
      `${API_BASE}/api/known-words/${encodeURIComponent(normalized)}`,
      {
        method: "DELETE",
        headers: { [SM_CLIENT_HEADER]: SM_CLIENT_VALUE }
      }
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return {
        ok: false,
        offline: false,
        error: data.detail || `Erro HTTP ${response.status} ao remover palavra conhecida.`
      };
    }

    const removedWord = normalizeExactWord(data.word || normalized) || normalized;
    const updatedSet = new Set(lexicalCache.knownWords || []);
    updatedSet.delete(removedWord);
    const updatedList = persistKnownWordsCache(Array.from(updatedSet));
    broadcastKnownWordsUpdate(removedWord, "removed", updatedList);

    return {
      ok: true,
      word: removedWord,
      status: "removed",
      known_words: updatedList
    };
  } catch (_err) {
    return {
      ok: false,
      offline: true,
      error: "Sentence Miner offline. Abra o aplicativo (http://127.0.0.1:8000) para atualizar palavras conhecidas."
    };
  }
}

async function handleMarkBulkKnownWords(payload) {
  const rawText = payload && typeof payload.text === "string" ? payload.text.trim() : "";
  const rawWords = payload && Array.isArray(payload.words) ? payload.words : null;
  if (!rawText && (!rawWords || rawWords.length === 0)) {
    return {
      ok: false,
      offline: false,
      error: "Selecione uma frase ou trecho com palavras válidas."
    };
  }

  const bodyPayload = {};
  if (rawWords && rawWords.length > 0) bodyPayload.words = rawWords;
  if (rawText) bodyPayload.text = rawText;

  const endpoints = [
    "http://127.0.0.1:8000/api/known-words/bulk",
    "http://localhost:8000/api/known-words/bulk"
  ];

  let sawHttpError = false;
  let lastError = "";

  for (const url of endpoints) {
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
        },
        body: JSON.stringify(bodyPayload)
      });
      const data = await response.json().catch(() => ({}));
      if (response.ok) {
        const processedWords = Array.isArray(data.words) ? data.words : [];
        const updatedSet = new Set(lexicalCache.knownWords || []);
        processedWords.forEach((w) => {
          const clean = String(w || "").trim().toLowerCase();
          if (clean) updatedSet.add(clean);
        });
        const updatedList = persistKnownWordsCache(Array.from(updatedSet));
        broadcastKnownWordsUpdate("", "bulk_added", updatedList);

        return {
          ok: true,
          added_count: Number(data.added_count || 0),
          words_processed: Number(data.words_processed || processedWords.length),
          total_known: Number(data.total_known || updatedList.length),
          words: processedWords,
          known_words: updatedList
        };
      }
      sawHttpError = true;
      lastError = data.detail || `Erro HTTP ${response.status} ao salvar palavras em lote.`;
    } catch (_err) {
      // Try localhost fallback
    }
  }

  if (sawHttpError) {
    return {
      ok: false,
      offline: false,
      error: lastError || "Erro ao salvar palavras em lote."
    };
  }

  return {
    ok: false,
    offline: true,
    error: "Sentence Miner offline. Abra o aplicativo (http://127.0.0.1:8000) para salvar palavras conhecidas."
  };
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (!tab || !tab.id) return;
  const selectedText = (info.selectionText || "").trim();

  if (info.menuItemId === MENU_MINE_ID) {
    sendMessageToTab(tab.id, {
      type: "SM_OPEN_CLIPPER",
      text: selectedText,
      sourceUrl: info.pageUrl || tab.url || "",
      sourceTitle: tab.title || ""
    });
    return;
  }

  if (info.menuItemId === MENU_KNOWN_ID) {
    handleMarkKnownWord(selectedText).then((res) => {
      sendMessageToTab(tab.id, {
        type: "SM_KNOWN_WORD_RESULT",
        ...res
      });
    });
    return;
  }

  if (info.menuItemId === MENU_BULK_KNOWN_ID) {
    handleMarkBulkKnownWords({ text: selectedText }).then((res) => {
      sendMessageToTab(tab.id, {
        type: "SM_BULK_KNOWN_RESULT",
        ...res
      });
    });
  }
});

chrome.commands.onCommand.addListener((command) => {
  if (command !== "open-miner-card") return;
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const activeTab = tabs && tabs[0];
    if (!activeTab || !activeTab.id) return;
    sendMessageToTab(activeTab.id, {
      type: "SM_OPEN_CLIPPER",
      text: "",
      fromCommand: true,
      sourceUrl: activeTab.url || "",
      sourceTitle: activeTab.title || ""
    });
  });
});

async function handleApiCapture(payload) {
  try {
    const response = await fetch(`${API_BASE}/api/extension/capture`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify(payload)
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return {
        ok: false,
        offline: false,
        error: data.detail || `Erro HTTP ${response.status} ao capturar.`
      };
    }
    lexicalCache.expiresAt = 0;
    return { ok: true, data };
  } catch (_err) {
    return {
      ok: false,
      offline: true,
      error: "Sentence Miner offline. Abra o app Sentence Miner (http://127.0.0.1:8000) e tente novamente."
    };
  }
}

async function handleApiHealth() {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    const response = await fetch(`${API_BASE}/api/extension/health`, {
      method: "GET",
      signal: controller.signal
    });
    clearTimeout(timer);
    if (!response.ok) {
      return { online: false };
    }
    const data = await response.json().catch(() => ({}));
    return { online: data.status === "ok", data };
  } catch (_err) {
    return { online: false };
  }
}

async function handleGetLexicalProfile(forceRefresh = false) {
  const now = Date.now();
  if (!forceRefresh && now < lexicalCache.expiresAt && lexicalCache.knownWords.length > 0) {
    return {
      ok: true,
      known_words: lexicalCache.knownWords,
      common_words: lexicalCache.commonWords,
      cached: true
    };
  }

  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4500);
    const response = await fetch(`${API_BASE}/api/lexical-profile`, {
      method: "GET",
      signal: controller.signal
    });
    clearTimeout(timer);
    if (!response.ok) {
      return { ok: false, offline: false };
    }
    const data = await response.json().catch(() => ({}));
    const knownWords = Array.isArray(data.known_words) ? data.known_words : [];
    const commonWords = Array.isArray(data.common_words) ? data.common_words : [];
    const persistedKnown = persistKnownWordsCache(knownWords);
    lexicalCache = {
      expiresAt: Date.now() + LEXICAL_CACHE_TTL_MS,
      knownWords: persistedKnown,
      commonWords
    };
    return {
      ok: true,
      known_words: persistedKnown,
      common_words: commonWords,
      cached: false
    };
  } catch (_err) {
    return { ok: false, offline: true };
  }
}

async function handleFetchReversoExamples(rawTerm) {
  const cleanTerm = String(rawTerm || "").replace(/\s+/g, " ").trim();
  if (!cleanTerm) {
    return {
      ok: true,
      term: "",
      source: "reverso",
      examples: []
    };
  }

  const encoded = encodeURIComponent(cleanTerm);
  const endpoints = [
    `http://127.0.0.1:8000/api/extension/examples?term=${encoded}`,
    `http://localhost:8000/api/extension/examples?term=${encoded}`
  ];

  let sawHttpError = false;
  let lastStatus = 0;

  for (const url of endpoints) {
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 12000);
      const response = await fetch(url, {
        method: "GET",
        signal: controller.signal
      });
      clearTimeout(timer);

      if (response.ok) {
        const data = await response.json().catch(() => ({}));
        return {
          ok: true,
          term: data.term || cleanTerm,
          source: data.source || "reverso",
          examples: Array.isArray(data.examples) ? data.examples : []
        };
      }

      sawHttpError = true;
      lastStatus = response.status;
    } catch (_err) {
      // Try next host fallback (localhost)
    }
  }

  if (sawHttpError) {
    return {
      ok: false,
      offline: false,
      error:
        lastStatus === 404
          ? "Backend desatualizado na porta 8000. Reinicie o Sentence Miner atualizado."
          : `Erro HTTP ${lastStatus} ao buscar exemplos.`
    };
  }

  return {
    ok: false,
    offline: true,
    error: "Sentence Miner offline. Abra o aplicativo (http://127.0.0.1:8000) para buscar exemplos."
  };
}

function handleSetBadge(tabId, text) {
  if (!tabId) return;
  try {
    chrome.action.setBadgeBackgroundColor({ tabId, color: "#DF7337" });
    chrome.action.setBadgeText({ tabId, text: String(text || "") });
  } catch (_err) {
    // ignore
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;

  if (message.type === "SM_CAPTURE") {
    handleApiCapture(message.payload).then(sendResponse);
    return true;
  }

  if (message.type === "SM_HEALTH") {
    handleApiHealth().then(sendResponse);
    return true;
  }

  if (message.type === "SM_GET_LEXICAL_PROFILE") {
    handleGetLexicalProfile(Boolean(message.forceRefresh)).then(sendResponse);
    return true;
  }

  if (message.type === "MARK_KNOWN_WORD") {
    handleMarkKnownWord(message.word).then(sendResponse);
    return true;
  }

  if (message.type === "UNMARK_KNOWN_WORD") {
    handleUnmarkKnownWord(message.word).then(sendResponse);
    return true;
  }

  if (message.type === "MARK_BULK_KNOWN_WORDS") {
    handleMarkBulkKnownWords({
      text: message.text,
      words: message.words
    }).then(sendResponse);
    return true;
  }

  if (message.type === "FETCH_REVERSO_EXAMPLES") {
    handleFetchReversoExamples(message.term).then(sendResponse);
    return true;
  }

  if (message.type === "SM_SET_BADGE") {
    const tabId = sender && sender.tab && sender.tab.id;
    handleSetBadge(tabId, message.text || "");
    sendResponse({ ok: true });
    return false;
  }

  return false;
});
