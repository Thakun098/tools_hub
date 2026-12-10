/* ============================================================================
   Tools Hub — Shared Theme & Locale Sync Bridge (window.ToolsHubBridge)
   Loaded by both the Hub Shell and embedded/standalone Plugins.
   ============================================================================ */
(function (global) {
  'use strict';

  var THEME_KEY = 'tools-hub-theme';
  var LANG_KEY = 'tools-hub-lang';
  var MSG_TYPE = 'tools-hub-sync';

  var listeners = [];
  var currentTheme = 'dark';
  var currentLang = 'th';

  function normalizeTheme(value) {
    if (value === 'light' || value === 'editorial') return 'light';
    if (value === 'dark' || value === 'terminal') return 'dark';
    return 'dark';
  }

  function normalizeLang(value) {
    if (value === 'en') return 'en';
    if (value === 'th') return 'th';
    return 'th';
  }

  function readStorage(key) {
    try {
      return global.localStorage ? global.localStorage.getItem(key) : null;
    } catch (_) {
      return null;
    }
  }

  function writeStorage(key, value) {
    try {
      if (global.localStorage) {
        global.localStorage.setItem(key, value);
      }
    } catch (_) {
      /* ignore quota / privacy mode errors */
    }
  }

  function applyToDocument(theme, lang) {
    var root = global.document && global.document.documentElement;
    if (!root) return;
    root.dataset.theme = theme;
    root.dataset.lang = lang;
    root.lang = lang;
  }

  function notify() {
    var snapshot = { theme: currentTheme, lang: currentLang };
    for (var i = 0; i < listeners.length; i++) {
      try {
        listeners[i](snapshot);
      } catch (err) {
        if (global.console && global.console.error) {
          global.console.error('[ToolsHubBridge] listener error:', err);
        }
      }
    }
  }

  function setTheme(theme, options) {
    var next = normalizeTheme(theme);
    var persist = !options || options.persist !== false;
    var changed = next !== currentTheme;
    currentTheme = next;
    applyToDocument(currentTheme, currentLang);
    if (persist) {
      writeStorage(THEME_KEY, currentTheme);
    }
    if (changed) {
      notify();
    }
    return currentTheme;
  }

  function setLang(lang, options) {
    var next = normalizeLang(lang);
    var persist = !options || options.persist !== false;
    var changed = next !== currentLang;
    currentLang = next;
    applyToDocument(currentTheme, currentLang);
    if (persist) {
      writeStorage(LANG_KEY, currentLang);
    }
    if (changed) {
      notify();
    }
    return currentLang;
  }

  function isEmbedded() {
    try {
      return global.self !== global.top;
    } catch (_) {
      return true;
    }
  }

  function onChange(cb) {
    if (typeof cb !== 'function') return function () {};
    listeners.push(cb);
    return function unsubscribe() {
      var idx = listeners.indexOf(cb);
      if (idx !== -1) listeners.splice(idx, 1);
    };
  }

  function syncIframe(iframe) {
    if (!iframe || !iframe.contentWindow) return;
    try {
      iframe.contentWindow.postMessage(
        { type: MSG_TYPE, theme: currentTheme, lang: currentLang },
        global.location.origin
      );
    } catch (_) {
      /* ignore detached / cross-origin frame */
    }
  }

  // Initialize from localStorage immediately (before first paint)
  var storedTheme = readStorage(THEME_KEY);
  var storedLang = readStorage(LANG_KEY);
  currentTheme = storedTheme ? normalizeTheme(storedTheme) : 'dark';
  currentLang = storedLang ? normalizeLang(storedLang) : 'th';
  if (storedTheme && storedTheme !== currentTheme) {
    writeStorage(THEME_KEY, currentTheme);
  }
  applyToDocument(currentTheme, currentLang);

  // Sync across tabs via storage event
  global.addEventListener('storage', function (event) {
    if (!event) return;
    if (event.key === THEME_KEY && event.newValue) {
      setTheme(event.newValue, { persist: false });
    } else if (event.key === LANG_KEY && event.newValue) {
      setLang(event.newValue, { persist: false });
    }
  });

  // Sync from parent Hub shell via postMessage
  global.addEventListener('message', function (event) {
    if (!event || event.origin !== global.location.origin) return;
    var data = event.data;
    if (!data || data.type !== MSG_TYPE) return;
    var changed = false;
    if (typeof data.theme === 'string') {
      var nextTheme = normalizeTheme(data.theme);
      if (nextTheme !== currentTheme) {
        currentTheme = nextTheme;
        changed = true;
      }
    }
    if (typeof data.lang === 'string') {
      var nextLang = normalizeLang(data.lang);
      if (nextLang !== currentLang) {
        currentLang = nextLang;
        changed = true;
      }
    }
    applyToDocument(currentTheme, currentLang);
    if (changed) {
      notify();
    }
  });

  global.ToolsHubBridge = {
    getTheme: function () { return currentTheme; },
    setTheme: function (theme) { return setTheme(theme); },
    getLang: function () { return currentLang; },
    setLang: function (lang) { return setLang(lang); },
    onChange: onChange,
    isEmbedded: isEmbedded,
    syncIframe: syncIframe,
  };
})(window);
