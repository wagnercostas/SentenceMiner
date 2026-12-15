const API_BASE = "http://127.0.0.1:8000";
const API_FALLBACK = "http://localhost:8000";
const SM_CLIENT_HEADER = "X-SM-Client";
const SM_CLIENT_VALUE = "SentenceMiner";
const MENU_MINE_ID = "sm-mine-selection";
const MENU_KNOWN_ID = "mark-known-word";
const MENU_BULK_KNOWN_ID = "mark-all-known-words";
const STORAGE_KNOWN_CACHE_KEY = "sm_known_words_cache";
const STORAGE_OFFLINE_QUEUE_KEY = "sm_offline_queue";
const SYNC_ALARM_NAME = "sm_offline_sync_and_badge";
const LEXICAL_CACHE_TTL_MS = 5 * 60 * 1000;

let lexicalCache = {
  expiresAt: 0,
  knownWords: [],
  commonWords: []
};

let isFlushingQueue = false;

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

function setupSyncAlarm() {
  try {
    chrome.alarms.create(SYNC_ALARM_NAME, { periodInMinutes: 1 });
  } catch (_err) {
    // ignore
  }
}

chrome.runtime.onInstalled.addListener(() => {
  setupContextMenu();
  setupSyncAlarm();
  flushOfflineQueue().then(() => refreshDailyGoalBadge());
});

chrome.runtime.onStartup.addListener(() => {
  setupContextMenu();
  setupSyncAlarm();
  flushOfflineQueue().then(() => refreshDailyGoalBadge());
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (!alarm || alarm.name !== SYNC_ALARM_NAME) return;
  flushOfflineQueue().then(() => refreshDailyGoalBadge());
});

chrome.tabs.onUpdated.addListener((_tabId, changeInfo) => {
  if (changeInfo && changeInfo.status === "complete") {
    getOfflineQueue().then((q) => {
      if (q.length > 0) {
        flushOfflineQueue().then(() => refreshDailyGoalBadge());
      } else {
        refreshDailyGoalBadge();
      }
    });
  }
});

function sendMessageToTab(tabId, payload) {
  if (!tabId) return;
  chrome.tabs.sendMessage(tabId, payload, () => {
    void chrome.runtime.lastError;
  });
}

function getKnownWordsCacheFromStorage() {
  return new Promise((resolve) => {
    try {
      chrome.storage.local.get([STORAGE_KNOWN_CACHE_KEY], (res) => {
        if (chrome.runtime.lastError || !res || !Array.isArray(res[STORAGE_KNOWN_CACHE_KEY])) {
          resolve(lexicalCache.knownWords || []);
          return;
        }
        lexicalCache.knownWords = res[STORAGE_KNOWN_CACHE_KEY];
        resolve(lexicalCache.knownWords);
      });
    } catch (_err) {
      resolve(lexicalCache.knownWords || []);
    }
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

// --- A. Offline Queue / Local Buffer (sm_offline_queue) ---

function getOfflineQueue() {
  return new Promise((resolve) => {
    try {
      chrome.storage.local.get([STORAGE_OFFLINE_QUEUE_KEY], (res) => {
        if (chrome.runtime.lastError || !res || !Array.isArray(res[STORAGE_OFFLINE_QUEUE_KEY])) {
          resolve([]);
          return;
        }
        resolve(res[STORAGE_OFFLINE_QUEUE_KEY]);
      });
    } catch (_err) {
      resolve([]);
    }
  });
}

function saveOfflineQueue(queue) {
  return new Promise((resolve) => {
    const safeList = Array.isArray(queue) ? queue : [];
    try {
      chrome.storage.local.set({ [STORAGE_OFFLINE_QUEUE_KEY]: safeList }, () => {
        resolve(safeList);
      });
    } catch (_err) {
      resolve(safeList);
    }
  });
}

async function enqueueOfflineAction(actionType, payload) {
  const queue = await getOfflineQueue();
  const entry = {
    id: `${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    type: actionType,
    payload,
    createdAt: new Date().toISOString()
  };
  queue.push(entry);
  await saveOfflineQueue(queue);
  updateOfflineQueueBadge(queue.length);
  return queue.length;
}

function updateOfflineQueueBadge(queueLen) {
  if (queueLen > 0) {
    try {
      chrome.action.setBadgeBackgroundColor({ color: "#d97706" });
      chrome.action.setBadgeText({ text: `Q${queueLen}` });
    } catch (_err) {
      // ignore
    }
  }
}

async function executeQueuedItem(item) {
  if (!item || !item.type) return { done: true };
  const p = item.payload || {};

  if (item.type === "CAPTURE") {
    const resp = await fetch(`${API_BASE}/api/extension/capture`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify(p)
    });
    if (!resp.ok && resp.status >= 500) {
      return { done: false, retry: true };
    }
    lexicalCache.expiresAt = 0;
    return { done: true };
  }

  if (item.type === "MARK_KNOWN") {
    const resp = await fetch(`${API_BASE}/api/known-words`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify({ word: p.word })
    });
    if (!resp.ok && resp.status >= 500) {
      return { done: false, retry: true };
    }
    return { done: true };
  }

  if (item.type === "UNMARK_KNOWN") {
    const resp = await fetch(`${API_BASE}/api/known-words/${encodeURIComponent(p.word || "")}`, {
      method: "DELETE",
      headers: { [SM_CLIENT_HEADER]: SM_CLIENT_VALUE }
    });
    if (!resp.ok && resp.status >= 500) {
      return { done: false, retry: true };
    }
    return { done: true };
  }

  if (item.type === "BULK_KNOWN") {
    const resp = await fetch(`${API_BASE}/api/known-words/bulk`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify(p)
    });
    if (!resp.ok && resp.status >= 500) {
      return { done: false, retry: true };
    }
    return { done: true };
  }

  return { done: true };
}

async function flushOfflineQueue() {
  if (isFlushingQueue) {
    const q = await getOfflineQueue();
    return { flushed: 0, remaining: q.length, online: false };
  }
  const queue = await getOfflineQueue();
  if (!queue.length) {
    return { flushed: 0, remaining: 0, online: true };
  }

  const health = await handleApiHealth();
  if (!health.online) {
    updateOfflineQueueBadge(queue.length);
    return { flushed: 0, remaining: queue.length, online: false };
  }

  isFlushingQueue = true;
  let flushed = 0;
  const remaining = [];
  let abortedOffline = false;

  try {
    for (let i = 0; i < queue.length; i++) {
      if (abortedOffline) {
        remaining.push(queue[i]);
        continue;
      }
      try {
        const res = await executeQueuedItem(queue[i]);
        if (res.done) {
          flushed += 1;
        } else {
          remaining.push(queue[i]);
          abortedOffline = true;
        }
      } catch (_netErr) {
        remaining.push(queue[i]);
        abortedOffline = true;
      }
    }
    await saveOfflineQueue(remaining);
    if (flushed > 0) {
      await handleGetLexicalProfile(true);
      await refreshDailyGoalBadge();
    } else if (remaining.length > 0) {
      updateOfflineQueueBadge(remaining.length);
    }
  } finally {
    isFlushingQueue = false;
  }

  return { flushed, remaining: remaining.length, online: !abortedOffline };
}

// --- B. Daily Goal Badge on Extension Icon ---

async function fetchStatusSummaryRaw() {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 3500);
    const response = await fetch(`${API_BASE}/api/extension/status-summary`, {
      method: "GET",
      signal: controller.signal
    });
    clearTimeout(timer);
    if (!response.ok) return null;
    return await response.json().catch(() => null);
  } catch (_err) {
    return null;
  }
}

async function refreshDailyGoalBadge() {
  const queue = await getOfflineQueue();
  const summary = await fetchStatusSummaryRaw();
  if (!summary) {
    if (queue.length > 0) {
      updateOfflineQueueBadge(queue.length);
    }
    return null;
  }

  const done = Number(summary.daily_cards_done || 0);
  const goal = Math.max(1, Number(summary.daily_cards_goal || 10));
  const badgeText = `${done}/${goal}`;
  const badgeColor = done >= goal ? "#16a34a" : "#DF7337";

  try {
    chrome.action.setBadgeBackgroundColor({ color: badgeColor });
    chrome.action.setBadgeText({ text: badgeText });
  } catch (_err) {
    // ignore
  }
  return summary;
}

// --- Known Words Handlers (with Offline Buffer Fallback) ---

async function handleMarkKnownWord(rawWord) {
  const normalized = normalizeExactWord(rawWord);
  if (!isValidExactSingleWord(normalized)) {
    return {
      ok: false,
      offline: false,
      error: "Selecione uma única palavra válida (com letras) para marcar como conhecida."
    };
  }

  await getKnownWordsCacheFromStorage();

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
    const queueLen = await enqueueOfflineAction("MARK_KNOWN", { word: normalized });
    const updatedSet = new Set(lexicalCache.knownWords || []);
    updatedSet.add(normalized);
    const updatedList = persistKnownWordsCache(Array.from(updatedSet));
    broadcastKnownWordsUpdate(normalized, "added", updatedList);

    return {
      ok: true,
      queued_offline: true,
      queue_length: queueLen,
      word: normalized,
      status: "queued",
      known_words: updatedList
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

  await getKnownWordsCacheFromStorage();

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
    const queueLen = await enqueueOfflineAction("UNMARK_KNOWN", { word: normalized });
    const updatedSet = new Set(lexicalCache.knownWords || []);
    updatedSet.delete(normalized);
    const updatedList = persistKnownWordsCache(Array.from(updatedSet));
    broadcastKnownWordsUpdate(normalized, "removed", updatedList);

    return {
      ok: true,
      queued_offline: true,
      queue_length: queueLen,
      word: normalized,
      status: "queued",
      known_words: updatedList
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

  await getKnownWordsCacheFromStorage();

  const bodyPayload = {};
  if (rawWords && rawWords.length > 0) bodyPayload.words = rawWords;
  if (rawText) bodyPayload.text = rawText;

  const endpoints = [
    `${API_BASE}/api/words/known/batch`,
    `${API_BASE}/api/known-words/bulk`,
    `${API_FALLBACK}/api/words/known/batch`,
    `${API_FALLBACK}/api/known-words/bulk`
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

  // Offline fallback: buffer locally & optimistically update local cache
  const queueLen = await enqueueOfflineAction("BULK_KNOWN", bodyPayload);
  const localWords = Array.isArray(rawWords)
    ? rawWords.map((w) => normalizeExactWord(w)).filter(Boolean)
    : Array.from(
        new Set(
          (rawText.match(/[a-zA-ZÀ-ÿ]+(?:['’-][a-zA-ZÀ-ÿ]+)*/g) || [])
            .map((w) => w.replace(/’/g, "'").trim().toLowerCase().replace(/^['-]+|['-]+$/g, ""))
            .filter((w) => w && /[a-zA-ZÀ-ÿ]/.test(w))
        )
      );
  const updatedSet = new Set(lexicalCache.knownWords || []);
  localWords.forEach((w) => updatedSet.add(w));
  const updatedList = persistKnownWordsCache(Array.from(updatedSet));
  broadcastKnownWordsUpdate("", "bulk_added", updatedList);

  return {
    ok: true,
    queued_offline: true,
    queue_length: queueLen,
    added_count: localWords.length,
    words_processed: localWords.length,
    words: localWords,
    known_words: updatedList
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
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    const activeTab = tabs && tabs[0];
    if (!activeTab || !activeTab.id) return;

    if (command === "open-miner-card") {
      sendMessageToTab(activeTab.id, {
        type: "SM_OPEN_CLIPPER",
        text: "",
        fromCommand: true,
        sourceUrl: activeTab.url || "",
        sourceTitle: activeTab.title || ""
      });
      return;
    }

    if (command === "toggle-xray-scanner") {
      sendMessageToTab(activeTab.id, {
        type: "SM_TOGGLE_XRAY"
      });
    }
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
    refreshDailyGoalBadge();
    return { ok: true, data };
  } catch (_err) {
    const queueLen = await enqueueOfflineAction("CAPTURE", payload);
    return {
      ok: true,
      queued_offline: true,
      queue_length: queueLen,
      data: {
        id: 0,
        term: payload.term || "",
        translation: payload.translation_override || "",
        definition: "",
        warning: `Sentence Miner offline — card salvo na fila local (${queueLen} aguardando sincronização automática).`
      }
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

async function handleGetStatusSummary() {
  const flushRes = await flushOfflineQueue();
  const queue = await getOfflineQueue();
  const summary = await refreshDailyGoalBadge();
  return {
    online: Boolean(summary),
    queue_count: queue.length,
    flushed_count: flushRes.flushed || 0,
    summary
  };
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
    const cachedKnown = await getKnownWordsCacheFromStorage();
    return { ok: false, offline: true, known_words: cachedKnown };
  }
}

async function handlePageScan(words) {
  const list = Array.isArray(words) ? words : [];
  try {
    const response = await fetch(`${API_BASE}/api/extension/page-scan`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify({ words: list })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return { ok: false, offline: false, error: data.detail || `Erro HTTP ${response.status}` };
    }
    return { ok: true, data };
  } catch (_err) {
    // Graceful local cache fallback when offline
    const cached = await getKnownWordsCacheFromStorage();
    const knownSet = new Set(cached.map((w) => String(w || "").toLowerCase()));
    const uniq = Array.from(new Set(list.map((w) => String(w || "").toLowerCase()).filter(Boolean)));
    const unknown = uniq.filter((w) => !knownSet.has(w));
    const total = uniq.length;
    const knownCount = total - unknown.length;
    return {
      ok: true,
      offline_fallback: true,
      data: {
        unknown_words: unknown,
        known_count: knownCount,
        total_unique: total,
        comprehension_pct: total > 0 ? Math.round((knownCount / total) * 1000) / 10 : 100.0
      }
    };
  }
}

async function handleIngestHtml(payload) {
  try {
    const response = await fetch(`${API_BASE}/api/extension/ingest-html`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify(payload || {})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return {
        ok: false,
        offline: false,
        error: data.detail || `Erro HTTP ${response.status} ao enviar página.`
      };
    }
    return { ok: true, data };
  } catch (_err) {
    return {
      ok: false,
      offline: true,
      error: "Sentence Miner offline. Abra o aplicativo (http://127.0.0.1:8000) para importar esta página."
    };
  }
}

async function handleQuickLookup(rawWord, rawSentence = "") {
  const cleanWord = String(rawWord || "").replace(/\s+/g, " ").trim();
  const cleanSentence = String(rawSentence || "").replace(/\s+/g, " ").trim();
  if (!cleanWord) return { ok: false, error: "Palavra vazia." };
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    let response;
    if (cleanSentence) {
      response = await fetch(`${API_BASE}/api/extension/quick-lookup`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
        },
        body: JSON.stringify({
          word: cleanWord.slice(0, 120),
          sentence: cleanSentence.slice(0, 1000)
        }),
        signal: controller.signal
      });
    } else {
      response = await fetch(
        `${API_BASE}/api/extension/quick-lookup?word=${encodeURIComponent(cleanWord)}`,
        { method: "GET", signal: controller.signal }
      );
    }
    clearTimeout(timer);
    if (!response.ok) {
      return { ok: false, offline: false, error: `Erro HTTP ${response.status}` };
    }
    const data = await response.json().catch(() => ({}));
    return { ok: true, data };
  } catch (_err) {
    return { ok: false, offline: true, error: "Sentence Miner offline." };
  }
}

async function handleFetchTtsAudio(text, voice = "en-US-AndrewNeural") {
  const cleanText = String(text || "").trim();
  if (!cleanText) return { ok: false };
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    const url = `${API_BASE}/api/tts?text=${encodeURIComponent(cleanText)}&voice=${encodeURIComponent(voice)}`;
    const response = await fetch(url, { method: "GET", signal: controller.signal });
    clearTimeout(timer);
    if (!response.ok) return { ok: false };
    const buf = await response.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = "";
    const chunkSize = 8192;
    for (let i = 0; i < bytes.length; i += chunkSize) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    const base64 = btoa(binary);
    return { ok: true, dataUrl: `data:audio/mpeg;base64,${base64}` };
  } catch (_err) {
    return { ok: false, offline: true };
  }
}

async function handleImportYoutubeMusic(url) {
  try {
    const response = await fetch(`${API_BASE}/api/music/import`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        [SM_CLIENT_HEADER]: SM_CLIENT_VALUE
      },
      body: JSON.stringify({ url: String(url || "").trim() })
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      return {
        ok: false,
        offline: false,
        error: data.detail || `Erro HTTP ${response.status} ao importar música.`
      };
    }
    return { ok: true, data };
  } catch (_err) {
    return {
      ok: false,
      offline: true,
      error: "Sentence Miner offline. Abra o aplicativo para estudar esta música."
    };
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
    `${API_BASE}/api/reverso/examples?term=${encoded}`,
    `${API_BASE}/api/extension/examples?term=${encoded}`,
    `${API_FALLBACK}/api/reverso/examples?term=${encoded}`,
    `${API_FALLBACK}/api/extension/examples?term=${encoded}`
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
    // Only override per-tab badge when non-empty; clearing restores global daily-goal badge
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
    handleApiHealth().then(async (res) => {
      const queue = await getOfflineQueue();
      if (res.online && queue.length > 0) {
        await flushOfflineQueue();
      }
      const afterQ = await getOfflineQueue();
      sendResponse({ ...res, queue_count: afterQ.length });
    });
    return true;
  }

  if (message.type === "SM_GET_STATUS_SUMMARY") {
    handleGetStatusSummary().then(sendResponse);
    return true;
  }

  if (message.type === "SM_FLUSH_OFFLINE_QUEUE") {
    flushOfflineQueue().then(sendResponse);
    return true;
  }

  if (message.type === "SM_GET_LEXICAL_PROFILE") {
    handleGetLexicalProfile(Boolean(message.forceRefresh)).then(sendResponse);
    return true;
  }

  if (message.type === "SM_PAGE_SCAN") {
    handlePageScan(message.words).then(sendResponse);
    return true;
  }

  if (message.type === "SM_INGEST_HTML") {
    handleIngestHtml(message.payload).then(sendResponse);
    return true;
  }

  if (message.type === "SM_QUICK_LOOKUP" || message.type === "SM_OVERLAY_QUICK_LOOKUP") {
    handleQuickLookup(message.word, message.sentence || "").then(sendResponse);
    return true;
  }

  if (message.type === "SM_FETCH_TTS_AUDIO") {
    handleFetchTtsAudio(message.text, message.voice).then(sendResponse);
    return true;
  }

  if (message.type === "SM_IMPORT_YOUTUBE_MUSIC") {
    handleImportYoutubeMusic(message.url).then(sendResponse);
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
