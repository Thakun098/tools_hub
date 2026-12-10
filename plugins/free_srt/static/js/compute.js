import { $, escapeHtml } from './dom.js';
import { appState } from './state.js';
import { getLang } from './i18n.js';
import { toast } from './modal.js';
import { computePillState, gpuAutoDownloadTarget, normalizeEngine } from './engine_logic.js';

let gpuPollTimer = null;
let gpuPollActiveBackend = null;
let schedulePrefsCb = () => {};
let refreshStorageCb = () => {};

export function configureCompute({ schedulePreferences, refreshStorage } = {}) {
  if (schedulePreferences) schedulePrefsCb = schedulePreferences;
  if (refreshStorage) refreshStorageCb = refreshStorage;
}

export function stopGpuPolling() {
  if (gpuPollTimer !== null) {
    clearInterval(gpuPollTimer);
    gpuPollTimer = null;
  }
  gpuPollActiveBackend = null;
}

function getBackendInfo(data, id) {
  return (data?.backends || []).find(item => item.id === id) || null;
}

function anyGpuAvailable(data) {
  return (data?.backends || []).some(item => item.available);
}

function activeDownloadingBackend(data) {
  return (data?.backends || []).find(item => ['downloading', 'cancelling'].includes(item.download_status)) || null;
}

export function updateComputeControls() {
  const modeEl = $('compute-mode');
  const backendEl = $('gpu-backend');
  const wrapEl = $('gpu-backend-wrap');
  const modeField = $('compute-mode-field');
  const advCards = $('adv-compute-cards');
  const paxaNote = $('paxa-compute-note');
  const pillEl = $('srt-compute-pill');
  if (!modeEl || !backendEl) return;

  const isPaxa = normalizeEngine(appState.engine) === 'paxa';
  const isGpu = modeEl.value === 'gpu';
  if (modeField) modeField.hidden = isPaxa;
  if (wrapEl) wrapEl.hidden = isPaxa || !isGpu;
  if (advCards) advCards.hidden = isPaxa;
  if (paxaNote) paxaNote.hidden = !isPaxa;

  if (pillEl) {
    const pill = computePillState({
      engine: appState.engine,
      computeMode: modeEl.value,
      gpuBackend: backendEl.value,
      computeBackends: appState.computeBackends,
      threads: $('threads')?.value,
    });
    pillEl.textContent = pill.text;
    pillEl.className = pill.className;
  }

  renderGpuBanner();
  renderAdvancedComputeCards();
}

export function renderGpuBanner() {
  const banner = $('gpu-banner');
  if (!banner) return;
  if (normalizeEngine(appState.engine) === 'paxa') {
    banner.hidden = true;
    return;
  }
  const data = appState.computeBackends;
  if (!data) return;

  const isEn = getLang() === 'en';
  const vendors = new Set((data.hardware && data.hardware.vendors) || []);
  const vulkan = getBackendInfo(data, 'vulkan');
  const cuda = getBackendInfo(data, 'cuda');
  const downloading = activeDownloadingBackend(data);

  const hasHardware = vendors.size > 0;
  const hasReadyGpu = anyGpuAvailable(data);

  // Show banner only if a download is in progress, OR compatible hardware is detected without any ready GPU and user hasn't dismissed it.
  if (!downloading && (!hasHardware || hasReadyGpu || appState.gpuDismissed)) {
    banner.hidden = true;
    return;
  }

  banner.hidden = false;

  const titleEl = $('gpu-banner-title');
  const subEl = $('gpu-banner-sub');
  const progWrap = $('gpu-banner-progress-wrap');
  const progFill = $('gpu-banner-progress-fill');
  const progPct = $('gpu-banner-pct');
  const btnVulkan = $('btn-download-vulkan');
  const btnCuda = $('btn-download-cuda');
  const btnCancel = $('btn-cancel-gpu');
  const btnKeepCpu = $('btn-keep-cpu');

  if (downloading) {
    const pct = Math.max(0, Math.min(100, Number(downloading.download_progress) || 0));
    const isCancelling = downloading.download_status === 'cancelling';
    titleEl.textContent = isCancelling
      ? (isEn ? `Cancelling ${downloading.name} download...` : `กำลังยกเลิกการดาวน์โหลด ${downloading.name}...`)
      : (isEn ? `Downloading ${downloading.name} runtime...` : `กำลังดาวน์โหลดส่วนเสริม ${downloading.name}...`);
    subEl.textContent = isEn
      ? 'You can keep using CPU while this finishes in the background.'
      : 'คุณสามารถใช้งาน CPU ไปก่อนได้ระหว่างดาวน์โหลดในพื้นหลัง';
    progWrap.hidden = false;
    progFill.style.width = `${pct}%`;
    progPct.textContent = `${pct}%`;

    btnVulkan.hidden = true;
    btnCuda.hidden = true;
    btnKeepCpu.hidden = true;
    btnCancel.hidden = false;
    btnCancel.disabled = isCancelling;
    btnCancel.dataset.backend = downloading.id;
    return;
  }

  progWrap.hidden = true;
  btnCancel.hidden = true;
  btnKeepCpu.hidden = false;

  const recId = data.recommended_backend;
  const recLabel = recId === 'cuda' ? 'CUDA' : recId === 'vulkan' ? 'Vulkan' : 'GPU';
  titleEl.textContent = isEn
    ? `Compatible GPU detected (${recLabel} recommended) — transcribe 5–10× faster`
    : `ตรวจพบการ์ดจอที่รองรับ (${recLabel} แนะนำ) — เร่งความเร็วถอดเสียงได้ 5–10 เท่า`;
  subEl.textContent = isEn
    ? 'Supports both Vulkan (~24 MB • AMD / Intel / NVIDIA) and CUDA (~266 MB • NVIDIA) — opt-in when ready.'
    : 'รองรับทั้ง Vulkan (~24 MB • AMD / Intel / NVIDIA) และ CUDA (~266 MB • NVIDIA) — กดเลือกเมื่อคุณพร้อม';

  btnVulkan.hidden = !vulkan?.download_available;
  btnVulkan.disabled = false;
  btnVulkan.className = recId === 'vulkan' ? 'btn btn-primary btn-sm' : 'btn btn-ghost btn-sm';
  btnVulkan.textContent = isEn
    ? `Download Vulkan (${vulkan?.download_size || '~24 MB'})`
    : `ดาวน์โหลด Vulkan (${vulkan?.download_size || '~24 MB'})`;

  btnCuda.hidden = !cuda?.download_available;
  btnCuda.disabled = false;
  btnCuda.className = recId === 'cuda' ? 'btn btn-primary btn-sm' : 'btn btn-ghost btn-sm';
  btnCuda.textContent = isEn
    ? `Download CUDA (${cuda?.download_size || '~266 MB'})`
    : `ดาวน์โหลด CUDA (${cuda?.download_size || '~266 MB'})`;
}

export function renderAdvancedComputeCards() {
  const container = $('adv-compute-cards');
  const data = appState.computeBackends;
  if (!container || !data) return;

  const isEn = getLang() === 'en';
  const backends = data.backends || [];
  container.innerHTML = backends.map(info => {
    const status = info.download_status || 'not_downloaded';
    const isDownloading = ['downloading', 'cancelling'].includes(status);
    const pct = Math.max(0, Math.min(100, Number(info.download_progress) || 0));

    let badgeHtml = `<span class="tag">${isEn ? 'Not installed' : 'ยังไม่ติดตั้ง'}</span>`;
    let actionHtml = '';

    if (info.available) {
      badgeHtml = `<span class="tag ok">${isEn ? 'Ready' : 'พร้อมใช้งาน'}</span>`;
      actionHtml = `<button class="btn btn-ghost btn-sm" type="button" data-gpu-action="use" data-backend="${escapeHtml(info.id)}">${isEn ? 'Use' : 'เลือกใช้'}</button>`;
    } else if (info.installed) {
      badgeHtml = `<span class="tag warn">${isEn ? 'Needs probe' : 'ติดตั้งแล้ว (ยังไม่พร้อม)'}</span>`;
      actionHtml = `<button class="btn btn-ghost btn-sm" type="button" data-gpu-action="probe" data-backend="${escapeHtml(info.id)}">${isEn ? 'Retry probe' : 'ตรวจสอบใหม่'}</button>`;
    } else if (isDownloading) {
      badgeHtml = `<span class="tag warn">${status === 'cancelling' ? (isEn ? 'Cancelling...' : 'กำลังยกเลิก...') : `${pct}%`}</span>`;
      actionHtml = `<button class="btn btn-danger-soft btn-sm" type="button" data-gpu-action="cancel" data-backend="${escapeHtml(info.id)}" ${status === 'cancelling' ? 'disabled' : ''}>${isEn ? 'Cancel' : 'ยกเลิก'}</button>`;
    } else if (info.download_available) {
      actionHtml = `<button class="btn btn-primary btn-sm" type="button" data-gpu-action="download" data-backend="${escapeHtml(info.id)}">${isEn ? 'Download' : 'ดาวน์โหลด'} (${escapeHtml(info.download_size || '')})</button>`;
    } else {
      badgeHtml = `<span class="tag error">${isEn ? 'Unavailable' : 'ไม่มีให้ดาวน์โหลด'}</span>`;
    }

    const subtitle = info.id === 'vulkan'
      ? (isEn ? `~24 MB • Cross-vendor GPU (AMD / Intel / NVIDIA)` : `ประมาณ 24 MB • รองรับการ์ดจอ AMD / Intel / NVIDIA`)
      : (isEn ? `~266 MB • Peak acceleration for NVIDIA GPUs` : `ประมาณ 266 MB • เร่งความเร็วสูงสุดสำหรับการ์ดจอ NVIDIA`);

    const errorLine = status === 'failed' && info.download_error
      ? `<small style="color:var(--danger)">${escapeHtml(info.download_error)}</small>`
      : '';

    const progressBar = isDownloading
      ? `<div class="model-progress-wrap"><div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div></div>`
      : '';

    return `
      <div class="storage-row">
        <div class="storage-row-info">
          <strong>${escapeHtml(info.name)} ${badgeHtml}</strong>
          <small>${escapeHtml(subtitle)}</small>
          ${errorLine}
        </div>
        <div class="storage-row-actions">${actionHtml}</div>
        ${progressBar}
      </div>
    `;
  }).join('');
}

export async function loadComputeBackends() {
  try {
    const response = await fetch('/api/compute/backends');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Failed to read GPU backends');
    appState.computeBackends = data;

    // If user hasn't chosen a mode yet and an installed GPU backend is already ready, default to GPU
    if (!appState.preferences.compute_mode && data.recommended_backend) {
      const rec = getBackendInfo(data, data.recommended_backend);
      if (rec?.available) {
        $('compute-mode').value = 'gpu';
        $('gpu-backend').value = 'auto';
      }
    }

    // Resume polling download-status if a download was already active; otherwise auto-install
    // the recommended Whisper GPU runtime when enabled in preferences and Whisper is active.
    const active = activeDownloadingBackend(data);
    if (active) {
      startGpuDownloadPolling(active.id);
    } else if (normalizeEngine(appState.engine) !== 'paxa') {
      const autoBackend = gpuAutoDownloadTarget(data, appState.preferences);
      if (autoBackend) {
        downloadGpuRuntime(autoBackend);
      }
    }

    updateComputeControls();
  } catch (error) {
    console.error('loadComputeBackends failed:', error);
  }
}

/**
 * Poll lightweight /api/compute/backends/download-status (NOT /api/compute/backends)
 * with strict timer deduplication and cleanup on completion/error.
 */
function startGpuDownloadPolling(backend) {
  stopGpuPolling();
  gpuPollActiveBackend = backend;

  const pollOnce = async () => {
    try {
      const response = await fetch('/api/compute/backends/download-status');
      if (!response.ok) {
        stopGpuPolling();
        return;
      }
      const snapshots = await response.json();
      const snap = snapshots?.[backend];
      const info = getBackendInfo(appState.computeBackends, backend);
      if (info && snap) {
        info.download_status = snap.status;
        info.download_progress = snap.progress ?? 0;
        info.download_error = snap.error || null;
        renderGpuBanner();
        renderAdvancedComputeCards();
      }

      const terminal = !snap || ['completed', 'failed', 'cancelled'].includes(snap.status);
      if (terminal) {
        stopGpuPolling();
        await loadComputeBackends();
        refreshStorageCb();
        if (snap?.status === 'completed') {
          $('compute-mode').value = 'gpu';
          $('gpu-backend').value = backend;
          updateComputeControls();
          schedulePrefsCb();
          const isEn = getLang() === 'en';
          toast(isEn ? `${backend.toUpperCase()} GPU runtime installed & enabled` : `ติดตั้งและเปิดใช้งาน ${backend.toUpperCase()} เรียบร้อยแล้ว`);
        } else if (snap?.status === 'failed' && snap.error) {
          toast(snap.error, 'error');
        }
      }
    } catch (err) {
      console.error('GPU download status poll error:', err);
      stopGpuPolling();
    }
  };

  gpuPollTimer = setInterval(pollOnce, 1000);
}

export async function downloadGpuRuntime(backend) {
  if (!backend) return;
  try {
    const response = await fetch(`/api/compute/backends/${encodeURIComponent(backend)}/download`, {
      method: 'POST',
    });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error || 'GPU download failed', 'error');
      return;
    }
    const info = getBackendInfo(appState.computeBackends, backend);
    if (info) {
      info.download_status = data.status || 'downloading';
      info.download_progress = 0;
      info.download_error = null;
    }
    renderGpuBanner();
    renderAdvancedComputeCards();
    startGpuDownloadPolling(backend);
  } catch (error) {
    toast(error.message || 'GPU download failed', 'error');
  }
}

export async function cancelGpuRuntime(backend) {
  if (!backend) return;
  try {
    await fetch(`/api/compute/backends/${encodeURIComponent(backend)}/cancel`, { method: 'POST' });
    appState.preferences.gpu_auto_download = false;
    schedulePrefsCb();
    const info = getBackendInfo(appState.computeBackends, backend);
    if (info) info.download_status = 'cancelling';
    renderGpuBanner();
    renderAdvancedComputeCards();
    if (!gpuPollTimer || gpuPollActiveBackend !== backend) {
      startGpuDownloadPolling(backend);
    }
  } catch (error) {
    toast(error.message || 'Cancel failed', 'error');
  }
}

export async function probeGpuRuntime(backend) {
  if (!backend) return;
  try {
    const response = await fetch(`/api/compute/backends/${encodeURIComponent(backend)}/probe`, {
      method: 'POST',
    });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error || 'GPU probe failed', 'error');
      return;
    }
    await loadComputeBackends();
    if (!data.available) {
      toast(data.error || 'GPU runtime is not ready yet', 'error');
    } else {
      toast(getLang() === 'en' ? 'GPU runtime verified' : 'ตรวจสอบ GPU runtime พร้อมใช้งานแล้ว');
    }
  } catch (error) {
    toast(error.message || 'GPU probe failed', 'error');
  }
}

export function bindComputeEvents() {
  $('compute-mode')?.addEventListener('change', () => {
    updateComputeControls();
    schedulePrefsCb();
  });
  $('gpu-backend')?.addEventListener('change', () => {
    updateComputeControls();
    schedulePrefsCb();
  });
  $('threads')?.addEventListener('change', () => {
    updateComputeControls();
    schedulePrefsCb();
  });

  $('btn-download-vulkan')?.addEventListener('click', () => downloadGpuRuntime('vulkan'));
  $('btn-download-cuda')?.addEventListener('click', () => downloadGpuRuntime('cuda'));
  $('btn-cancel-gpu')?.addEventListener('click', event => {
    const backend = event.currentTarget.dataset.backend;
    if (backend) cancelGpuRuntime(backend);
  });
  $('btn-keep-cpu')?.addEventListener('click', () => {
    appState.gpuDismissed = true;
    appState.preferences.gpu_auto_download = false;
    $('compute-mode').value = 'cpu';
    updateComputeControls();
    schedulePrefsCb();
  });

  $('adv-compute-cards')?.addEventListener('click', event => {
    const btn = event.target.closest('[data-gpu-action]');
    if (!btn) return;
    const action = btn.dataset.gpuAction;
    const backend = btn.dataset.backend;
    if (action === 'download') downloadGpuRuntime(backend);
    else if (action === 'cancel') cancelGpuRuntime(backend);
    else if (action === 'probe') probeGpuRuntime(backend);
    else if (action === 'use') {
      $('compute-mode').value = 'gpu';
      $('gpu-backend').value = backend;
      updateComputeControls();
      schedulePrefsCb();
      toast(getLang() === 'en' ? `Switched to ${backend.toUpperCase()}` : `เลือกใช้ ${backend.toUpperCase()} แล้ว`);
    }
  });
}
