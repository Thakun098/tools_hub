import { $, escapeHtml, formatEta } from './dom.js';
import { appState } from './state.js';
import { deriveStem, pluginUrl } from './api.js';
import { getLang, t } from './i18n.js';
import { confirmModal, toast } from './modal.js';
import { mergeLogs } from './log_merge.js';
import {
  applyEdit,
  checkpoint as checkpointEdit,
  cloneCues as cloneEditorCues,
  deleteCue,
  mergeCue,
  recordEdit,
  redo as redoEdit,
  splitCue,
  undo as undoEdit,
} from './cue_editor.js';
import { CUE_LIMITS, displayLength, displayUnits, formatTime, parseSrt, parseTime } from './srt.js';

let lastTextSelection = null;
let schedulePrefsCb = () => {};
let setBusyCb = () => {};
let showSetupCb = () => {};

export function configureEditor({ schedulePreferences, setBusy, showSetup } = {}) {
  if (schedulePreferences) schedulePrefsCb = schedulePreferences;
  if (setBusy) setBusyCb = setBusy;
  if (showSetup) showSetupCb = showSetup;
}

export function serializeSrt() {
  return (
    appState.cues
      .map((cue, index) => `${index + 1}\n${formatTime(cue.start_ms)} --> ${formatTime(cue.end_ms)}\n${cue.text.trim()}`)
      .join('\n\n') + '\n'
  );
}

export function setDirty(value) {
  appState.dirty = value;
  if (appState.taskId && appState.cues.length) scheduleEditorBackup();
  const ind = $('save-indicator');
  const lbl = $('save-label');
  const saveBtn = $('header-save');
  if (ind) ind.classList.toggle('saved', !value);
  if (lbl) lbl.textContent = value ? t('save_dirty') : t('save_saved');
  if (saveBtn) saveBtn.disabled = !appState.taskId || !value;
}

export function updateHistoryButtons() {
  const undoBtn = $('undo');
  const redoBtn = $('redo');
  if (undoBtn) undoBtn.disabled = !appState.undo.length;
  if (redoBtn) redoBtn.disabled = !appState.redo.length;
}

export function checkpoint() {
  checkpointEdit(appState);
  updateHistoryButtons();
}

export function commitPendingEdit() {
  if (appState.editStart && recordEdit(appState, appState.editStart)) {
    updateHistoryButtons();
  }
  appState.editStart = null;
}

function restoreSnapshot(snapshot) {
  appState.cues = cloneEditorCues(snapshot);
  setDirty(true);
  renderCues();
}

export function undo() {
  if (undoEdit(appState)) restoreSnapshot(appState.cues);
  updateHistoryButtons();
}

export function redo() {
  if (redoEdit(appState)) restoreSnapshot(appState.cues);
  updateHistoryButtons();
}

export function updateExportLabels() {
  const stem = deriveStem(appState.editorName || appState.file?.name || 'transcription');
  const shortStem = stem.length > 22 ? `${stem.slice(0, 19)}…` : stem;
  const srtBtn = $('header-download-srt');
  const txtBtn = $('header-download-txt');
  if (srtBtn) {
    srtBtn.textContent = `↓ ${shortStem}.srt`;
    srtBtn.title = `${stem}.srt`;
  }
  if (txtBtn) {
    txtBtn.textContent = `↓ ${shortStem}.txt`;
    txtBtn.title = `${stem}.txt`;
  }
}

export function updateBackToEditorButton() {
  const btn = $('btn-back-to-editor');
  if (!btn) return;
  const hasSession = Boolean(appState.taskId && appState.cues.length > 0);
  const onSetup = document.body.dataset.view === 'setup';
  btn.hidden = !(hasSession && onSetup);
  if (hasSession && onSetup) {
    const name = appState.editorName || 'Subtitle Editor';
    const shortName = name.length > 26 ? `${name.slice(0, 23)}…` : name;
    btn.textContent = `← ${t('btn_back_editor')} (${shortName})`;
    btn.title = name;
  }
}

/* ============================================================================
   AUTO-BACKUP
   ============================================================================ */
export function scheduleEditorBackup() {
  clearTimeout(appState.backupTimer);
  const state = $('editor-backup-state');
  if (state) {
    state.textContent = getLang() === 'en' ? 'Backing up...' : 'กำลังสำรอง...';
    state.className = 'backup-state saving';
  }
  appState.backupTimer = setTimeout(saveEditorBackup, 750);
}

async function saveEditorBackup() {
  if (!appState.taskId || !appState.cues.length) return;
  try {
    const response = await fetch('/api/editor-backup', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        content: serializeSrt(),
        input_name: appState.editorName || 'Subtitle Editor',
        dirty: appState.dirty,
        subtitle_style: appState.fonts.length ? currentSubtitleStyle() : undefined,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    const state = $('editor-backup-state');
    if (state) {
      const timeStr = new Date(data.saved_at * 1000).toLocaleTimeString(
        getLang() === 'en' ? 'en-US' : 'th-TH',
        { hour: '2-digit', minute: '2-digit' },
      );
      state.textContent = getLang() === 'en' ? `Backed up ${timeStr}` : `สำรองแล้ว ${timeStr}`;
      state.className = 'backup-state';
    }
  } catch (error) {
    const state = $('editor-backup-state');
    if (state) {
      state.textContent = getLang() === 'en' ? 'Backup failed' : 'สำรองไม่สำเร็จ';
      state.className = 'backup-state error';
    }
    console.error(error);
  }
}

/* ============================================================================
   SUBTITLE STYLE — DECOUPLED LIVE LAYOUT VS PERSISTENCE
   ============================================================================ */
export function currentSubtitleStyle() {
  const fontSizeVal = Number($('subtitle-font-size')?.value);
  return {
    font: $('subtitle-font')?.value || '',
    font_size: Number.isFinite(fontSizeVal) && fontSizeVal > 0 ? fontSizeVal : 36,
    outline_width: Math.min(6, Math.max(0, Number($('subtitle-outline')?.value) || 0)),
    background: Boolean($('subtitle-background')?.checked),
    shadow_depth: Math.min(6, Math.max(0, Number($('subtitle-shadow')?.value) || 0)),
    position: $('subtitle-position')?.value || 'bottom',
    margin_v: Math.min(240, Math.max(0, Number($('subtitle-margin')?.value) || 0)),
  };
}

function subtitleVideoGeometry() {
  const media = $('media-player');
  const stage = $('media-stage');
  if (!media || media.tagName !== 'VIDEO' || !stage) return null;
  const mediaRect = media.getBoundingClientRect();
  const stageRect = stage.getBoundingClientRect();
  if (!mediaRect.width || !mediaRect.height) return null;
  const naturalRatio =
    media.videoWidth && media.videoHeight
      ? media.videoWidth / media.videoHeight
      : mediaRect.width / mediaRect.height;
  const elementRatio = mediaRect.width / mediaRect.height;
  let width = mediaRect.width;
  let height = mediaRect.height;
  let offsetX = 0;
  let offsetY = 0;
  if (elementRatio > naturalRatio) {
    width = height * naturalRatio;
    offsetX = (mediaRect.width - width) / 2;
  } else if (elementRatio < naturalRatio) {
    height = width / naturalRatio;
    offsetY = (mediaRect.height - height) / 2;
  }
  return {
    left: mediaRect.left - stageRect.left + offsetX,
    top: mediaRect.top - stageRect.top + offsetY,
    width,
    height,
    scaleY: height / 288,
  };
}

/**
 * Pure live DOM positioning for the subtitle overlay.
 * NEVER writes to localStorage or calls PUT /api/preferences!
 */
export function layoutSubtitleOverlay() {
  const style = currentSubtitleStyle();
  const selected = appState.fonts.find(font => font.key === style.font);
  const overlay = $('subtitle-overlay');
  const stage = $('media-stage');
  if (!overlay) return;

  const geometry = subtitleVideoGeometry();
  const scale = geometry?.scaleY || 1;
  if (selected) overlay.style.fontFamily = selected.css_stack;
  overlay.style.fontSize = `${style.font_size * scale * 0.8}px`;
  overlay.style.webkitTextStroke = `${style.outline_width * scale}px #000`;
  overlay.style.paintOrder = 'stroke fill';
  overlay.style.background = 'transparent';
  overlay.style.setProperty('--subtitle-bg', style.background ? 'rgba(0,0,0,.72)' : 'transparent');
  overlay.style.boxShadow = 'none';
  const boxPadding = style.background ? style.outline_width * scale : 0;
  overlay.style.padding = '0';
  overlay.style.setProperty('--subtitle-pad', `${boxPadding}px`);
  overlay.style.textShadow = style.shadow_depth
    ? `${style.shadow_depth * scale}px ${style.shadow_depth * scale}px 0 rgba(0,0,0,.92)`
    : 'none';

  const stageW = stage?.clientWidth || 0;
  const stageH = stage?.clientHeight || 0;
  const left = (geometry?.left || 0) + (geometry?.width || stageW) / 2;
  const top = geometry?.top || 0;
  const videoHeight = geometry?.height || stageH;
  const margin = style.margin_v * scale;

  overlay.style.left = `${left}px`;
  overlay.style.right = 'auto';
  overlay.style.bottom = 'auto';
  overlay.style.maxWidth = `${(geometry?.width || stageW) * 0.9}px`;

  if (style.position === 'top') {
    const y = stageH ? Math.max(0, Math.min(stageH, top + margin)) : top + margin;
    overlay.style.top = `${y}px`;
    overlay.style.transform = 'translateX(-50%)';
  } else if (style.position === 'middle') {
    const y = stageH ? Math.max(0, Math.min(stageH, top + videoHeight / 2)) : top + videoHeight / 2;
    overlay.style.top = `${y}px`;
    overlay.style.transform = 'translate(-50%,-50%)';
  } else {
    const y = stageH ? Math.max(0, Math.min(stageH, top + videoHeight - margin)) : top + videoHeight - margin;
    overlay.style.top = `${y}px`;
    overlay.style.transform = 'translate(-50%,-100%)';
  }

  const outOutline = $('subtitle-outline-value');
  const outShadow = $('subtitle-shadow-value');
  const outMargin = $('subtitle-margin-value');
  if (outOutline) outOutline.textContent = style.outline_width.toFixed(2);
  if (outShadow) outShadow.textContent = style.shadow_depth.toFixed(2);
  if (outMargin) outMargin.textContent = style.margin_v.toFixed(1);

  const marginInput = $('subtitle-margin');
  if (marginInput) marginInput.disabled = style.position === 'middle';
  document.querySelector('.margin-control')?.classList.toggle('disabled', style.position === 'middle');
}

/**
 * Persist subtitle style ONLY when user edits a style control.
 */
function persistSubtitleStyle() {
  const style = currentSubtitleStyle();
  try {
    localStorage.setItem('free-srt-subtitle-style', JSON.stringify(style));
  } catch {}
  schedulePrefsCb();
}

export async function loadVideoOptions() {
  if (appState.fonts.length) {
    layoutSubtitleOverlay();
    return;
  }
  const response = await fetch('/api/video-options');
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Failed to read font options');
  appState.fonts = data.fonts || [];
  $('subtitle-font').innerHTML = appState.fonts
    .map(font => `<option value="${escapeHtml(font.key)}">${escapeHtml(font.label)}</option>`)
    .join('');

  let saved = appState.preferences.subtitle_style || {};
  if (!Object.keys(saved).length) {
    try {
      saved = JSON.parse(localStorage.getItem('free-srt-subtitle-style') || '{}');
    } catch {}
  }
  const defaults = data.default_style || {};
  $('subtitle-font').value = appState.fonts.some(font => font.key === saved.font)
    ? saved.font
    : data.default_font;
  $('subtitle-font-size').value = saved.font_size ?? data.default_font_size;
  $('subtitle-outline').value = saved.outline_width ?? defaults.outline_width ?? 2;
  $('subtitle-background').checked = saved.background ?? defaults.background ?? true;
  $('subtitle-shadow').value = saved.shadow_depth ?? defaults.shadow_depth ?? 0;
  $('subtitle-position').value = ['top', 'middle', 'bottom'].includes(saved.position)
    ? saved.position
    : defaults.position || 'bottom';
  $('subtitle-margin').value = saved.margin_v ?? defaults.margin_v ?? 48;
  layoutSubtitleOverlay();
}

/* ============================================================================
   MEDIA PLAYER (VIDEO + AUDIO-ONLY LOCAL PLAYBACK)
   ============================================================================ */
function clearPlayCueListener() {
  const media = $('media-player');
  if (media && appState.activeCueStopListener) {
    media.removeEventListener('timeupdate', appState.activeCueStopListener);
  }
  appState.activeCueStopListener = null;
}

export function setupMedia() {
  clearPlayCueListener();
  if (appState.mediaUrl) {
    URL.revokeObjectURL(appState.mediaUrl);
    appState.mediaUrl = null;
  }
  if (appState.mediaResizeObserver) {
    appState.mediaResizeObserver.disconnect();
    appState.mediaResizeObserver = null;
  }

  const host = $('media-host');
  const stage = $('media-stage');
  const overlay = $('subtitle-overlay');
  overlay.hidden = true;
  appState.activeCueIndex = -1;

  stage?.classList.toggle('has-video', Boolean(appState.hasVideo));

  if (appState.file) {
    appState.mediaUrl = URL.createObjectURL(appState.file);
  }
  const canStreamFromServer = Boolean(appState.taskId && (appState.hasVideo || appState.mediaAvailable));
  const source = appState.mediaUrl || (canStreamFromServer ? pluginUrl(`/api/media/${encodeURIComponent(appState.taskId)}`) : null);

  if (!source) {
    const msg = getLang() === 'en'
      ? 'No media attached to this SRT session — you can edit and export .SRT / .TXT directly.'
      : 'ไม่มีไฟล์สื่อแนบมากับเซสชันนี้ — สามารถแก้ไขและส่งออก .SRT / .TXT ได้ทันที';
    host.innerHTML = `<div class="media-placeholder">${escapeHtml(msg)}</div>`;
    return;
  }

  host.innerHTML = appState.hasVideo
    ? '<video id="media-player" controls preload="metadata"></video>'
    : '<audio id="media-player" controls preload="metadata"></audio>';

  const media = $('media-player');
  media.src = source;
  media.ontimeupdate = () => highlightActiveCue(false);
  media.onseeked = () => highlightActiveCue(true);
  media.onloadedmetadata = () => {
    const first = appState.cues[0];
    if (first && media.currentTime * 1000 < first.start_ms) {
      media.currentTime = (first.start_ms + 20) / 1000;
    }
    highlightActiveCue(true);
    layoutSubtitleOverlay();
  };

  if (appState.hasVideo && window.ResizeObserver) {
    appState.mediaResizeObserver = new ResizeObserver(() => layoutSubtitleOverlay());
    appState.mediaResizeObserver.observe(media);
    if (stage) appState.mediaResizeObserver.observe(stage);
  }

  media.onerror = () => {
    if (appState.hasVideo) {
      toast(
        getLang() === 'en'
          ? 'Browser cannot play this video codec, but MP4 burn-in rendering still works.'
          : 'เบราว์เซอร์ไม่สามารถเล่นวิดีโอรูปแบบนี้ได้ แต่ยังสร้าง MP4 พร้อมซับได้',
        'error',
      );
    } else {
      host.innerHTML = `<div class="media-placeholder">${escapeHtml(
        getLang() === 'en' ? 'Audio preview unavailable in browser.' : 'ไม่สามารถเล่นพรีวิวไฟล์เสียงนี้ในเบราว์เซอร์ได้',
      )}</div>`;
    }
  };
}

export function activeCueIndex() {
  const media = $('media-player');
  if (!media) return -1;
  const now = media.currentTime * 1000;
  return appState.cues.findIndex(cue => now >= cue.start_ms && now < cue.end_ms);
}

/**
 * Cached active cue highlighter: no-op when index is unchanged unless force=true.
 * Calls pure layoutSubtitleOverlay() — NEVER persists preferences on timeupdate.
 */
export function highlightActiveCue(force = false) {
  const index = activeCueIndex();
  if (!force && index === appState.activeCueIndex) return;

  const prevIndex = appState.activeCueIndex;
  appState.activeCueIndex = index;

  if (prevIndex >= 0) {
    const prevRow = document.querySelector(`.cue-card[data-index="${prevIndex}"]`);
    if (prevRow) prevRow.classList.remove('active');
  }
  if (index >= 0) {
    const nextRow = document.querySelector(`.cue-card[data-index="${index}"]`);
    if (nextRow) {
      nextRow.classList.add('active');
      const media = $('media-player');
      if (appState.followPlayback && media && !media.paused && !force) {
        nextRow.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
  }

  const overlay = $('subtitle-overlay');
  if (!overlay) return;
  if (!appState.hasVideo || index < 0 || !appState.cues[index]) {
    overlay.hidden = true;
    overlay.textContent = '';
    return;
  }
  const textSpan = document.createElement('span');
  textSpan.className = 'subtitle-overlay-text';
  textSpan.textContent = appState.cues[index].text;
  overlay.replaceChildren(textSpan);
  overlay.dataset.index = String(index);
  overlay.hidden = false;
  layoutSubtitleOverlay();
}

export function playCue(index) {
  const cue = appState.cues[index];
  const media = $('media-player');
  if (!cue || !media) return;

  // Fix timeupdate listener leak: always remove previous stop listener first
  clearPlayCueListener();

  media.currentTime = cue.start_ms / 1000;
  const endMs = cue.end_ms;
  const stop = () => {
    if (media.currentTime * 1000 >= endMs) {
      media.pause();
      clearPlayCueListener();
    }
  };
  appState.activeCueStopListener = stop;
  media.addEventListener('timeupdate', stop);
  media.play().catch(() => {});
}

/* ============================================================================
   QUALITY CHECKS (DEBOUNCED) & IN-PLACE CUE UPDATES
   ============================================================================ */
export function cueIssues(cue, index) {
  const isEn = getLang() === 'en';
  const issues = [];
  const duration = (cue.end_ms - cue.start_ms) / 1000;
  const chars = displayLength(cue.text);
  const lines = cue.text.split('\n');

  if (cue.end_ms <= cue.start_ms) {
    issues.push({ type: 'error', key: 'time', text: isEn ? 'End must be after start' : 'เวลาสิ้นสุดต้องมากกว่าเวลาเริ่ม' });
  }
  if (index && cue.start_ms < appState.cues[index - 1].end_ms) {
    issues.push({ type: 'error', key: 'overlap', text: isEn ? 'Overlaps previous cue' : 'เวลาซ้อนกับบรรทัดก่อนหน้า' });
  }
  if (!cue.text.trim()) {
    issues.push({ type: 'error', key: 'empty', text: isEn ? 'Empty text' : 'ไม่มีข้อความ' });
  }
  if (lines.length > CUE_LIMITS.max_lines) {
    issues.push({ type: 'warning', key: 'lines', text: isEn ? 'Over 2 lines' : 'เกิน 2 บรรทัด' });
  }
  if (lines.some(line => displayUnits(line).length > CUE_LIMITS.max_line_chars)) {
    issues.push({ type: 'warning', key: 'lineLength', text: isEn ? 'Line > 35 chars' : 'มีบรรทัดยาวเกิน 35 ตัวอักษร' });
  }
  if (chars > CUE_LIMITS.max_cue_chars) {
    issues.push({ type: 'warning', key: 'length', text: isEn ? 'Cue > 70 chars' : 'ข้อความยาวเกิน 70 ตัวอักษร' });
  }
  if (duration > 0 && chars / duration > CUE_LIMITS.max_chars_per_second) {
    issues.push({
      type: 'warning',
      key: 'speed',
      text: isEn ? `Fast (${Math.round(chars / duration)} CPS)` : `อ่านเร็ว ${Math.round(chars / duration)} ตัว/วิ`,
    });
  }
  if (duration * 1000 > CUE_LIMITS.hard_max_duration_ms) {
    issues.push({ type: 'warning', key: 'duration', text: isEn ? 'Duration > 7s' : 'แสดงนานเกิน 7 วินาที' });
  }
  return issues;
}

function calculateQuality() {
  const map = {};
  appState.cues.forEach((cue, index) => {
    cueIssues(cue, index).forEach(issue => {
      if (!map[issue.key]) map[issue.key] = { ...issue, indexes: [] };
      map[issue.key].indexes.push(index);
    });
  });
  appState.issueMap = map;
  return map;
}

function qualityIndexes() {
  return [...new Set(Object.values(appState.issueMap).flatMap(group => group.indexes))].sort((a, b) => a - b);
}

export function renderQuality() {
  const isEn = getLang() === 'en';
  const map = calculateQuality();
  const groups = Object.values(map);
  const indexes = qualityIndexes();
  const count = indexes.length;

  const summaryEl = $('quality-summary');
  const filtersEl = $('quality-filters');
  const nextBtn = $('next-quality-issue');
  const warnCountEl = $('warn-filter-count');

  if (warnCountEl) warnCountEl.textContent = String(count);
  if (summaryEl) {
    summaryEl.textContent = count
      ? (isEn ? `${count} cues need review` : `พบ ${count} บรรทัดที่ควรตรวจ`)
      : (isEn ? 'All cues pass quality checks' : 'ไม่พบปัญหาตามกฎพื้นฐาน');
  }
  if (filtersEl) {
    filtersEl.innerHTML = groups.length
      ? groups
          .map(
            g =>
              `<button type="button" class="quality-chip ${g.type}" data-issue="${escapeHtml(g.key)}">${escapeHtml(g.text)} · ${g.indexes.length}</button>`,
          )
          .join('')
      : `<span class="tag ok">${isEn ? 'Ready to export' : 'พร้อมส่งออก'}</span>`;
  }
  if (nextBtn) nextBtn.disabled = !indexes.length;
  if (appState.qualityCursor >= indexes.length) appState.qualityCursor = -1;
}

function scheduleQualityRender() {
  clearTimeout(appState.qualityTimer);
  appState.qualityTimer = setTimeout(renderQuality, 180);
}

function goToNextQualityIssue() {
  const indexes = qualityIndexes();
  if (!indexes.length) return;
  appState.qualityCursor = (appState.qualityCursor + 1) % indexes.length;
  focusCue(indexes[appState.qualityCursor]);
  const isEn = getLang() === 'en';
  $('quality-summary').textContent = isEn
    ? `Issue ${appState.qualityCursor + 1} of ${indexes.length}`
    : `ปัญหา ${appState.qualityCursor + 1} จาก ${indexes.length} จุด`;
}

export function focusCue(index) {
  const row = document.querySelector(`.cue-card[data-index="${index}"]`);
  if (!row) return;
  row.scrollIntoView({ behavior: 'smooth', block: 'center' });
  const area = row.querySelector('textarea');
  if (area) area.focus();
}

function buildCueMetaHtml(cue, index) {
  const isEn = getLang() === 'en';
  const duration = Math.max(0, (cue.end_ms - cue.start_ms) / 1000);
  const chars = displayLength(cue.text);
  const cps = duration > 0 ? Math.round(chars / duration) : 0;
  const cpsClass = cps > CUE_LIMITS.max_chars_per_second ? 'cps-warn' : 'cps-ok';
  const issues = cueIssues(cue, index);
  const issueHtml = issues
    .map(i => `<span class="cue-${i.type}">${escapeHtml(i.text)}</span>`)
    .join(' · ');

  return `
    <span>${chars} ${isEn ? 'chars' : 'ตัวอักษร'}</span>
    <span>${duration.toFixed(1)}s</span>
    <span class="${cpsClass}">${cps} CPS</span>
    ${issueHtml}
  `;
}

/**
 * In-place DOM update for a single cue row — NEVER rebuilds #cue-list or steals focus!
 */
function updateCueRowInPlace(row, index) {
  const cue = appState.cues[index];
  if (!row || !cue) return;
  const issues = cueIssues(cue, index);
  row.classList.toggle('has-error', issues.some(i => i.type === 'error'));
  const meta = row.querySelector('.cue-meta');
  if (meta) meta.innerHTML = buildCueMetaHtml(cue, index);
}

export function renderCues() {
  const list = $('cue-list');
  if (!list) return;
  const isEn = getLang() === 'en';
  const filterWarn = appState.filterWarnings;

  const html = appState.cues
    .map((cue, index) => {
      const issues = cueIssues(cue, index);
      if (filterWarn && !issues.length) return '';
      const hasErr = issues.some(i => i.type === 'error');
      const isActive = index === appState.activeCueIndex;

      return `
        <article class="cue-card${hasErr ? ' has-error' : ''}${isActive ? ' active' : ''}" data-index="${index}">
          <div class="cue-play-col">
            <button class="cue-number" type="button" data-action="seek" title="${isEn ? 'Seek to cue' : 'ข้ามไปช่วงนี้'}">#${index + 1}</button>
            <button class="play-cue-btn" type="button" data-action="play" title="${isEn ? 'Play this cue' : 'เล่นช่วงนี้'}" aria-label="${isEn ? `Play cue ${index + 1}` : `เล่นช่วงที่ ${index + 1}`}">▶</button>
          </div>
          <div class="cue-times">
            <input class="time-input" data-field="start" value="${formatTime(cue.start_ms)}" aria-label="Start ${index + 1}">
            <input class="time-input" data-field="end" value="${formatTime(cue.end_ms)}" aria-label="End ${index + 1}">
            <span class="time-err" hidden></span>
          </div>
          <div class="cue-text-col">
            <textarea data-field="text" aria-label="Text ${index + 1}">${escapeHtml(cue.text)}</textarea>
            <div class="cue-meta">${buildCueMetaHtml(cue, index)}</div>
          </div>
          <div class="cue-actions">
            <button type="button" data-action="split">${t('btn_split')}</button>
            <button type="button" data-action="merge" ${index === appState.cues.length - 1 ? 'disabled' : ''}>${t('btn_merge')}</button>
            <button type="button" class="delete" data-action="delete">${t('btn_delete')}</button>
          </div>
        </article>
      `;
    })
    .join('');

  list.innerHTML = html || `<div class="media-placeholder">${escapeHtml(isEn ? 'No matching cues.' : 'ไม่พบบรรทัดที่ตรงเงื่อนไข')}</div>`;
  renderQuality();
  highlightActiveCue(true);
}

function handleCueAction(action, index) {
  if (action === 'play') {
    playCue(index);
    return;
  }
  if (action === 'seek') {
    const media = $('media-player');
    if (media && appState.cues[index]) {
      media.currentTime = appState.cues[index].start_ms / 1000;
    }
    highlightActiveCue(true);
    return;
  }

  commitPendingEdit();
  let change;
  if (action === 'delete') {
    change = cues => deleteCue(cues, index);
  } else if (action === 'merge') {
    change = cues => mergeCue(cues, index);
  } else if (action === 'split') {
    const cue = appState.cues[index];
    const media = $('media-player');
    const selection =
      lastTextSelection?.index === index && lastTextSelection.text === cue.text
        ? lastTextSelection
        : null;
    const selectionPosition = selection ? Math.round((selection.start + selection.end) / 2) : null;
    const selectionRatio =
      selectionPosition > 0 && selectionPosition < cue.text.length
        ? selectionPosition / cue.text.length
        : null;
    const mediaMs = media && Number.isFinite(media.currentTime) ? Math.round(media.currentTime * 1000) : null;
    change = cues => splitCue(cues, index, { selectionRatio, mediaMs });
  } else {
    return;
  }

  const error = applyEdit(appState, change);
  if (error) {
    toast(error, 'error');
    return;
  }
  if (action === 'split') lastTextSelection = null;
  updateHistoryButtons();
  setDirty(true);
  renderCues();
}

export function addCue() {
  checkpoint();
  const last = appState.cues.at(-1);
  const media = $('media-player');
  const start =
    media && Number.isFinite(media.currentTime)
      ? Math.max(Math.round(media.currentTime * 1000), last?.end_ms || 0)
      : last?.end_ms || 0;
  appState.cues.push({
    start_ms: start,
    end_ms: start + 2000,
    text: getLang() === 'en' ? 'New subtitle' : 'ข้อความใหม่',
  });
  setDirty(true);
  renderCues();
  focusCue(appState.cues.length - 1);
}

/* ============================================================================
   OPEN / SAVE / RESET / IMPORT SRT
   ============================================================================ */
export async function openEditor({ mediaAvailable = false } = {}) {
  try {
    const response = await fetch(`/api/subtitles/${appState.taskId}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);

    appState.cues = parseSrt(data.content);
    appState.undo = [];
    appState.redo = [];
    appState.mediaAvailable = Boolean(mediaAvailable || appState.hasVideo || appState.localSelection || appState.file);
    appState.filterWarnings = false;
    $('btn-filter-warn')?.classList.remove('active');
    $('btn-filter-warn')?.setAttribute('aria-pressed', 'false');

    setDirty(false);
    updateHistoryButtons();
    await loadVideoOptions();
    setupMedia();
    renderCues();
    updateExportLabels();

    $('header-render').disabled = !appState.hasVideo;
    $('header-download-srt').disabled = false;
    $('header-download-txt').disabled = false;
    $('render-panel').hidden = true;
    $('render-progress').hidden = true;
    $('render-result').hidden = true;
    $('editor-file-name').textContent = appState.editorName || appState.file?.name || 'Subtitle Editor';

    showEditorView();
    setBusyCb(false);
  } catch (error) {
    toast(error.message, 'error');
    setBusyCb(false);
  }
}

export function showEditorView() {
  document.body.dataset.view = 'editor';
  $('srt-setup-view').hidden = true;
  $('editor-section').hidden = false;
  document.querySelectorAll('.editor-only').forEach(el => {
    el.hidden = false;
  });
  updateBackToEditorButton();
}

export async function saveSrt() {
  if (!appState.taskId) return false;
  try {
    const content = serializeSrt();
    const response = await fetch(`/api/subtitles/${appState.taskId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    appState.cues = parseSrt(data.content);
    setDirty(false);
    toast(getLang() === 'en' ? 'Subtitles saved' : 'บันทึกคำบรรยายแล้ว');
    return true;
  } catch (error) {
    toast(`${getLang() === 'en' ? 'Save failed' : 'บันทึกไม่สำเร็จ'}: ${error.message}`, 'error');
    return false;
  }
}

export async function importSrtFile(srtFile) {
  if (!srtFile) return;
  const isEn = getLang() === 'en';
  try {
    const form = new FormData();
    form.append('srt', srtFile);
    if (appState.localSelection) {
      form.append('selection_id', appState.localSelection);
    } else if (appState.file) {
      form.append('media', appState.file);
    }
    const response = await fetch('/api/editor/import', {
      method: 'POST',
      body: form,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Import failed');

    appState.taskId = data.task_id;
    appState.hasVideo = Boolean(data.has_video);
    appState.editorName = data.input_name || srtFile.name;
    await openEditor({ mediaAvailable: Boolean(data.media_available) });
    toast(isEn ? `Opened ${appState.editorName} (${data.cue_count} cues)` : `เปิดไฟล์ ${appState.editorName} แล้ว (${data.cue_count} บรรทัด)`);
  } catch (error) {
    toast(error.message, 'error');
  }
}

/* ============================================================================
   VIDEO RENDER (REUSES SERVER-RETAINED SOURCE WITHOUT RE-UPLOAD)
   ============================================================================ */
export function stopRenderPolling() {
  if (appState.renderPolling) {
    clearInterval(appState.renderPolling);
    appState.renderPolling = null;
  }
}

async function pollVideoRender() {
  const renderId = appState.renderId;
  if (!renderId) return;
  try {
    const response = await fetch(
      `/api/video-render/status/${encodeURIComponent(renderId)}?since=${appState.renderLogState?.total || 0}`,
    );
    const data = await response.json();
    if (appState.renderId !== renderId) return;
    if (!response.ok) throw new Error(data.error || 'Render status failed');

    const statusKey = `render_${data.status}`;
    $('render-status').textContent = t(statusKey) !== statusKey ? t(statusKey) : data.status;
    $('render-percent').textContent = `${data.progress || 0}%`;
    $('render-progress-bar').style.width = `${data.progress || 0}%`;
    $('render-eta').textContent =
      data.status === 'queued'
        ? (getLang() === 'en' ? 'Waiting in queue...' : 'กำลังรอเริ่มงาน...')
        : formatEta(data.eta_seconds);

    appState.renderLogState = mergeLogs(appState.renderLogState, data);
    $('render-logs').textContent = appState.renderLogState.lines.join('\n');
    $('render-logs').scrollTop = $('render-logs').scrollHeight;

    if (data.status === 'completed') {
      stopRenderPolling();
      $('render-eta').textContent = getLang() === 'en' ? 'Completed' : 'เสร็จแล้ว';
      $('cancel-render').disabled = true;
      $('header-render').disabled = false;
      $('render-result').hidden = false;
      $('render-output-player').src = pluginUrl(`/api/video-render/${encodeURIComponent(appState.renderId)}/preview`);
      $('render-result').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } else if (data.status === 'cancelled') {
      stopRenderPolling();
      $('render-eta').textContent = '';
      $('cancel-render').disabled = true;
      $('header-render').disabled = false;
      toast(getLang() === 'en' ? 'Render cancelled and temp files cleaned up' : 'ยกเลิกและลบไฟล์วิดีโอที่ยังไม่สมบูรณ์แล้ว');
    } else if (data.status === 'failed') {
      stopRenderPolling();
      $('render-eta').textContent = '';
      $('cancel-render').disabled = true;
      $('header-render').disabled = false;
      toast(data.error || t('render_failed'), 'error');
    }
  } catch (error) {
    console.error(error);
  }
}

export async function startVideoRender() {
  if (!appState.taskId || !appState.hasVideo) return;
  const startBtn = $('header-render');
  startBtn.disabled = true;
  appState.renderId = null;
  appState.renderLogState = { lines: [], total: 0 };

  $('render-panel').hidden = false;
  $('render-result').hidden = true;
  $('render-progress').hidden = false;
  $('render-status').textContent = t('render_reserved');
  $('render-percent').textContent = '0%';
  $('render-progress-bar').style.width = '0%';
  $('render-eta').textContent = getLang() === 'en' ? 'Preparing...' : 'กำลังเตรียมการ...';
  $('render-logs').textContent = '';
  $('cancel-render').disabled = false;
  $('render-panel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  if (appState.dirty && !(await saveSrt())) {
    startBtn.disabled = false;
    $('render-progress').hidden = true;
    return;
  }

  try {
    const reservedResponse = await fetch(`/api/video-render/${encodeURIComponent(appState.taskId)}/reservations`, {
      method: 'POST',
    });
    const reserved = await reservedResponse.json();
    if (!reservedResponse.ok) {
      throw new Error(typeof reserved.error === 'string' ? reserved.error : reserved.error?.message || 'Reservation failed');
    }
    appState.renderId = reserved.render_id;

    // Reuse server-retained source (_source_path) without re-uploading!
    const form = new FormData();
    const style = currentSubtitleStyle();
    Object.entries(style).forEach(([key, value]) => form.append(key, String(value)));

    const renderRes = await fetch(
      `/api/video-render/${encodeURIComponent(appState.taskId)}?render_id=${encodeURIComponent(appState.renderId)}`,
      { method: 'POST', body: form },
    );
    const renderData = await renderRes.json();
    if (!renderRes.ok) {
      if (renderData.status === 'cancelled') return;
      throw new Error(typeof renderData.error === 'string' ? renderData.error : renderData.error?.message || t('render_failed'));
    }

    await pollVideoRender();
    appState.renderPolling = setInterval(pollVideoRender, 1000);
  } catch (error) {
    stopRenderPolling();
    startBtn.disabled = false;
    $('cancel-render').disabled = true;
    $('render-status').textContent = t('render_failed');
    $('render-percent').textContent = 'ERROR';
    $('render-eta').textContent = '';
    $('render-logs').textContent = error.message;
    toast(error.message, 'error');
  }
}

/* ============================================================================
   EVENT BINDINGS (DELEGATED)
   ============================================================================ */
export function bindEditorEvents() {
  const cueList = $('cue-list');

  // Event delegation on #cue-list — zero per-row listener rebinding!
  cueList?.addEventListener('focusin', event => {
    const fieldEl = event.target.closest('[data-field]');
    const row = event.target.closest('.cue-card');
    if (!fieldEl || !row) return;
    const index = +row.dataset.index;
    appState.editStart = cloneEditorCues(appState.cues);
    if (fieldEl.dataset.field === 'text') {
      lastTextSelection = {
        index,
        start: fieldEl.selectionStart,
        end: fieldEl.selectionEnd,
        text: fieldEl.value,
      };
    }
  });

  const rememberSelection = event => {
    const fieldEl = event.target.closest('textarea[data-field="text"]');
    const row = event.target.closest('.cue-card');
    if (!fieldEl || !row) return;
    lastTextSelection = {
      index: +row.dataset.index,
      start: fieldEl.selectionStart,
      end: fieldEl.selectionEnd,
      text: fieldEl.value,
    };
  };
  cueList?.addEventListener('select', rememberSelection, true);
  cueList?.addEventListener('keyup', rememberSelection);

  cueList?.addEventListener('input', event => {
    const fieldEl = event.target.closest('[data-field]');
    const row = event.target.closest('.cue-card');
    if (!fieldEl || !row) return;
    const index = +row.dataset.index;
    const cue = appState.cues[index];
    if (!cue) return;
    const field = fieldEl.dataset.field;

    if (field === 'text') {
      cue.text = fieldEl.value;
      lastTextSelection = {
        index,
        start: fieldEl.selectionStart,
        end: fieldEl.selectionEnd,
        text: fieldEl.value,
      };
      updateCueRowInPlace(row, index);
      setDirty(true);
      scheduleQualityRender();
      if (index === appState.activeCueIndex) highlightActiveCue(true);
    } else {
      const parsed = parseTime(fieldEl.value);
      const errEl = row.querySelector('.time-err');
      if (parsed === null) {
        // Inline timestamp validation error state — NEVER silently revert!
        fieldEl.classList.add('bad');
        row.classList.add('invalid');
        if (errEl) {
          errEl.textContent = t('time_invalid');
          errEl.hidden = false;
        }
      } else {
        fieldEl.classList.remove('bad');
        const stillBad = row.querySelector('.time-input.bad');
        if (!stillBad) {
          row.classList.remove('invalid');
          if (errEl) {
            errEl.textContent = '';
            errEl.hidden = true;
          }
        }
        cue[field + '_ms'] = parsed;
        updateCueRowInPlace(row, index);
        setDirty(true);
        scheduleQualityRender();
        highlightActiveCue(true);
      }
    }
  });

  // Commit undo checkpoint on focusout WITHOUT rebuilding DOM or losing focus!
  cueList?.addEventListener('focusout', event => {
    if (event.target.closest('[data-field]')) {
      commitPendingEdit();
    }
  });

  cueList?.addEventListener('mousedown', event => {
    if (event.target.closest('[data-action]')) {
      event.preventDefault();
    }
  });

  cueList?.addEventListener('click', event => {
    const btn = event.target.closest('[data-action]');
    const row = event.target.closest('.cue-card');
    if (!btn || !row) return;
    handleCueAction(btn.dataset.action, +row.dataset.index);
  });

  // Quality filter chips delegation
  $('quality-filters')?.addEventListener('click', event => {
    const chip = event.target.closest('[data-issue]');
    if (!chip) return;
    const group = appState.issueMap[chip.dataset.issue];
    if (!group?.indexes.length) return;
    const indexes = qualityIndexes();
    const target = group.indexes[0];
    appState.qualityCursor = indexes.indexOf(target);
    focusCue(target);
  });

  // Subtitle style controls: layout + persist ONLY on user change
  ['subtitle-font', 'subtitle-position', 'subtitle-background'].forEach(id => {
    $(id)?.addEventListener('change', () => {
      layoutSubtitleOverlay();
      persistSubtitleStyle();
    });
  });
  ['subtitle-font-size', 'subtitle-outline', 'subtitle-shadow', 'subtitle-margin'].forEach(id => {
    $(id)?.addEventListener('input', () => {
      layoutSubtitleOverlay();
      persistSubtitleStyle();
    });
  });

  $('toggle-subtitle-style')?.addEventListener('click', () => {
    const panel = $('subtitle-style-advanced');
    const btn = $('toggle-subtitle-style');
    if (!panel || !btn) return;
    const show = panel.hidden;
    panel.hidden = !show;
    btn.setAttribute('aria-expanded', String(show));
    btn.textContent = show ? t('style_less') : t('style_more');
  });

  $('subtitle-overlay')?.addEventListener('click', () => {
    const idx = Number($('subtitle-overlay').dataset.index);
    if (Number.isInteger(idx)) focusCue(idx);
  });

  // Toolbar controls
  $('undo')?.addEventListener('click', undo);
  $('redo')?.addEventListener('click', redo);
  $('add-cue')?.addEventListener('click', addCue);
  $('add-cue-bottom')?.addEventListener('click', addCue);
  $('next-quality-issue')?.addEventListener('click', goToNextQualityIssue);

  $('play-current')?.addEventListener('click', () => {
    const index = activeCueIndex();
    playCue(index >= 0 ? index : 0);
  });

  $('btn-follow-play')?.addEventListener('click', event => {
    appState.followPlayback = !appState.followPlayback;
    event.currentTarget.classList.toggle('active', appState.followPlayback);
    event.currentTarget.setAttribute('aria-pressed', String(appState.followPlayback));
  });

  $('btn-filter-warn')?.addEventListener('click', event => {
    appState.filterWarnings = !appState.filterWarnings;
    event.currentTarget.classList.toggle('active', appState.filterWarnings);
    event.currentTarget.setAttribute('aria-pressed', String(appState.filterWarnings));
    renderCues();
  });

  $('toggle-find')?.addEventListener('click', () => {
    const panel = $('find-panel');
    panel.hidden = !panel.hidden;
    if (!panel.hidden) $('find-text')?.focus();
  });

  $('replace-all')?.addEventListener('click', async () => {
    const isEn = getLang() === 'en';
    const find = $('find-text').value;
    const replacement = $('replace-text').value;
    if (!find) {
      toast(isEn ? 'Enter text to find' : 'กรอกคำที่ต้องการค้นหา', 'error');
      return;
    }
    const flags = $('match-case').checked ? 'g' : 'gi';
    const pattern = new RegExp(find.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), flags);
    let count = 0;
    appState.cues.forEach(cue => {
      count += (cue.text.match(pattern) || []).length;
    });
    if (!count) {
      $('replace-result').textContent = isEn ? 'No matches found' : 'ไม่พบคำที่ค้นหา';
      return;
    }
    const choice = await confirmModal({
      title: isEn ? 'Replace all matches?' : 'แทนที่ทั้งหมด?',
      body: isEn ? `Replace ${count} matching occurrences?` : `แทนที่ทั้งหมด ${count} จุดหรือไม่?`,
      confirmText: isEn ? 'Replace all' : 'แทนที่ทั้งหมด',
      cancelText: isEn ? 'Cancel' : 'ยกเลิก',
    });
    if (choice !== 'confirm') return;

    checkpoint();
    appState.cues.forEach(cue => {
      cue.text = cue.text.replace(pattern, replacement);
    });
    setDirty(true);
    renderCues();
    $('replace-result').textContent = isEn ? `Replaced ${count} matches` : `แทนที่แล้ว ${count} จุด`;
  });

  // Header & file actions
  $('header-save')?.addEventListener('click', saveSrt);

  $('header-download-srt')?.addEventListener('click', async () => {
    if (appState.dirty && !(await saveSrt())) return;
    location.href = pluginUrl(`/api/download/${appState.taskId}`);
  });

  $('header-download-txt')?.addEventListener('click', async () => {
    if (appState.dirty && !(await saveSrt())) return;
    location.href = pluginUrl(`/api/download/${appState.taskId}/txt`);
  });

  $('header-render')?.addEventListener('click', startVideoRender);

  $('header-open-file')?.addEventListener('click', async () => {
    if (appState.dirty) {
      const isEn = getLang() === 'en';
      const choice = await confirmModal({
        title: isEn ? 'Unsaved changes' : 'ยังไม่ได้บันทึกการแก้ไข',
        body: isEn
          ? 'You have unsaved subtitle edits. Save before returning to file setup?'
          : 'คุณมีการแก้ไขซับไตเติลที่ยังไม่ได้บันทึก ต้องการบันทึกก่อนกลับหน้าเลือกไฟล์หรือไม่?',
        confirmText: isEn ? 'Save & Leave' : 'บันทึก & กลับ',
        secondaryText: isEn ? 'Discard & Leave' : 'ไม่บันทึก & กลับ',
        cancelText: isEn ? 'Stay here' : 'อยู่หน้าเดิม',
      });
      if (choice === 'cancel') return;
      if (choice === 'confirm' && !(await saveSrt())) return;
    }
    showSetupCb();
  });

  $('btn-back-to-editor')?.addEventListener('click', () => {
    if (appState.taskId && appState.cues.length) {
      showEditorView();
    }
  });

  $('reset-srt')?.addEventListener('click', async () => {
    const isEn = getLang() === 'en';
    const choice = await confirmModal({
      title: isEn ? 'Reset to original subtitles?' : 'คืนค่าคำบรรยายต้นฉบับ?',
      body: isEn
        ? 'Restore all cue text and timestamps back to the original Whisper output?'
        : 'คืนข้อความและเวลาทั้งหมดกลับเป็นผลลัพธ์แรกจาก Whisper หรือไม่?',
      confirmText: isEn ? 'Reset' : 'คืนค่าต้นฉบับ',
      cancelText: isEn ? 'Cancel' : 'ยกเลิก',
      danger: true,
    });
    if (choice !== 'confirm') return;

    const response = await fetch(`/api/subtitles/${appState.taskId}/reset`, { method: 'POST' });
    const data = await response.json();
    if (!response.ok) {
      toast(data.error, 'error');
      return;
    }
    checkpoint();
    appState.cues = parseSrt(data.content);
    setDirty(false);
    renderCues();
    toast(isEn ? 'Restored original subtitles' : 'คืนค่าต้นฉบับแล้ว');
  });

  $('cancel-render')?.addEventListener('click', async () => {
    if (!appState.renderId) return;
    const isEn = getLang() === 'en';
    const choice = await confirmModal({
      title: isEn ? 'Cancel video render?' : 'ยกเลิกการสร้างวิดีโอ?',
      body: isEn
        ? 'Stop rendering and remove temporary video files?'
        : 'หยุดการสร้างวิดีโอและลบไฟล์ชั่วคราวที่ยังไม่สมบูรณ์หรือไม่?',
      confirmText: isEn ? 'Cancel render' : 'ยกเลิกการสร้าง',
      cancelText: isEn ? 'Continue' : 'ทำต่อ',
      danger: true,
    });
    if (choice !== 'confirm') return;

    const renderId = appState.renderId;
    $('cancel-render').disabled = true;
    if (appState.renderXhr) appState.renderXhr.abort();
    await fetch(`/api/video-render/${encodeURIComponent(renderId)}/cancel`, { method: 'POST' });
  });

  $('download-video')?.addEventListener('click', () => {
    if (appState.renderId) {
      location.href = pluginUrl(`/api/video-render/${encodeURIComponent(appState.renderId)}/download`);
    }
  });
}
