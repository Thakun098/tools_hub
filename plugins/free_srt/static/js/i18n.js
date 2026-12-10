import { $ } from './dom.js';
import { pluginBase } from './api.js';

const STRINGS = {
  th: {
    save_saved: 'บันทึกแล้ว',
    save_dirty: 'ยังไม่บันทึก',
    btn_back_editor: 'กลับไปยังตัวแก้ไข',
    btn_new_file: '＋ เปิดไฟล์ใหม่',
    btn_save: 'บันทึก',
    btn_burn: 'สร้างวิดีโอพร้อมซับ',
    recovery_title: 'พบคำบรรยายที่สำรองอัตโนมัติ',
    recovery_discard: 'ไม่ใช้ข้อมูลสำรอง',
    recovery_restore: 'กู้คืนคำบรรยาย',
    gpu_title: 'ตรวจพบการ์ดจอที่รองรับ GPU — เร่งความเร็วถอดเสียงได้ 5–10 เท่า',
    gpu_sub: 'รองรับทั้ง Vulkan (~24 MB • AMD / Intel / NVIDIA) และ CUDA (~266 MB • NVIDIA) — กดเลือกเมื่อคุณพร้อม',
    btn_dl_vulkan: 'ดาวน์โหลด Vulkan (~24 MB)',
    btn_dl_cuda: 'ดาวน์โหลด CUDA (~266 MB)',
    btn_keep_cpu: 'ใช้ CPU ต่อไป',
    btn_cancel: 'ยกเลิก',
    drop_title: 'เลือกวิดีโอหรือไฟล์เสียงเพื่อสร้างซับไตเติล',
    drop_sub: 'รองรับ MP4, MKV, MOV, MP3, WAV, M4A • ประมวลผลออฟไลน์ 100% บนเครื่องของคุณ',
    btn_pick_media: 'เลือกไฟล์จากเครื่อง',
    btn_import_srt: 'เปิดไฟล์ .SRT ที่มีอยู่แล้ว',
    btn_browser_upload: 'หรืออัปโหลดผ่านเบราว์เซอร์ (ลากไฟล์มาวางก็ได้)',
    btn_change: 'เปลี่ยนไฟล์',
    lbl_engine: 'เอนจินถอดเสียง',
    engine_whisper_hint: 'หลายภาษา • CPU / GPU',
    engine_paxa_hint: 'ไทย-อังกฤษ • เร็วบน CPU',
    paxa_runtime_title: 'ต้องติดตั้ง Paxa ASR runtime ก่อนใช้งาน',
    paxa_runtime_sub: 'ติดตั้งส่วนเสริม CPU บนเครื่องสำหรับถอดเสียงภาษาไทย-อังกฤษ',
    btn_dl_paxa_runtime: 'ดาวน์โหลด Paxa Runtime',
    lbl_model: 'โมเดลถอดเสียง',
    lbl_lang: 'ภาษาในเสียง',
    lang_auto: 'ตรวจจับอัตโนมัติ (Auto)',
    lang_th: 'ภาษาไทย (Thai)',
    lang_paxa_auto: 'อัตโนมัติ ไทย-อังกฤษ (Paxa ASR)',
    paxa_compute_note: 'Paxa ASR ทำงานบน CPU อัตโนมัติ (ไม่ใช้ GPU) — สามารถปรับจำนวน CPU Threads ด้านบนได้',
    btn_adv: 'ตั้งค่าเพิ่มเติม',
    tab_models: 'โมเดล & พื้นที่เก็บ',
    tab_glossary: 'สมุดคำศัพท์ (Glossary)',
    tab_compute: 'ฮาร์ดแวร์ (Compute)',
    models_hint: 'โมเดลใหญ่ขึ้นมักแม่นยำกว่า แต่ใช้เวลาและพื้นที่จัดเก็บมากขึ้น',
    loading_models: 'กำลังอ่านข้อมูลโมเดล...',
    lbl_old_outputs: 'ไฟล์ผลลัพธ์เก่าที่ไม่ได้ใช้งาน (outputs)',
    loading_storage: 'กำลังตรวจสอบพื้นที่...',
    btn_prune: 'ล้างแคชเก่า',
    glossary_card_title: 'สมุดคำศัพท์เฉพาะ (Glossary)',
    glossary_card_sub: 'บันทึกชื่อเฉพาะหรือคำที่ระบบมักฟังผิด เพื่อใช้เป็นคำใบ้ Whisper และแก้คำในตัวแก้ไข',
    btn_open_glossary: 'เปิดสมุดคำศัพท์',
    lbl_compute_mode: 'วิธีประมวลผล',
    opt_cpu: 'CPU เท่านั้น',
    opt_gpu: 'เร่งด้วย GPU',
    lbl_gpu_backend: 'GPU Backend',
    opt_auto: 'อัตโนมัติ (แนะนำ)',
    lbl_threads: 'CPU Threads',
    hint_offline: 'ประมวลผลบนเครื่อง 100% — ไฟล์ต้นฉบับจะไม่ถูกแก้ไขหรือลบ',
    btn_start: '▶ เริ่มถอดเสียง',
    stage_preflight: '1. ตรวจสอบไฟล์',
    stage_audio: '2. แยกเสียง 16kHz',
    stage_whisper: '3. ถอดเสียง Whisper',
    stage_segment: '4. จัดรูปแบบซับ',
    lbl_logs: 'ดูบันทึกการทำงาน (Logs)',
    backup_ready: 'สำรองอัตโนมัติพร้อมทำงาน',
    btn_reset: 'คืนค่าต้นฉบับ',
    btn_glossary: 'สมุดคำศัพท์',
    key_play: 'เล่น/หยุด',
    key_save: 'บันทึก',
    key_undo: 'ย้อนกลับ',
    style_title: 'รูปแบบคำบรรยาย (Live Preview)',
    style_more: 'ปรับละเอียด ▾',
    style_less: 'ซ่อน ▴',
    style_font: 'ฟอนต์',
    style_size: 'ขนาด (pt)',
    style_pos: 'ตำแหน่งแนวตั้ง',
    pos_bottom: 'ด้านล่าง (Bottom)',
    pos_middle: 'กึ่งกลาง (Middle)',
    pos_top: 'ด้านบน (Top)',
    style_box: 'พื้นหลังกล่องดำ',
    style_stroke: 'เส้นขอบ (Stroke)',
    style_shadow: 'เงา (Shadow)',
    style_margin: 'ระยะจากขอบ',
    render_done_title: 'วิดีโอพร้อมซับสร้างเสร็จแล้ว',
    render_done_sub: 'ไฟล์ MP4 ที่ฝังคำบรรยายล่าสุดเรียบร้อยแล้ว',
    btn_download_video: '↓ ดาวน์โหลด MP4',
    btn_find: '⌕ ค้นหา',
    btn_play_cue: 'เล่นช่วงนี้',
    btn_follow: '◎ ติดตามการเล่น',
    btn_warn_filter: 'แจ้งเตือน',
    btn_add_cue: '＋ เพิ่มบรรทัด',
    match_case: 'ตัวพิมพ์ตรงกัน',
    btn_replace_all: 'แทนที่ทั้งหมด',
    btn_next_issue: 'ปัญหาถัดไป ↓',
    btn_add_cue_bottom: '＋ เพิ่มบรรทัดท้ายรายการ',
    glossary_title: 'สมุดคำศัพท์',
    glossary_desc: 'บันทึกชื่อเฉพาะหรือคำที่ระบบมักฟังผิด เพื่อใช้กับงานนี้และช่วย Whisper ในรอบถัดไป',
    glossary_guide: 'ตัวอย่าง: “พรีเมียโปร” → “Premiere Pro” หรือเว้นช่องขวาว่างเพื่อลบคำ',
    glossary_col_from: 'คำที่มักพบผิด / ต้องการลบ',
    glossary_col_to: 'คำที่ถูกต้อง (เว้นว่าง = ลบ)',
    glossary_add: '＋ เพิ่มคำ',
    glossary_import: 'นำเข้า',
    glossary_export: 'ส่งออก',
    glossary_apply: 'ใช้กับคำบรรยายนี้',
    glossary_save: 'บันทึกสมุดคำศัพท์',
    status_reserved: 'กำลังจองคิว...',
    status_uploading: 'กำลังอัปโหลดไฟล์...',
    status_preflighting: 'กำลังตรวจสอบไฟล์...',
    status_starting: 'กำลังเริ่มงาน...',
    status_queued: 'อยู่ในคิว...',
    status_converting: 'กำลังแยกเสียง 16kHz ด้วย FFmpeg...',
    status_extracting: 'กำลังแยกเสียง 16kHz ด้วย FFmpeg...',
    status_transcribing: 'กำลังถอดเสียงด้วย Whisper...',
    status_segmenting: 'กำลังจัดรูปแบบคำบรรยาย...',
    status_cancelling: 'กำลังยกเลิก...',
    status_completed: 'สร้าง SRT เสร็จแล้ว',
    status_cancelled: 'ยกเลิกงานแล้ว',
    status_failed: 'เกิดข้อผิดพลาด',
    render_reserved: 'กำลังจองคิวสร้างวิดีโอ...',
    render_uploading: 'กำลังส่งข้อมูล...',
    render_preflighting: 'กำลังตรวจสอบวิดีโอ...',
    render_queued: 'อยู่ในคิวสร้างวิดีโอ...',
    render_rendering: 'กำลังฝังซับและสร้าง MP4...',
    render_cancelling: 'กำลังยกเลิก...',
    render_cancelled: 'ยกเลิกการสร้างวิดีโอแล้ว',
    render_completed: 'สร้างวิดีโอพร้อมซับเสร็จแล้ว',
    render_failed: 'สร้างวิดีโอไม่สำเร็จ',
    time_invalid: 'รูปแบบเวลาไม่ถูกต้อง (00:00:00,000)',
    btn_split: 'แยก',
    btn_merge: 'รวม',
    btn_delete: 'ลบ',
  },
  en: {
    save_saved: 'Saved',
    save_dirty: 'Unsaved',
    btn_back_editor: 'Back to Editor',
    btn_new_file: '＋ New File',
    btn_save: 'Save',
    btn_burn: 'Burn Subtitles (MP4)',
    recovery_title: 'Auto-saved subtitles found',
    recovery_discard: 'Discard backup',
    recovery_restore: 'Restore subtitles',
    gpu_title: 'Compatible GPU detected — transcribe 5–10× faster',
    gpu_sub: 'Supports both Vulkan (~24 MB • AMD / Intel / NVIDIA) and CUDA (~266 MB • NVIDIA) — opt-in when ready',
    btn_dl_vulkan: 'Download Vulkan (~24 MB)',
    btn_dl_cuda: 'Download CUDA (~266 MB)',
    btn_keep_cpu: 'Keep CPU',
    btn_cancel: 'Cancel',
    drop_title: 'Select a video or audio file to create subtitles',
    drop_sub: 'Supports MP4, MKV, MOV, MP3, WAV, M4A • 100% offline local processing',
    btn_pick_media: 'Choose Local File',
    btn_import_srt: 'Open existing .SRT',
    btn_browser_upload: 'Or upload via browser (drag & drop supported)',
    btn_change: 'Change',
    lbl_engine: 'Transcription Engine',
    engine_whisper_hint: 'Multi-language • CPU / GPU',
    engine_paxa_hint: 'Fast CPU • Thai-English',
    paxa_runtime_title: 'Paxa ASR runtime required',
    paxa_runtime_sub: 'One-click local CPU sidecar for Thai-English transcription.',
    btn_dl_paxa_runtime: 'Download Paxa Runtime',
    lbl_model: 'Transcription Model',
    lbl_lang: 'Audio Language',
    lang_auto: 'Auto-detect',
    lang_th: 'Thai (ภาษาไทย)',
    lang_paxa_auto: 'Auto Thai-English (Paxa ASR)',
    paxa_compute_note: 'Paxa ASR runs natively on CPU (no GPU needed) — you can tune CPU Threads above.',
    btn_adv: 'Advanced',
    tab_models: 'Models & Storage',
    tab_glossary: 'Glossary',
    tab_compute: 'Compute',
    models_hint: 'Larger models are more accurate but use more disk space and time.',
    loading_models: 'Loading models...',
    lbl_old_outputs: 'Old unused rendered outputs',
    loading_storage: 'Checking storage...',
    btn_prune: 'Prune old cache',
    glossary_card_title: 'Custom Glossary',
    glossary_card_sub: 'Save brand names or tricky terms to hint Whisper and fix cues in the editor.',
    btn_open_glossary: 'Open Glossary',
    lbl_compute_mode: 'Compute Mode',
    opt_cpu: 'CPU Only',
    opt_gpu: 'GPU Accelerated',
    lbl_gpu_backend: 'GPU Backend',
    opt_auto: 'Auto (Recommended)',
    lbl_threads: 'CPU Threads',
    hint_offline: '100% local processing — source files are never modified or deleted.',
    btn_start: '▶ Start Transcribing',
    stage_preflight: '1. Preflight',
    stage_audio: '2. Extract 16kHz',
    stage_whisper: '3. Whisper ASR',
    stage_segment: '4. Segment SRT',
    lbl_logs: 'View Logs',
    backup_ready: 'Auto-backup ready',
    btn_reset: 'Reset Original',
    btn_glossary: 'Glossary',
    key_play: 'Play/Pause',
    key_save: 'Save',
    key_undo: 'Undo',
    style_title: 'Subtitle Style (Live Preview)',
    style_more: 'More ▾',
    style_less: 'Hide ▴',
    style_font: 'Font',
    style_size: 'Size (pt)',
    style_pos: 'Vertical Position',
    pos_bottom: 'Bottom',
    pos_middle: 'Middle',
    pos_top: 'Top',
    style_box: 'Dark background box',
    style_stroke: 'Stroke',
    style_shadow: 'Shadow',
    style_margin: 'Edge margin',
    render_done_title: 'Subtitled video ready',
    render_done_sub: 'Your MP4 with burned-in subtitles is ready to preview or download.',
    btn_download_video: '↓ Download MP4',
    btn_find: '⌕ Find',
    btn_play_cue: 'Play cue',
    btn_follow: '◎ Follow',
    btn_warn_filter: 'Warnings',
    btn_add_cue: '＋ Add cue',
    match_case: 'Match case',
    btn_replace_all: 'Replace all',
    btn_next_issue: 'Next issue ↓',
    btn_add_cue_bottom: '＋ Add cue at end',
    glossary_title: 'Glossary',
    glossary_desc: 'Save custom terms or frequent misrecognitions for Whisper prompts and one-click fixes.',
    glossary_guide: 'Example: “พรีเมียโปร” → “Premiere Pro”, or leave the right field blank to delete a term.',
    glossary_col_from: 'Misheard / term to remove',
    glossary_col_to: 'Replacement (blank = delete)',
    glossary_add: '＋ Add term',
    glossary_import: 'Import',
    glossary_export: 'Export',
    glossary_apply: 'Apply to subtitles',
    glossary_save: 'Save Glossary',
    status_reserved: 'Reserving job...',
    status_uploading: 'Uploading file...',
    status_preflighting: 'Preflighting media...',
    status_starting: 'Starting job...',
    status_queued: 'Queued...',
    status_converting: 'Extracting 16kHz audio with FFmpeg...',
    status_extracting: 'Extracting 16kHz audio with FFmpeg...',
    status_transcribing: 'Transcribing with Whisper...',
    status_segmenting: 'Formatting & segmenting subtitles...',
    status_cancelling: 'Cancelling...',
    status_completed: 'SRT generated',
    status_cancelled: 'Job cancelled',
    status_failed: 'Error occurred',
    render_reserved: 'Reserving render job...',
    render_uploading: 'Sending render request...',
    render_preflighting: 'Checking video...',
    render_queued: 'Render queued...',
    render_rendering: 'Burning subtitles into MP4...',
    render_cancelling: 'Cancelling render...',
    render_cancelled: 'Render cancelled',
    render_completed: 'Video render completed',
    render_failed: 'Video render failed',
    time_invalid: 'Invalid timestamp (00:00:00,000)',
    btn_split: 'Split',
    btn_merge: 'Merge',
    btn_delete: 'Delete',
  },
};

let currentLang = 'th';
const langListeners = [];

export function getLang() {
  return currentLang;
}

export function t(key) {
  return STRINGS[currentLang]?.[key] ?? STRINGS.th[key] ?? key;
}

export function onLangChange(cb) {
  langListeners.push(cb);
}

export function applyI18n(lang) {
  currentLang = lang === 'en' ? 'en' : 'th';
  document.documentElement.lang = currentLang;
  document.documentElement.dataset.lang = currentLang;

  document.querySelectorAll('[data-i18n]').forEach(el => {
    const key = el.dataset.i18n;
    if (key && STRINGS[currentLang]?.[key] !== undefined) {
      el.textContent = STRINGS[currentLang][key];
    }
  });

  document.querySelectorAll('[data-set-lang]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.setLang === currentLang);
  });

  langListeners.forEach(cb => {
    try { cb(currentLang); } catch (err) { console.error(err); }
  });
}

function updateThemeButton(theme) {
  const btn = $('theme-toggle');
  if (!btn) return;
  const isDark = theme === 'dark';
  btn.setAttribute('aria-pressed', String(isDark));
  const icon = btn.querySelector('.theme-icon');
  const label = btn.querySelector('.theme-label');
  if (icon) icon.textContent = isDark ? '☀' : '☾';
  if (label) label.textContent = isDark ? 'Light' : 'Dark';
}

export function applyTheme(theme, { persist = true, onPersist } = {}) {
  const resolved = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = resolved;
  updateThemeButton(resolved);
  if (persist) {
    try { localStorage.setItem('tools-hub-theme', resolved); } catch {}
    if (window.ToolsHubBridge) {
      window.ToolsHubBridge.setTheme(resolved);
    }
    if (typeof onPersist === 'function') onPersist(resolved);
  }
}

export function initBridgeSync({ onThemePersist } = {}) {
  const bridge = window.ToolsHubBridge;
  const embedded = Boolean(bridge?.isEmbedded?.());

  // Hide ← Tools Hub link when embedded in Hub OR in standalone mode (no base_url)
  const backLink = $('hub-back-link');
  if (backLink) {
    backLink.hidden = embedded || !pluginBase;
  }

  // Hide redundant standalone theme/lang controls when embedded in Hub shell
  const standaloneControls = $('standalone-controls');
  if (standaloneControls) {
    standaloneControls.hidden = embedded;
  }

  // Resolve initial theme & language (default Thai 'th' for FreeSRT)
  let initialTheme = 'dark';
  let initialLang = 'th';
  if (bridge) {
    initialTheme = bridge.getTheme();
    initialLang = bridge.getLang() || 'th';
    bridge.onChange(({ theme, lang }) => {
      applyTheme(theme, { persist: false });
      applyI18n(lang || 'th');
    });
  } else {
    try {
      initialTheme = localStorage.getItem('tools-hub-theme') || localStorage.getItem('free-srt-theme') || 'dark';
      initialLang = localStorage.getItem('tools-hub-lang') || 'th';
    } catch {}
  }

  applyTheme(initialTheme, { persist: false });
  applyI18n(initialLang);

  const themeBtn = $('theme-toggle');
  if (themeBtn) {
    themeBtn.onclick = () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      applyTheme(next, { persist: true, onPersist: onThemePersist });
    };
  }

  document.querySelectorAll('[data-set-lang]').forEach(btn => {
    btn.onclick = () => {
      const next = btn.dataset.setLang === 'en' ? 'en' : 'th';
      try { localStorage.setItem('tools-hub-lang', next); } catch {}
      if (bridge) bridge.setLang(next);
      applyI18n(next);
    };
  });
}
