import { $ } from './dom.js';
import { appState } from './state.js';
import { getLang } from './i18n.js';
import { toast } from './modal.js';
import {
  engineAttribution,
  getEngineInfo,
  isEngineRuntimeReady,
  normalizeEngine,
  shouldPollEngineDownload,
} from './engine_logic.js';

let enginePollTimer = null;
let enginePollActiveId = null;
let onEngineChangeCb = () => {};
let refreshBusyCb = () => {};
let refreshStorageCb = () => {};

export function configureEngines({ onEngineChange, refreshBusy, refreshStorage } = {}) {
  if (onEngineChange) onEngineChangeCb = onEngineChange;
  if (refreshBusy) refreshBusyCb = refreshBusy;
  if (refreshStorage) refreshStorageCb = refreshStorage;
}

export function stopEnginePolling() {
  if (enginePollTimer !== null) {
    clearInterval(enginePollTimer);
    enginePollTimer = null;
  }
  enginePollActiveId = null;
}

function renderAttributionElement(el, info) {
  if (!el) return;
  const attr = engineAttribution(info, getLang());
  if (!attr) {
    el.hidden = true;
    el.replaceChildren();
    return;
  }
  const nodes = [];
  if (attr.url && /^https?:\/\//i.test(attr.url)) {
    const link = document.createElement('a');
    link.href = attr.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = attr.text;
    nodes.push(link);
  } else {
    nodes.push(document.createTextNode(attr.text));
  }
  if (attr.commercialNote) {
    nodes.push(document.createTextNode(` · ${attr.commercialNote}`));
  }
  el.replaceChildren(...nodes);
  el.hidden = false;
}

export function renderEngineToggle() {
  const current = normalizeEngine(appState.engine);
  const isPaxa = current === 'paxa';

  document.querySelectorAll('[data-engine]').forEach(btn => {
    const active = btn.dataset.engine === current;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-checked', String(active));
  });

  const langSelect = $('language');
  const paxaLangDisplay = $('paxa-language-display');
  if (langSelect) {
    langSelect.hidden = isPaxa;
    langSelect.disabled = isPaxa;
  }
  if (paxaLangDisplay) paxaLangDisplay.hidden = !isPaxa;

  renderAttributionElement(
    $('engine-attribution'),
    getEngineInfo(appState.enginesData, current),
  );
}

export function renderPaxaRuntimeBanner() {
  const banner = $('paxa-runtime-banner');
  if (!banner) return;

  const data = appState.enginesData;
  if (normalizeEngine(appState.engine) !== 'paxa' || !data || isEngineRuntimeReady('paxa', data)) {
    banner.hidden = true;
    return;
  }

  const info = getEngineInfo(data, 'paxa');
  if (!info) {
    banner.hidden = true;
    return;
  }

  banner.hidden = false;
  renderAttributionElement($('paxa-runtime-attribution'), info);

  const isEn = getLang() === 'en';
  const status = info.download_status || 'not_downloaded';
  const isDownloading = ['downloading', 'cancelling'].includes(status);
  const isCancelling = status === 'cancelling';
  const pct = Math.max(0, Math.min(100, Number(info.download_progress) || 0));
  const rawSize = String(info.download_size || '').trim();
  const sizeLabel = rawSize
    ? (isEn ? rawSize.replace(/^ประมาณ\s*/u, '~') : rawSize)
    : (isEn ? '~180 MB' : 'ประมาณ 180 MB');

  const titleEl = $('paxa-runtime-title');
  const subEl = $('paxa-runtime-sub');
  const progWrap = $('paxa-runtime-progress-wrap');
  const progFill = $('paxa-runtime-progress-fill');
  const progPct = $('paxa-runtime-pct');
  const btnDownload = $('btn-download-paxa-runtime');
  const btnCancel = $('btn-cancel-paxa-runtime');
  const errEl = $('paxa-runtime-error');

  if (isDownloading) {
    if (titleEl) {
      titleEl.textContent = isCancelling
        ? (isEn ? 'Cancelling Paxa ASR runtime download...' : 'กำลังยกเลิกการดาวน์โหลด Paxa ASR runtime...')
        : (isEn ? 'Downloading Paxa ASR runtime...' : 'กำลังดาวน์โหลด Paxa ASR runtime...');
    }
    if (subEl) {
      subEl.textContent = isEn
        ? 'Setting up the local CPU sidecar for Thai-English transcription.'
        : 'กำลังติดตั้งส่วนเสริม CPU สำหรับถอดเสียงภาษาไทย-อังกฤษบนเครื่อง';
    }
    if (progWrap) progWrap.hidden = false;
    if (progFill) progFill.style.width = `${pct}%`;
    if (progPct) progPct.textContent = `${pct}%`;
    if (btnDownload) btnDownload.hidden = true;
    if (btnCancel) {
      btnCancel.hidden = false;
      btnCancel.disabled = isCancelling;
    }
    if (errEl) {
      errEl.hidden = true;
      errEl.textContent = '';
    }
    return;
  }

  if (titleEl) {
    titleEl.textContent = isEn
      ? 'Paxa ASR runtime required'
      : 'ต้องติดตั้ง Paxa ASR runtime ก่อนใช้งาน';
  }
  if (subEl) {
    subEl.textContent = isEn
      ? `One-click local CPU sidecar (${sizeLabel}) • Required before transcribing with Paxa ASR.`
      : `ติดตั้งส่วนเสริม CPU บนเครื่อง (${sizeLabel}) • จำเป็นก่อนเริ่มถอดเสียงด้วย Paxa ASR`;
  }
  if (progWrap) progWrap.hidden = true;
  if (btnCancel) btnCancel.hidden = true;
  if (btnDownload) {
    btnDownload.hidden = false;
    btnDownload.disabled = !info.download_available;
    btnDownload.textContent = status === 'failed'
      ? (isEn ? `Retry Download (${sizeLabel})` : `ลองดาวน์โหลดใหม่ (${sizeLabel})`)
      : (isEn ? `Download Paxa Runtime (${sizeLabel})` : `ดาวน์โหลด Paxa Runtime (${sizeLabel})`);
  }
  if (errEl) {
    if (status === 'failed' && info.download_error) {
      errEl.textContent = info.download_error;
      errEl.hidden = false;
    } else {
      errEl.textContent = '';
      errEl.hidden = true;
    }
  }
}

function startEngineDownloadPolling(engineId) {
  stopEnginePolling();
  enginePollActiveId = engineId;

  const pollOnce = async () => {
    try {
      const response = await fetch('/api/engines/download-status');
      if (!response.ok) {
        stopEnginePolling();
        return;
      }
      const snapshots = await response.json();
      const snap = snapshots?.[engineId];
      const info = getEngineInfo(appState.enginesData, engineId);
      if (info && snap) {
        info.download_status = snap.status;
        info.download_progress = snap.progress ?? 0;
        info.download_error = snap.error || null;
        renderPaxaRuntimeBanner();
      }

      const terminal = !snap || ['completed', 'failed', 'cancelled'].includes(snap.status);
      if (terminal) {
        stopEnginePolling();
        await loadEngines();
        refreshStorageCb();
        refreshBusyCb();
        const isEn = getLang() === 'en';
        if (snap?.status === 'completed') {
          toast(isEn ? 'Paxa ASR runtime installed and ready' : 'ติดตั้ง Paxa ASR runtime พร้อมใช้งานแล้ว');
        } else if (snap?.status === 'failed' && snap.error) {
          toast(snap.error, 'error');
        }
      }
    } catch (error) {
      console.error('Engine download status poll error:', error);
      stopEnginePolling();
    }
  };

  enginePollTimer = setInterval(pollOnce, 1000);
}

export async function loadEngines() {
  try {
    const response = await fetch('/api/engines');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Failed to read engines');
    appState.enginesData = data;

    if (shouldPollEngineDownload(data, 'paxa')) {
      startEngineDownloadPolling('paxa');
    } else if (enginePollActiveId === 'paxa') {
      stopEnginePolling();
    }

    renderEngineToggle();
    renderPaxaRuntimeBanner();
    refreshBusyCb();
    return data;
  } catch (error) {
    console.error('loadEngines failed:', error);
    return null;
  }
}

export async function downloadEngineRuntime(engineId = 'paxa') {
  const target = normalizeEngine(engineId);
  try {
    const response = await fetch(`/api/engines/${encodeURIComponent(target)}/download`, {
      method: 'POST',
    });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error || 'Engine download failed', 'error');
      return;
    }
    if (data.status === 'installed') {
      await loadEngines();
      refreshStorageCb();
      return;
    }
    const info = getEngineInfo(appState.enginesData, target);
    if (info) {
      info.download_status = data.status || 'downloading';
      info.download_progress = 0;
      info.download_error = null;
    }
    renderPaxaRuntimeBanner();
    startEngineDownloadPolling(target);
  } catch (error) {
    toast(error.message || 'Engine download failed', 'error');
  }
}

export async function cancelEngineRuntime(engineId = 'paxa') {
  const target = normalizeEngine(engineId);
  try {
    const response = await fetch(`/api/engines/${encodeURIComponent(target)}/cancel`, { method: 'POST' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      toast(data.error || 'Cancel failed', 'error');
      return;
    }
    const info = getEngineInfo(appState.enginesData, target);
    if (info) info.download_status = data.status || 'cancelling';
    renderPaxaRuntimeBanner();
    if (!enginePollTimer || enginePollActiveId !== target) {
      startEngineDownloadPolling(target);
    }
  } catch (error) {
    toast(error.message || 'Cancel failed', 'error');
  }
}

export function setEngine(nextEngine, { persist = true } = {}) {
  const target = normalizeEngine(nextEngine);
  if (persist && target === appState.engine) return;
  appState.engine = target;
  renderEngineToggle();
  renderPaxaRuntimeBanner();
  onEngineChangeCb({ engine: appState.engine, persist });
}

export function bindEngineEvents() {
  document.querySelectorAll('[data-engine]').forEach(btn => {
    btn.addEventListener('click', () => {
      if (appState.busy) return;
      setEngine(btn.dataset.engine, { persist: true });
    });
  });

  $('btn-download-paxa-runtime')?.addEventListener('click', () => {
    downloadEngineRuntime('paxa');
  });

  $('btn-cancel-paxa-runtime')?.addEventListener('click', () => {
    cancelEngineRuntime('paxa');
  });
}
