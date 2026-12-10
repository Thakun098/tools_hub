import { $, escapeHtml } from './dom.js';
import { appState } from './state.js';
import { formatBytes } from './api.js';
import { getLang } from './i18n.js';
import { confirmModal, toast } from './modal.js';
import { shouldPollModels } from './model_polling.js';
import {
  filterModelsByEngine,
  modelAttribution,
  selectModelForEngine,
} from './engine_logic.js';

let modelPollingTimer = null;
let modelLoadSequence = 0;
let onBusyRefresh = () => {};

export function configureStorage({ refreshBusy } = {}) {
  if (refreshBusy) onBusyRefresh = refreshBusy;
}

export function stopModelPolling() {
  if (modelPollingTimer !== null) {
    clearInterval(modelPollingTimer);
    modelPollingTimer = null;
  }
}

function startModelPolling() {
  stopModelPolling();
  modelPollingTimer = setInterval(() => loadModelsAndStorage(), 2000);
}

export async function loadStorageSummary() {
  try {
    const response = await fetch('/api/storage/summary');
    if (!response.ok) return null;
    const summary = await response.json();
    appState.storageSummary = summary;
    renderStorageSummary(summary);
    return summary;
  } catch (error) {
    console.error('loadStorageSummary failed:', error);
    return null;
  }
}

export function renderStorageSummary(summary) {
  if (!summary) return;
  const isEn = getLang() === 'en';
  const totalBadge = $('storage-total-badge');
  if (totalBadge) {
    totalBadge.textContent = `(${formatBytes(summary.total_bytes || 0)})`;
  }

  const outputsMeta = $('storage-outputs-meta');
  const pruneBtn = $('btn-prune-outputs');
  const prunableCount = summary.outputs?.prunable_count || 0;
  const prunableBytes = summary.outputs?.prunable_bytes || 0;
  const totalCount = summary.outputs?.file_count || 0;
  const totalBytes = summary.outputs?.total_bytes || 0;

  if (outputsMeta) {
    if (prunableCount > 0) {
      outputsMeta.textContent = isEn
        ? `${formatBytes(prunableBytes)} reclaimable (${prunableCount} old files of ${totalCount} total)`
        : `ล้างได้ ${formatBytes(prunableBytes)} (${prunableCount} ไฟล์เก่า จากทั้งหมด ${totalCount} ไฟล์)`;
    } else {
      outputsMeta.textContent = isEn
        ? `${formatBytes(totalBytes)} total • No old unreferenced files to prune`
        : `ใช้พื้นที่ ${formatBytes(totalBytes)} • ไม่มีไฟล์เก่าที่ต้องล้าง`;
    }
  }
  if (pruneBtn) {
    pruneBtn.disabled = prunableCount === 0;
  }
}

export function renderModels() {
  const selectEl = $('model-select');
  const listEl = $('model-list');
  const models = appState.models || [];
  const summary = appState.storageSummary;
  const preferred = selectEl?.value || appState.preferences.model;
  const isEn = getLang() === 'en';

  const inUseMap = new Map();
  const sizeBytesMap = new Map();
  (summary?.models || []).forEach(entry => {
    inUseMap.set(entry.filename, Boolean(entry.in_use));
    sizeBytesMap.set(entry.filename, entry.size_bytes);
  });

  appState.ready.clear();
  models.forEach(model => {
    if (model.status === 'downloaded') appState.ready.add(model.filename);
  });

  const filteredModels = filterModelsByEngine(models, appState.engine);

  if (listEl) listEl.innerHTML = '';
  if (selectEl) selectEl.innerHTML = '';

  filteredModels.forEach(model => {
    const isDownloaded = model.status === 'downloaded';
    const isActive = ['downloading', 'cancelling'].includes(model.status);
    const isInUse = inUseMap.get(model.filename) || false;
    const diskSize = sizeBytesMap.has(model.filename)
      ? formatBytes(sizeBytesMap.get(model.filename))
      : model.size;

    if (selectEl) {
      const opt = document.createElement('option');
      opt.value = model.filename;
      const statusLabel = isDownloaded
        ? (isEn ? 'Ready' : 'พร้อมใช้')
        : isActive
          ? `${model.progress}%`
          : (isEn ? `Not downloaded • ${model.size}` : `ยังไม่โหลด • ${model.size}`);
      opt.textContent = `${model.name} (${statusLabel})`;
      selectEl.appendChild(opt);
    }

    if (listEl) {
      let actionHtml = '';
      let badgeHtml = '';

      if (isDownloaded) {
        badgeHtml = `<span class="tag ok">${isEn ? 'Ready' : 'พร้อมใช้'}</span>`;
        actionHtml = `<button class="btn btn-danger-soft btn-sm" type="button" data-model-action="delete" data-file="${escapeHtml(model.filename)}" data-name="${escapeHtml(model.name)}" ${isInUse ? 'disabled title="In use"' : ''}>${isEn ? 'Delete' : 'ลบไฟล์'}</button>`;
      } else if (isActive) {
        badgeHtml = `<span class="tag warn">${model.status === 'cancelling' ? (isEn ? 'Cancelling...' : 'กำลังยกเลิก...') : `${model.progress}%`}</span>`;
        actionHtml = `<button class="btn btn-danger-soft btn-sm" type="button" data-model-action="cancel" data-file="${escapeHtml(model.filename)}" ${model.status === 'cancelling' ? 'disabled' : ''}>${isEn ? 'Cancel' : 'ยกเลิก'}</button>`;
      } else {
        actionHtml = `<button class="btn btn-primary btn-sm" type="button" data-model-action="download" data-file="${escapeHtml(model.filename)}">${model.status === 'failed' ? (isEn ? 'Retry' : 'ลองใหม่') : (isEn ? 'Download' : 'ดาวน์โหลด')} (${escapeHtml(model.size)})</button>`;
      }

      const attr = modelAttribution(model);
      const attributionHtml = attr
        ? (attr.url
          ? `<small class="model-attribution"><a href="${escapeHtml(attr.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(attr.text)}</a></small>`
          : `<small class="model-attribution">${escapeHtml(attr.text)}</small>`)
        : '';

      const progressHtml = isActive
        ? `<div class="model-progress-wrap"><div class="progress-track"><div class="progress-fill" style="width:${model.progress}%"></div></div></div>`
        : '';

      const row = document.createElement('div');
      row.className = 'storage-row';
      row.innerHTML = `
        <div class="storage-row-info">
          <strong>${escapeHtml(model.name)} <span class="tag">${escapeHtml(model.badge)}</span> ${badgeHtml}</strong>
          <small>${escapeHtml(diskSize)} • ${escapeHtml(model.filename)} • ${escapeHtml(model.description)}</small>
          ${attributionHtml}
        </div>
        <div class="storage-row-actions">${actionHtml}</div>
        ${progressHtml}
      `;
      listEl.appendChild(row);
    }
  });

  if (selectEl) {
    const chosen = selectModelForEngine(filteredModels, preferred);
    if (chosen) selectEl.value = chosen;
  }

  onBusyRefresh();
}

export async function loadModelsAndStorage() {
  const sequence = ++modelLoadSequence;
  const listEl = $('model-list');

  try {
    const [modelsRes] = await Promise.all([
      fetch('/api/models'),
      loadStorageSummary(),
    ]);
    const models = await modelsRes.json();
    if (sequence !== modelLoadSequence) return;

    if (shouldPollModels(models)) {
      if (modelPollingTimer === null) startModelPolling();
    } else {
      stopModelPolling();
    }

    appState.models = models;
    renderModels();

    // If no model is downloaded yet, open the Advanced Drawer automatically so the user can download one
    if (!appState.ready.size && !appState._autoOpenedModels) {
      appState._autoOpenedModels = true;
      const drawer = $('adv-drawer');
      const toggle = $('btn-toggle-adv');
      if (drawer && drawer.hidden) {
        drawer.hidden = false;
        if (toggle) toggle.setAttribute('aria-expanded', 'true');
        const caret = $('adv-caret');
        if (caret) caret.textContent = '▴';
      }
    }
  } catch (error) {
    if (sequence !== modelLoadSequence) return;
    if (listEl) {
      listEl.innerHTML = `<div class="hint">${escapeHtml(error.message)}</div>`;
    }
  }
}

async function downloadModel(filename) {
  try {
    const res = await fetch('/api/models/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ filename }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Download failed');
    startModelPolling();
    await loadModelsAndStorage();
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function cancelModel(filename) {
  const isEn = getLang() === 'en';
  const choice = await confirmModal({
    title: isEn ? 'Cancel model download?' : 'ยกเลิกการดาวน์โหลดโมเดล?',
    body: isEn
      ? 'The incomplete download file will be removed.'
      : 'ไฟล์โมเดลที่ยังดาวน์โหลดไม่ครบจะถูกลบออก',
    confirmText: isEn ? 'Cancel download' : 'ยกเลิกดาวน์โหลด',
    cancelText: isEn ? 'Keep downloading' : 'ดาวน์โหลดต่อ',
    danger: true,
  });
  if (choice !== 'confirm') return;

  try {
    await fetch(`/api/models/${encodeURIComponent(filename)}/cancel`, { method: 'POST' });
    startModelPolling();
    await loadModelsAndStorage();
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function deleteModel(filename, name) {
  const isEn = getLang() === 'en';
  const choice = await confirmModal({
    title: isEn ? `Delete ${name || filename}?` : `ลบโมเดล ${name || filename}?`,
    body: isEn
      ? 'This removes the model file from disk to free up space. You can re-download it anytime.'
      : 'ไฟล์โมเดลนี้จะถูกลบออกจากดิสก์เพื่อคืนพื้นที่เก็บ คุณสามารถดาวน์โหลดใหม่ได้ทุกเมื่อ',
    confirmText: isEn ? 'Delete model' : 'ลบไฟล์',
    cancelText: isEn ? 'Cancel' : 'ยกเลิก',
    danger: true,
  });
  if (choice !== 'confirm') return;

  try {
    const res = await fetch(`/api/models/${encodeURIComponent(filename)}`, { method: 'DELETE' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Delete failed');
    toast(isEn
      ? `Deleted ${name || filename} (${formatBytes(data.freed_bytes)} freed)`
      : `ลบ ${name || filename} แล้ว (คืนพื้นที่ ${formatBytes(data.freed_bytes)})`);
    await loadModelsAndStorage();
  } catch (error) {
    toast(error.message, 'error');
  }
}

async function pruneOutputs() {
  const isEn = getLang() === 'en';
  const prunable = appState.storageSummary?.outputs?.prunable_bytes || 0;
  const choice = await confirmModal({
    title: isEn ? 'Prune old output files?' : 'ล้างไฟล์ผลลัพธ์เก่า?',
    body: isEn
      ? `Remove old unreferenced rendered videos and subtitles (~${formatBytes(prunable)})? Active sessions will not be affected.`
      : `ลบไฟล์วิดีโอและซับไตเติลเก่าที่ไม่ได้ใช้งานแล้ว (~${formatBytes(prunable)})? งานที่กำลังเปิดอยู่จะไม่ได้รับผลกระทบ`,
    confirmText: isEn ? 'Prune cache' : 'ล้างแคชเก่า',
    cancelText: isEn ? 'Cancel' : 'ยกเลิก',
    danger: true,
  });
  if (choice !== 'confirm') return;

  try {
    const res = await fetch('/api/storage/prune-outputs', { method: 'POST' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Prune failed');
    toast(isEn
      ? `Pruned ${data.deleted_count} files (${formatBytes(data.freed_bytes)} freed)`
      : `ล้างไฟล์เก่า ${data.deleted_count} ไฟล์แล้ว (คืนพื้นที่ ${formatBytes(data.freed_bytes)})`);
    await loadStorageSummary();
  } catch (error) {
    toast(error.message, 'error');
  }
}

export function bindStorageEvents() {
  $('model-list')?.addEventListener('click', event => {
    const btn = event.target.closest('[data-model-action]');
    if (!btn) return;
    const action = btn.dataset.modelAction;
    const file = btn.dataset.file;
    if (action === 'download') downloadModel(file);
    else if (action === 'cancel') cancelModel(file);
    else if (action === 'delete') deleteModel(file, btn.dataset.name);
  });

  $('btn-prune-outputs')?.addEventListener('click', pruneOutputs);
}
