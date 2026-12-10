import { $, formatEta } from './js/dom.js';
import { appState } from './js/state.js';
import { formatBytes, installBaseUrlInterceptors } from './js/api.js';
import { applyTheme, getLang, initBridgeSync, onLangChange, t } from './js/i18n.js';
import { confirmModal, toast } from './js/modal.js';
import { mergeLogs } from './js/log_merge.js';
import { canStartTranscription } from './js/engine_logic.js';
import {
  bindEngineEvents,
  configureEngines,
  loadEngines,
  renderEngineToggle,
  renderPaxaRuntimeBanner,
  setEngine,
} from './js/engines.js';
import {
  bindComputeEvents,
  configureCompute,
  loadComputeBackends,
  updateComputeControls,
} from './js/compute.js';
import {
  bindStorageEvents,
  configureStorage,
  loadModelsAndStorage,
  loadStorageSummary,
  renderModels,
} from './js/storage.js';
import {
  bindGlossaryEvents,
  configureGlossary,
  loadGlossary,
} from './js/glossary.js';
import {
  bindEditorEvents,
  checkpoint,
  configureEditor,
  currentSubtitleStyle,
  importSrtFile,
  openEditor,
  redo,
  renderCues,
  saveSrt,
  setDirty,
  undo,
  updateBackToEditorButton,
  updateExportLabels,
} from './js/editor.js';

// Install data-base-url prefixing for fetch & XMLHttpRequest before any API call
installBaseUrlInterceptors();

/* ============================================================================
   PREFERENCES
   ============================================================================ */
function preferencePayload() {
  const payload = {
    theme: document.documentElement.dataset.theme || 'dark',
    engine: appState.engine,
    language: $('language')?.value || 'auto',
    threads: $('threads')?.value || null,
    compute_mode: $('compute-mode')?.value || 'cpu',
    gpu_backend: $('gpu-backend')?.value || 'auto',
  };
  if ($('model-select')?.value) payload.model = $('model-select').value;
  if (appState.fonts.length) payload.subtitle_style = currentSubtitleStyle();
  return payload;
}

function schedulePreferences() {
  if (!appState.preferencesLoaded) return;
  clearTimeout(appState.preferenceTimer);
  appState.preferenceTimer = setTimeout(savePreferences, 500);
}

async function savePreferences() {
  try {
    const response = await fetch('/api/preferences', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(preferencePayload()),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    appState.preferences = data;
  } catch (error) {
    console.error('Failed to save preferences:', error);
  }
}

async function loadPreferences() {
  try {
    const response = await fetch('/api/preferences');
    const data = await response.json();
    if (response.ok) appState.preferences = data || {};
  } catch (error) {
    console.error(error);
  }
  appState.preferencesLoaded = true;

  // Only apply saved preference theme if NOT embedded in Hub (Hub owns theme when embedded)
  const embedded = Boolean(window.ToolsHubBridge?.isEmbedded?.());
  if (!embedded && appState.preferences.theme) {
    applyTheme(appState.preferences.theme, { persist: false });
  }
  if (appState.preferences.language) $('language').value = appState.preferences.language;
  if (appState.preferences.threads !== undefined && appState.preferences.threads !== null) {
    $('threads').value = appState.preferences.threads;
  }
  if (appState.preferences.compute_mode) $('compute-mode').value = appState.preferences.compute_mode;
  if (appState.preferences.gpu_backend) $('gpu-backend').value = appState.preferences.gpu_backend;
  setEngine(appState.preferences.engine, { persist: false });
}

/* ============================================================================
   BUSY STATE & FILE SELECTION (WITH 409 DIALOG BUSY PROTECTION)
   ============================================================================ */
function setBusy(value) {
  appState.busy = value;
  const hasInput = Boolean(appState.file || appState.localSelection);
  const canStart = canStartTranscription({
    busy: value,
    hasInput,
    selectedModel: $('model-select')?.value,
    readyModels: appState.ready,
    engine: appState.engine,
    enginesData: appState.enginesData,
  });
  $('start-btn').disabled = !canStart;
  document.querySelectorAll('[data-engine]').forEach(btn => {
    btn.disabled = value;
  });
  const removeBtn = $('remove-file');
  if (removeBtn) removeBtn.disabled = value;
  $('choose-local-file').disabled = value || appState.selectingLocalFile;
  $('browser-upload').disabled = value;
  $('btn-import-srt').disabled = value;
}

function clearSelectedFile() {
  appState.file = null;
  appState.localSelection = null;
  $('file-input').value = '';
  $('selected-file-pill').hidden = true;
  $('local-preflight').hidden = true;
  $('upload-zone').classList.remove('has-file');
  setBusy(false);
}

function selectBrowserFile(file) {
  if (appState.busy || !file) return;
  appState.localSelection = null;
  $('local-preflight').hidden = true;
  appState.file = file;
  appState.editorName = file.name;
  $('selected-file-name').textContent = file.name;
  const isEn = getLang() === 'en';
  $('selected-file-meta').textContent = `${formatBytes(file.size)} • ${file.type || (isEn ? 'Media file' : 'ไฟล์สื่อ')} • ${isEn ? 'Browser upload' : 'อัปโหลดผ่านเบราว์เซอร์'}`;
  $('selected-file-pill').hidden = false;
  $('upload-zone').classList.add('has-file');
  setBusy(false);
}

function showPreflight(data) {
  const box = $('local-preflight');
  if (!box || !data) return;
  const seconds = Math.round(data.duration_seconds || 0);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const wav = ((data.estimated_wav_bytes || 0) / 1048576).toFixed(0);
  const free = ((data.recommended_free_bytes || 0) / 1048576).toFixed(0);
  const isEn = getLang() === 'en';
  box.textContent = isEn
    ? `Preflight OK: ${hours ? `${hours}h ` : ''}${minutes}m • Temp WAV ~${wav} MB • Recommended free space ≥ ${free} MB`
    : `ตรวจไฟล์แล้ว: ความยาว ${hours ? `${hours} ชม. ` : ''}${minutes} นาที • WAV ชั่วคราว ~${wav} MB • แนะนำพื้นที่ว่างอย่างน้อย ${free} MB`;
  box.hidden = false;
}

async function chooseLocalFile() {
  if (appState.busy || appState.selectingLocalFile) return;
  appState.selectingLocalFile = true;
  $('choose-local-file').disabled = true;
  try {
    const response = await fetch('/api/local-selection', { method: 'POST' });
    const data = await response.json();
    if (response.status === 409) {
      toast(
        getLang() === 'en'
          ? 'File dialog is already open — please check your Windows taskbar.'
          : 'หน้าต่างเลือกไฟล์เปิดอยู่แล้ว กรุณาตรวจสอบที่แถบงาน Windows',
        'error',
      );
      return;
    }
    if (!response.ok) throw new Error(data.error || 'Failed to select file');
    if (data.cancelled) return;

    appState.file = null;
    $('file-input').value = '';
    appState.localSelection = data.selection_id;
    appState.editorName = data.name;

    const isEn = getLang() === 'en';
    $('selected-file-name').textContent = data.name;
    $('selected-file-meta').textContent = `${formatBytes(data.size)} • ${isEn ? 'Direct local read (no copy)' : 'อ่านจากที่เดิมโดยไม่คัดลอก'}`;
    $('selected-file-pill').hidden = false;
    $('upload-zone').classList.add('has-file');
    showPreflight(data.preflight);
  } catch (error) {
    toast(error.message, 'error');
  } finally {
    appState.selectingLocalFile = false;
    setBusy(appState.busy);
  }
}

/* ============================================================================
   MULTI-STAGE TRANSCRIPTION JOB (NO 0% FLICKER + FIXED CANCEL RACE)
   ============================================================================ */
function updateStageChips(status) {
  const order = {
    reserved: 0,
    uploading: 0,
    preflighting: 1,
    starting: 1,
    queued: 1,
    converting: 2,
    extracting: 2,
    transcribing: 3,
    segmenting: 4,
    completed: 5,
  };
  const step = order[status] ?? 0;
  const chips = [
    ['st-preflight', 1],
    ['st-audio', 2],
    ['st-whisper', 3],
    ['st-segment', 4],
  ];
  chips.forEach(([id, idx]) => {
    const el = $(id);
    if (!el) return;
    el.classList.toggle('done', step > idx);
    el.classList.toggle('active', step === idx);
  });
}

function uploadProgressTracker(etaId, percentId, barId) {
  const started = performance.now();
  let previousTime = started;
  let previousBytes = 0;
  let smoothedSpeed = 0;

  return event => {
    if (!event.lengthComputable) return;
    const now = performance.now();
    const elapsed = Math.max((now - previousTime) / 1000, 0.001);
    const delta = Math.max(0, event.loaded - previousBytes);
    const instant = delta / elapsed;
    smoothedSpeed = smoothedSpeed ? smoothedSpeed * 0.72 + instant * 0.28 : instant;
    previousTime = now;
    previousBytes = event.loaded;

    const pct = Math.round((event.loaded * 100) / event.total);
    $(percentId).textContent = `${pct}%`;
    $(barId).style.width = `${pct}%`;
    $(etaId).textContent =
      now - started < 900 || !smoothedSpeed
        ? (getLang() === 'en' ? 'Estimating...' : 'กำลังประเมินเวลา...')
        : formatEta((event.total - event.loaded) / smoothedSpeed);
  };
}

function stopPolling() {
  if (appState.polling) {
    clearInterval(appState.polling);
    appState.polling = null;
  }
}

function startPolling() {
  stopPolling();
  pollJob();
  appState.polling = setInterval(pollJob, 1000);
}

function showCancelled(message) {
  stopPolling();
  appState.isUploading = false;
  $('progress-status').textContent = message;
  $('progress-percent').textContent = '—';
  $('cancel-job').disabled = true;
  appState.taskId = null;
  setBusy(false);
}

function showError(message) {
  stopPolling();
  appState.isUploading = false;
  $('progress-status').textContent = t('status_failed');
  $('progress-percent').textContent = 'ERROR';
  const logs = $('logs');
  logs.textContent += `${logs.textContent ? '\n' : ''}${message}`;
  $('cancel-job').disabled = true;
  appState.taskId = null;
  setBusy(false);
  toast(message, 'error');
}

async function pollJob() {
  const taskId = appState.taskId;
  // Guard: never let pollJob overwrite upload progress while XHR upload is active (fixes 0% flicker!)
  if (!taskId || appState.isUploading) return;

  try {
    const response = await fetch(`/api/transcribe/status/${taskId}?since=${appState.logState?.total || 0}`);
    const data = await response.json();
    if (appState.taskId !== taskId || appState.isUploading) return;
    if (data.error && data.status !== 'failed') {
      showError(data.error);
      return;
    }

    appState.logState = mergeLogs(appState.logState, data);
    const logsEl = $('logs');
    logsEl.textContent = appState.logState.lines.join('\n');
    logsEl.scrollTop = logsEl.scrollHeight;

    const statusKey = `status_${data.status}`;
    $('progress-status').textContent = t(statusKey) !== statusKey ? t(statusKey) : data.status;
    $('progress-percent').textContent = `${data.progress || 0}%`;
    $('job-progress').style.width = `${data.progress || 0}%`;
    $('progress-eta').textContent =
      data.status === 'queued'
        ? (getLang() === 'en' ? 'Waiting in queue...' : 'กำลังรอเริ่มงาน...')
        : formatEta(data.eta_seconds);
    updateStageChips(data.status);

    if (data.status === 'completed') {
      appState.hasVideo = Boolean(data.has_video);
      appState.editorName = data.input_name || appState.editorName;
      stopPolling();
      $('cancel-job').disabled = true;
      await openEditor({ mediaAvailable: true });
      loadStorageSummary();
    } else if (data.status === 'cancelled') {
      showCancelled(getLang() === 'en' ? 'Job cancelled and temp files removed' : 'ยกเลิกงานและลบไฟล์ชั่วคราวแล้ว');
    } else if (data.status === 'failed') {
      showError(data.error || t('status_failed'));
    }
  } catch (error) {
    console.error(error);
  }
}

async function beginJob() {
  if ((!appState.file && !appState.localSelection) || appState.busy) return;
  setBusy(true);
  schedulePreferences();
  appState.taskId = null;
  appState.logState = { lines: [], total: 0 };

  $('progress-container').hidden = false;
  $('logs').textContent = '';
  $('progress-status').textContent = t('status_reserved');
  $('progress-percent').textContent = '0%';
  $('job-progress').style.width = '0%';
  $('progress-eta').textContent = getLang() === 'en' ? 'Preparing...' : 'กำลังเตรียมงาน...';
  $('cancel-job').disabled = false;
  updateStageChips('reserved');
  $('progress-container').scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  try {
    const reservedRes = await fetch('/api/transcribe/reservations', { method: 'POST' });
    const reserved = await reservedRes.json();
    if (!reservedRes.ok) {
      throw new Error(typeof reserved.error === 'string' ? reserved.error : reserved.error?.message || 'Reservation failed');
    }
    appState.taskId = reserved.task_id;

    const form = new FormData();
    if (appState.file) form.append('file', appState.file);
    else form.append('selection_id', appState.localSelection);
    form.append('model', $('model-select').value);
    form.append('language', $('language').value);
    form.append('threads', $('threads').value);
    form.append('compute_mode', $('compute-mode').value);
    form.append('gpu_backend', $('gpu-backend').value);

    const endpoint = `/api/transcribe?task_id=${encodeURIComponent(appState.taskId)}`;

    if (!appState.file) {
      // Local selection — start polling immediately
      appState.isUploading = false;
      startPolling();
      const response = await fetch(endpoint, { method: 'POST', body: form });
      const data = await response.json();
      if (!response.ok) {
        if (data.status === 'cancelled') return;
        throw new Error(typeof data.error === 'string' ? data.error : data.error?.message || 'Start failed');
      }
      return;
    }

    // Browser upload — track XHR upload progress first, start pollJob ONLY after upload completes!
    appState.isUploading = true;
    $('progress-status').textContent = t('status_uploading');
    updateStageChips('uploading');

    const xhr = new XMLHttpRequest();
    appState.xhr = xhr;
    xhr.open('POST', endpoint);
    xhr.upload.onprogress = uploadProgressTracker('progress-eta', 'progress-percent', 'job-progress');
    xhr.upload.onload = () => {
      appState.isUploading = false;
      $('progress-status').textContent = t('status_preflighting');
      $('progress-eta').textContent = getLang() === 'en' ? 'Preparing transcription...' : 'กำลังเตรียมงานถอดเสียง...';
      updateStageChips('preflighting');
      startPolling();
    };
    xhr.onload = () => {
      appState.xhr = null;
      appState.isUploading = false;
      let data = {};
      try {
        data = JSON.parse(xhr.responseText);
      } catch {}
      if (xhr.status < 200 || xhr.status >= 300) {
        if (data.status === 'cancelled') return;
        showError(typeof data.error === 'string' ? data.error : data.error?.message || 'Start failed');
      } else if (!appState.polling) {
        startPolling();
      }
    };
    xhr.onerror = () => {
      appState.xhr = null;
      appState.isUploading = false;
      showError(getLang() === 'en' ? 'Connection error' : 'ติดต่อโปรแกรมไม่สำเร็จ');
    };
    xhr.onabort = () => {
      appState.xhr = null;
      appState.isUploading = false;
    };
    xhr.send(form);
  } catch (error) {
    showError(error.message);
  }
}

async function cancelActiveJob() {
  const isEn = getLang() === 'en';
  const choice = await confirmModal({
    title: isEn ? 'Cancel transcription?' : 'ยกเลิกงานถอดเสียง?',
    body: isEn
      ? 'Temporary files and incomplete results will be removed.'
      : 'ไฟล์ชั่วคราวและผลลัพธ์ที่ยังไม่สมบูรณ์จะถูกลบ',
    confirmText: isEn ? 'Cancel job' : 'ยกเลิกงาน',
    cancelText: isEn ? 'Keep running' : 'ทำงานต่อ',
    danger: true,
  });
  if (choice !== 'confirm') return;

  const taskId = appState.taskId;
  $('cancel-job').disabled = true;
  $('progress-status').textContent = t('status_cancelling');
  appState.isUploading = false;

  if (appState.xhr) {
    appState.xhr.abort();
    appState.xhr = null;
  }

  // Fix cancel race: await /cancel before resetting busy state
  if (taskId) {
    try {
      await fetch(`/api/transcribe/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' });
    } catch (err) {
      console.error('Cancel request failed:', err);
    }
  }
  showCancelled(isEn ? 'Job cancelled' : 'ยกเลิกงานแล้ว');
}

/* ============================================================================
   AUTO-BACKUP RECOVERY
   ============================================================================ */
async function checkEditorBackup() {
  try {
    const response = await fetch('/api/editor-backup');
    const data = await response.json();
    if (!response.ok || !data.available || !data.dirty) return;
    const dateStr = new Date(data.saved_at * 1000).toLocaleString(getLang() === 'en' ? 'en-US' : 'th-TH');
    $('recovery-summary').textContent = getLang() === 'en'
      ? `${data.input_name || 'Subtitle Editor'} • ${data.cue_count || 0} cues • Saved ${dateStr}`
      : `${data.input_name || 'Subtitle Editor'} • ${data.cue_count || 0} ช่วง • สำรองเมื่อ ${dateStr}`;
    $('recovery-card').hidden = false;
  } catch (error) {
    console.error(error);
  }
}

async function restoreEditorBackup() {
  try {
    const response = await fetch('/api/editor-backup/restore', { method: 'POST' });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    appState.taskId = data.task_id;
    appState.hasVideo = false;
    appState.file = null;
    appState.localSelection = null;
    appState.editorName = data.input_name || 'Recovered subtitle';
    if (data.subtitle_style) {
      appState.preferences.subtitle_style = data.subtitle_style;
      appState.fonts = [];
    }
    await openEditor({ mediaAvailable: false });
    setDirty(Boolean(data.dirty));
    $('recovery-card').hidden = true;
    toast(getLang() === 'en' ? 'Restored subtitles from backup' : 'กู้คืนคำบรรยายจากข้อมูลสำรองแล้ว');
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function discardEditorBackup() {
  const isEn = getLang() === 'en';
  const choice = await confirmModal({
    title: isEn ? 'Discard backup?' : 'ลบข้อมูลสำรอง?',
    body: isEn
      ? 'Remove this auto-saved subtitle backup permanently?'
      : 'ลบข้อมูลสำรองคำบรรยายนี้ถาวรหรือไม่?',
    confirmText: isEn ? 'Discard' : 'ลบข้อมูลสำรอง',
    cancelText: isEn ? 'Cancel' : 'ยกเลิก',
    danger: true,
  });
  if (choice !== 'confirm') return;
  await fetch('/api/editor-backup', { method: 'DELETE' });
  $('recovery-card').hidden = true;
  toast(isEn ? 'Backup discarded' : 'ลบข้อมูลสำรองแล้ว');
}

/* ============================================================================
   VIEW SWITCHING & ADVANCED DRAWER
   ============================================================================ */
function showSetup() {
  document.body.dataset.view = 'setup';
  $('editor-section').hidden = true;
  $('srt-setup-view').hidden = false;
  document.querySelectorAll('.editor-only').forEach(el => {
    el.hidden = true;
  });
  updateBackToEditorButton();
}

function bindSetupEvents() {
  // Dropzone & file pickers
  $('choose-local-file')?.addEventListener('click', chooseLocalFile);
  $('browser-upload')?.addEventListener('click', () => {
    if (!appState.busy) $('file-input').click();
  });
  $('file-input')?.addEventListener('change', event => {
    if (event.target.files[0]) selectBrowserFile(event.target.files[0]);
  });
  $('remove-file')?.addEventListener('click', clearSelectedFile);

  // Import existing .SRT
  $('btn-import-srt')?.addEventListener('click', () => {
    if (!appState.busy) $('srt-import-input').click();
  });
  $('srt-import-input')?.addEventListener('change', event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) importSrtFile(file);
  });

  // Drag & drop
  const zone = $('upload-zone');
  zone?.addEventListener('click', event => {
    if (appState.busy || event.target.closest('button, input')) return;
    chooseLocalFile();
  });
  zone?.addEventListener('dragover', event => {
    event.preventDefault();
    zone.classList.add('dragover');
  });
  zone?.addEventListener('dragleave', () => zone.classList.remove('dragover'));
  zone?.addEventListener('drop', event => {
    event.preventDefault();
    zone.classList.remove('dragover');
    const dropped = event.dataTransfer.files[0];
    if (!dropped) return;
    if (dropped.name.toLowerCase().endsWith('.srt')) {
      importSrtFile(dropped);
    } else {
      selectBrowserFile(dropped);
    }
  });

  // Model & language selectors
  $('model-select')?.addEventListener('change', () => {
    setBusy(appState.busy);
    schedulePreferences();
  });
  $('language')?.addEventListener('change', schedulePreferences);

  // Collapsible Advanced Drawer + Tabs
  $('btn-toggle-adv')?.addEventListener('click', () => {
    const drawer = $('adv-drawer');
    const btn = $('btn-toggle-adv');
    const caret = $('adv-caret');
    const open = drawer.hidden;
    drawer.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
    if (caret) caret.textContent = open ? '▴' : '▾';
    if (open) loadStorageSummary();
  });

  document.querySelectorAll('[data-adv-tab]').forEach(tabBtn => {
    tabBtn.addEventListener('click', () => {
      const target = tabBtn.dataset.advTab;
      document.querySelectorAll('[data-adv-tab]').forEach(b => {
        const active = b.dataset.advTab === target;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', String(active));
      });
      ['models', 'glossary', 'compute'].forEach(panel => {
        const el = $(`adv-tab-${panel}`);
        if (el) el.hidden = panel !== target;
      });
    });
  });

  // Start & Cancel job
  $('start-btn')?.addEventListener('click', beginJob);
  $('cancel-job')?.addEventListener('click', cancelActiveJob);

  // Backup recovery
  $('restore-backup')?.addEventListener('click', restoreEditorBackup);
  $('discard-backup')?.addEventListener('click', discardEditorBackup);
}

/* ============================================================================
   KEYBOARD SHORTCUTS (NEVER HIJACK CTRL+Z / CTRL+Y INSIDE TEXT INPUTS!)
   ============================================================================ */
document.addEventListener('keydown', event => {
  const activeTag = document.activeElement?.tagName;
  const typing = activeTag === 'INPUT' || activeTag === 'TEXTAREA' || activeTag === 'SELECT';

  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
    event.preventDefault();
    if (appState.taskId) saveSrt();
    return;
  }

  // Only handle cue-level Undo/Redo when focus is OUTSIDE text inputs so native text undo works!
  if (!typing && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
    event.preventDefault();
    if (event.shiftKey) redo();
    else undo();
    return;
  }
  if (!typing && (event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
    event.preventDefault();
    redo();
    return;
  }

  if (event.code === 'Space' && !typing && $('media-player')) {
    event.preventDefault();
    const media = $('media-player');
    if (media.paused) media.play().catch(() => {});
    else media.pause();
  }
});

window.addEventListener('beforeunload', event => {
  if (appState.dirty) {
    event.preventDefault();
    event.returnValue = '';
  }
});

/* ============================================================================
   BOOTSTRAP (NO AUTO-DOWNLOAD OF GPU RUNTIME!)
   ============================================================================ */
configureEngines({
  onEngineChange: ({ persist }) => {
    renderModels();
    updateComputeControls();
    setBusy(appState.busy);
    if (persist) schedulePreferences();
  },
  refreshBusy: () => setBusy(appState.busy),
  refreshStorage: loadStorageSummary,
});
configureCompute({
  schedulePreferences,
  refreshStorage: loadStorageSummary,
});
configureStorage({
  refreshBusy: () => setBusy(appState.busy),
});
configureGlossary({
  onApplyCues: (valid, escapeRegExp, count) => {
    checkpoint();
    valid.forEach(entry => {
      const pattern = new RegExp(escapeRegExp(entry.from), 'gi');
      appState.cues.forEach(cue => {
        cue.text = cue.text.replace(pattern, entry.to);
      });
    });
    setDirty(true);
    renderCues();
    toast(getLang() === 'en' ? `Applied glossary to ${count} places` : `แก้คำจากสมุดแล้ว ${count} จุด`);
  },
});
configureEditor({
  schedulePreferences,
  setBusy,
  showSetup,
});

initBridgeSync({
  onThemePersist: () => schedulePreferences(),
});

onLangChange(() => {
  renderEngineToggle();
  renderPaxaRuntimeBanner();
  updateComputeControls();
  updateBackToEditorButton();
  updateExportLabels();
  if (appState.cues.length) renderCues();
  if (appState.models.length) renderModels();
  else if (appState.storageSummary) loadModelsAndStorage();
});

bindSetupEvents();
bindEngineEvents();
bindComputeEvents();
bindStorageEvents();
bindGlossaryEvents();
bindEditorEvents();

async function initialize() {
  await loadPreferences();
  await Promise.all([
    loadEngines(),
    loadModelsAndStorage(),
    loadComputeBackends(),
    loadGlossary(),
    checkEditorBackup(),
  ]);
}

initialize();
