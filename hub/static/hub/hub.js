'use strict';

(function () {
  const bridge = window.ToolsHubBridge || {
    getTheme: () => 'dark',
    setTheme: (t) => t,
    getLang: () => 'th',
    setLang: (l) => l,
    onChange: () => () => {},
    syncIframe: () => {},
  };

  const HUB_HEADERS = { 'X-Tools-Hub': '1' };
  const TERMINAL_TASK_STATUSES = new Set(['completed', 'failed', 'cancelled']);

  const ICON_GRADIENTS = {
    free_srt: 'linear-gradient(135deg, #f06d57, #c72e52)',
    free_tts: 'linear-gradient(135deg, #2cc6ae, #167b90)',
    image_universal_tools: 'linear-gradient(135deg, #7c66ff, #4327b8)',
  };
  const FALLBACK_GRADIENTS = [
    'linear-gradient(135deg, #7c66ff, #4327b8)',
    'linear-gradient(135deg, #2cc6ae, #167b90)',
    'linear-gradient(135deg, #f59e0b, #d94626)',
    'linear-gradient(135deg, #3b82f6, #1d4ed8)',
  ];

  // ── i18n Dictionary ───────────────────────────────────────────────
  const I18N = {
    th: {
      brand_sub: 'เวิร์กสเปซออฟไลน์บนเครื่อง',
      sec_hub: 'ฮับหลัก',
      sec_tools: 'เครื่องมือ (Keep-Alive)',
      nav_overview: 'ภาพรวม',
      nav_updates: 'ปลั๊กอิน & อัปเดต',
      nav_settings: 'ตั้งค่า & พื้นที่เก็บ',
      badge_ready: 'พร้อม',
      badge_restart_short: 'รีสตาร์ต',
      btn_restart: 'รีสตาร์ต',
      btn_restart_now: 'รีสตาร์ตตอนนี้',
      btn_quit: 'ปิด Hub',
      btn_new_tab: 'เปิดแท็บใหม่ ↗',
      btn_reload_tool: 'โหลดใหม่ ↻',
      btn_open: 'เปิดใช้งาน',
      btn_open_task: 'เปิดดู',
      btn_cancel: 'ยกเลิก',
      btn_refresh: 'รีเฟรช',
      btn_copy: 'คัดลอก',
      btn_clear_search: 'ล้างการค้นหา',
      btn_install_zip: 'ติดตั้งปลั๊กอิน',
      btn_uninstall: 'ถอนการติดตั้ง',
      btn_prune_outputs: 'ล้างไฟล์เก่า (>24 ชม.)',
      btn_prune_plugin: 'ล้างแคช',
      banner_restart_pill: '⚠ ต้องรีสตาร์ต Hub',
      hub_title: 'เครื่องมือทั้งหมดของคุณ',
      hub_desc: 'เปิดใช้งานหลายเครื่องมือพร้อมกันได้โดยไม่เสียสถานะงานเดิม — แถบงานเบื้องหลังด้านล่างจะติดตามทุกงานให้ตลอดเวลา',
      search_placeholder: 'ค้นหาชื่อ, คำอธิบาย, แท็ก...',
      installed_tools: 'เครื่องมือที่ติดตั้งแล้ว',
      empty_install_title: 'ยังไม่ได้ติดตั้งปลั๊กอิน',
      empty_install_desc: 'เพิ่มเครื่องมือแรกของคุณได้ทันทีด้วยการอัปโหลดไฟล์ปลั๊กอิน .zip ในหน้าปลั๊กอิน & อัปเดต',
      empty_install_cta: 'ไปหน้าติดตั้งปลั๊กอิน →',
      empty_search_title: 'ไม่พบเครื่องมือที่ตรงกับการค้นหา',
      empty_search_desc: 'ลองใช้คำค้นอื่น หรือล้างช่องค้นหาเพื่อดูเครื่องมือทั้งหมด',
      upd_title: 'ติดตั้ง & อัปเดตปลั๊กอิน',
      upd_desc: 'อัปเกรดปลั๊กอินบน Windows ได้อย่างปลอดภัยด้วยระบบ Staged Install (.pending) แม้ไฟล์ DLL จะถูกใช้งานอยู่',
      restart_req_title: 'ต้องรีสตาร์ต Tools Hub เพื่อใช้การเปลี่ยนแปลงปลั๊กอิน',
      restart_req_sub: 'มีการติดตั้ง อัปเดต หรือถอนการติดตั้งปลั๊กอินรออยู่',
      restart_req_manual: 'กรุณาปิดและเปิด Tools Hub ใหม่ด้วยตนเอง (ไม่ได้รันผ่านตัวเปิดโปรแกรม)',
      install_card_title: 'ติดตั้งจากไฟล์ .ZIP',
      install_card_tag: 'สูงสุด 2 GB • Staged Windows Swap',
      install_card_desc: 'เลือกไฟล์ปลั๊กอิน (toolshub-plugin-….zip) ระบบจะอัปโหลด ตรวจสอบ manifest และติดตั้งอย่างปลอดภัย',
      manage_plugins_title: 'ปลั๊กอินที่ติดตั้งไว้',
      set_title: 'ตั้งค่า & พื้นที่จัดเก็บ',
      set_desc: 'จัดการพื้นที่โมเดล ไฟล์ชั่วคราว ดู Log และควบคุมการทำงานของ Tools Hub',
      storage_card_title: 'พื้นที่จัดเก็บแยกตามปลั๊กอิน',
      lifecycle_card_title: 'การควบคุมเซิร์ฟเวอร์ Tools Hub',
      lifecycle_row_title: 'รีสตาร์ตหรือปิดการทำงานของเซิร์ฟเวอร์',
      lifecycle_note_ready: 'เซิร์ฟเวอร์ทำงานผ่าน Launcher พร้อมรีสตาร์ตและปิดโปรแกรมอย่างปลอดภัย',
      lifecycle_note_no_launcher: 'โหมดพัฒนา (ไม่ได้เปิดผ่าน Launcher) — ปุ่มรีสตาร์ต/ปิดถูกปิดใช้งาน',
      lifecycle_note_loading: 'กำลังตรวจสอบสถานะเซิร์ฟเวอร์…',
      logs_card_title: 'บันทึกการทำงาน (Hub Logs)',
      btn_licenses: 'ลิขสิทธิ์',
      licenses_card_title: 'ลิขสิทธิ์และประกาศบุคคลที่สาม',
      licenses_loading: 'กำลังโหลดข้อมูลลิขสิทธิ์…',
      licenses_empty: 'ไม่พบประกาศลิขสิทธิ์บุคคลที่สามจากปลั๊กอินที่ติดตั้ง',
      licenses_files_label: 'ไฟล์ข้อความลิขสิทธิ์ฉบับเต็ม',
      licenses_file_loading: 'กำลังโหลดไฟล์ลิขสิทธิ์…',
      licenses_file_error: 'ไม่สามารถโหลดไฟล์ลิขสิทธิ์ได้',
      licenses_count: '{count} ปลั๊กอิน',
      tag_ready: 'พร้อมใช้',
      tag_failed: 'โหลดไม่สำเร็จ',
      tag_bundled: 'ติดมากับระบบ',
      tag_external: 'ปลั๊กอินเสริม',
      rail_empty: 'ยังไม่มีเครื่องมือที่พร้อมใช้',
      choose_zip_first: 'กรุณาเลือกไฟล์ปลั๊กอิน .zip ก่อน',
      uploading_zip: 'กำลังอัปโหลด…',
      extracting_zip: 'กำลังตรวจสอบและแตกไฟล์…',
      install_ok: 'ติดตั้ง {name} v{version} สำเร็จ — รีสตาร์ต Tools Hub เพื่อเริ่มใช้งาน',
      install_ok_staged: 'เตรียมอัปเกรด {name} v{version} แบบ Staged แล้ว — รีสตาร์ต Tools Hub เพื่อสลับไฟล์อย่างปลอดภัย',
      uninstall_confirm_title: 'ถอนการติดตั้งปลั๊กอิน?',
      uninstall_confirm_body: 'ต้องการถอนการติดตั้ง "{name}" หรือไม่? ปลั๊กอินจะถูกลบเมื่อรีสตาร์ต Tools Hub (ข้อมูลและโมเดลในเครื่องจะไม่ถูกลบ)',
      uninstall_ok: 'ถอนการติดตั้ง {name} แล้ว — รีสตาร์ต Tools Hub เพื่อนำออก',
      restart_confirm_title: 'รีสตาร์ต Tools Hub ตอนนี้?',
      restart_confirm_body: 'งานที่ยังไม่ได้บันทึกในแท็บเครื่องมือที่เปิดอยู่อาจหายไป ต้องการรีสตาร์ตตอนนี้หรือไม่?',
      restarting_toast: 'กำลังรีสตาร์ต Tools Hub…',
      restart_timeout: 'Tools Hub ไม่ตอบสนองหลังรีสตาร์ต กรุณาเปิดใหม่จาก ToolsHub.exe',
      quit_confirm_title: 'ปิด Tools Hub?',
      quit_confirm_body: 'เซิร์ฟเวอร์และเครื่องมือทั้งหมดที่เปิดอยู่จะหยุดทำงาน ต้องการปิดตอนนี้หรือไม่?',
      force_quit_title: 'มีงานกำลังทำงานอยู่ — บังคับปิดหรือไม่?',
      force_quit_confirm: 'บังคับปิดทันที',
      shutdown_done: 'ปิด Tools Hub เรียบร้อยแล้ว คุณสามารถปิดแท็บนี้ได้',
      prune_confirm_title: 'ล้างไฟล์เก่าเกิน 24 ชั่วโมง?',
      prune_confirm_body: 'ลบไฟล์เก่าในโฟลเดอร์ outputs และ uploads (ไม่ลบโมเดล AI และข้ามปลั๊กอินที่กำลังทำงานอยู่)',
      prune_done: 'ลบแล้ว {files} ไฟล์ (คืนพื้นที่ {size})',
      prune_none: 'ไม่พบไฟล์เก่าเกิน 24 ชั่วโมงที่ต้องลบ',
      prune_skipped: ' (ข้ามปลั๊กอินที่กำลังทำงาน: {plugins})',
      logs_empty: 'ยังไม่มีไฟล์บันทึก ({file})',
      logs_copied: 'คัดลอกบันทึกการทำงานแล้ว',
      cancel_sent: 'ส่งคำสั่งยกเลิกงานแล้ว',
      cancelling: 'กำลังยกเลิก…',
      running: 'กำลังทำงาน',
      eta_prefix: 'เหลือ ~',
      online: 'ออนไลน์',
      offline: 'ออฟไลน์',
      server_offline_banner: 'การเชื่อมต่อกับเซิร์ฟเวอร์ขาดหาย',
    },
    en: {
      brand_sub: 'Local-first workspace',
      sec_hub: 'Hub',
      sec_tools: 'Open Tools (Keep-Alive)',
      nav_overview: 'Overview',
      nav_updates: 'Plugins & Updates',
      nav_settings: 'Settings & Storage',
      badge_ready: 'Ready',
      badge_restart_short: 'Restart',
      btn_restart: 'Restart',
      btn_restart_now: 'Restart now',
      btn_quit: 'Quit Hub',
      btn_new_tab: 'Open in new tab ↗',
      btn_reload_tool: 'Reload ↻',
      btn_open: 'Open',
      btn_open_task: 'Open',
      btn_cancel: 'Cancel',
      btn_refresh: 'Refresh',
      btn_copy: 'Copy',
      btn_clear_search: 'Clear search',
      btn_install_zip: 'Install plugin',
      btn_uninstall: 'Uninstall',
      btn_prune_outputs: 'Prune old outputs (>24h)',
      btn_prune_plugin: 'Prune',
      banner_restart_pill: '⚠ Restart required',
      hub_title: 'Your Local Tools',
      hub_desc: 'Switch between tools instantaneously without losing running jobs or unsaved edits — the background bar tracks active work.',
      search_placeholder: 'Search name, description, tags...',
      installed_tools: 'Installed Plugins',
      empty_install_title: 'No plugins installed yet',
      empty_install_desc: 'Add your first tool by uploading a plugin .zip package in Plugins & Updates.',
      empty_install_cta: 'Go to Plugins & Updates →',
      empty_search_title: 'No tools match your search',
      empty_search_desc: 'Try a different keyword or clear the search box to see all plugins.',
      upd_title: 'Install & Update Plugins',
      upd_desc: 'Safe Windows upgrades with staged .pending swaps even when plugin DLLs are loaded.',
      restart_req_title: 'Restart Tools Hub to apply plugin changes',
      restart_req_sub: 'A plugin install, update, or uninstall is pending restart.',
      restart_req_manual: 'Close and reopen Tools Hub manually (not started via desktop launcher).',
      install_card_title: 'Install from .ZIP',
      install_card_tag: 'Up to 2 GB • Staged Windows Swap',
      install_card_desc: 'Choose a plugin archive (toolshub-plugin-….zip). Tools Hub validates the manifest and installs safely.',
      manage_plugins_title: 'Installed Plugins',
      set_title: 'Settings & Storage',
      set_desc: 'Inspect model and output disk usage, prune old files, read Hub logs, and control the server.',
      storage_card_title: 'Per-Plugin Disk Usage',
      lifecycle_card_title: 'Tools Hub Server Lifecycle',
      lifecycle_row_title: 'Restart or shut down the Hub server',
      lifecycle_note_ready: 'Running under launcher — safe Restart and Quit are available.',
      lifecycle_note_no_launcher: 'Development mode (not started by launcher) — Restart/Quit disabled.',
      lifecycle_note_loading: 'Checking server status…',
      logs_card_title: 'Live Hub Logs',
      btn_licenses: 'Licenses',
      licenses_card_title: 'Third-Party Licenses',
      licenses_loading: 'Loading third-party licenses…',
      licenses_empty: 'No third-party license notices found in installed plugins.',
      licenses_files_label: 'Full license texts',
      licenses_file_loading: 'Loading license file…',
      licenses_file_error: 'Could not load license file',
      licenses_count: '{count} plugins',
      tag_ready: 'Ready',
      tag_failed: 'Failed',
      tag_bundled: 'Bundled',
      tag_external: 'External',
      rail_empty: 'No loaded tools yet',
      choose_zip_first: 'Choose a plugin .zip file first.',
      uploading_zip: 'Uploading…',
      extracting_zip: 'Validating & extracting…',
      install_ok: 'Installed {name} v{version}. Restart Tools Hub to load it.',
      install_ok_staged: 'Staged upgrade for {name} v{version}. Restart Tools Hub to swap files safely.',
      uninstall_confirm_title: 'Uninstall plugin?',
      uninstall_confirm_body: 'Uninstall "{name}"? It will be removed on the next Tools Hub restart. Your saved data and models remain untouched.',
      uninstall_ok: 'Uninstalled {name}. Restart Tools Hub to finish removal.',
      restart_confirm_title: 'Restart Tools Hub now?',
      restart_confirm_body: 'Unsaved work in open tool tabs may be lost. Continue restarting now?',
      restarting_toast: 'Restarting Tools Hub…',
      restart_timeout: 'Tools Hub did not come back. Start it again from ToolsHub.exe.',
      quit_confirm_title: 'Quit Tools Hub?',
      quit_confirm_body: 'The local server and all open tools will stop. Quit now?',
      force_quit_title: 'Active tasks are running — force quit?',
      force_quit_confirm: 'Force quit',
      shutdown_done: 'Tools Hub has shut down. You can close this tab.',
      prune_confirm_title: 'Prune files older than 24 hours?',
      prune_confirm_body: 'Removes old files in outputs/ and uploads/. AI models are never deleted and busy plugins are skipped.',
      prune_done: 'Deleted {files} files (freed {size})',
      prune_none: 'No files older than 24 hours to prune.',
      prune_skipped: ' (skipped busy plugins: {plugins})',
      logs_empty: 'Log file does not exist yet ({file})',
      logs_copied: 'Logs copied to clipboard',
      cancel_sent: 'Cancellation requested',
      cancelling: 'Cancelling…',
      running: 'Running',
      eta_prefix: 'ETA ~',
      online: 'Online',
      offline: 'Offline',
      server_offline_banner: 'Connection to Tools Hub server lost',
    },
  };

  function t(key, vars) {
    const lang = bridge.getLang();
    const dict = I18N[lang] || I18N.en;
    let str = dict[key] || I18N.en[key] || key;
    if (vars) {
      Object.keys(vars).forEach((k) => {
        str = str.replace(new RegExp(`\\{${k}\\}`, 'g'), String(vars[k]));
      });
    }
    return str;
  }

  // ── State ─────────────────────────────────────────────────────────
  const state = {
    view: 'hub-overview',
    plugins: [],
    mountedFrames: new Map(), // plugin_id -> { pane, iframe }
    activeTasks: new Map(),   // `${plugin_id}:${task_id}` -> task
    health: {
      instance_id: null,
      restart_required: false,
      can_restart: false,
      can_shutdown: false,
    },
    sse: null,
    pollTimer: null,
    storageLoaded: false,
    logsLoaded: false,
    licensesLoaded: false,
    licensesData: [],
    licenseFileCache: new Map(),
    openLicenseFiles: new Set(),
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return '—';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let value = Math.max(0, Number(bytes));
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    return `${value >= 10 || idx === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[idx]}`;
  }

  function formatEta(seconds) {
    if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '';
    const s = Math.max(0, Math.round(seconds));
    const mins = Math.floor(s / 60);
    const rem = s % 60;
    if (mins >= 60) {
      const hrs = Math.floor(mins / 60);
      return `${hrs}h ${mins % 60}m`;
    }
    return `${String(mins).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function pluginGradient(pluginId) {
    if (ICON_GRADIENTS[pluginId]) return ICON_GRADIENTS[pluginId];
    let hash = 0;
    for (let i = 0; i < (pluginId || '').length; i += 1) {
      hash = (hash * 31 + pluginId.charCodeAt(i)) | 0;
    }
    return FALLBACK_GRADIENTS[Math.abs(hash) % FALLBACK_GRADIENTS.length];
  }

  function pluginShortCode(plugin) {
    if (plugin.id === 'free_srt') return 'SRT';
    const words = String(plugin.name || plugin.id || '?').trim().split(/\s+/);
    if (words.length >= 2) {
      return words.map((w) => w[0]).join('').toUpperCase().slice(0, 3);
    }
    return words[0].toUpperCase().slice(0, 3);
  }

  function findPlugin(pluginId) {
    return state.plugins.find((p) => p.id === pluginId) || null;
  }

  // ── Toast ─────────────────────────────────────────────────────────
  let toastTimer = null;
  function showToast(message, kind) {
    const toast = $('toast');
    const dot = $('toast-dot');
    $('toast-message').textContent = message;
    dot.className = 'toast-dot' + (kind === 'error' ? ' error' : kind === 'warn' ? ' warn' : '');
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), 3200);
  }

  // ── Non-blocking Confirm Modal ────────────────────────────────────
  let activeModalResolve = null;

  function showConfirmModal({ title, body, confirmLabel, cancelLabel, danger = false }) {
    return new Promise((resolve) => {
      if (activeModalResolve) {
        activeModalResolve(false);
        activeModalResolve = null;
      }
      activeModalResolve = resolve;
      $('modal-title').textContent = title;
      $('modal-body').textContent = body;
      const cancelBtn = $('modal-cancel');
      const confirmBtn = $('modal-confirm');
      cancelBtn.textContent = cancelLabel || t('btn_cancel');
      confirmBtn.textContent = confirmLabel || t('btn_open');
      confirmBtn.className = danger ? 'btn btn-danger' : 'btn btn-accent';
      $('confirm-modal').hidden = false;
      confirmBtn.focus();
    });
  }

  function closeConfirmModal(accepted) {
    $('confirm-modal').hidden = true;
    if (activeModalResolve) {
      const resolve = activeModalResolve;
      activeModalResolve = null;
      resolve(Boolean(accepted));
    }
  }

  $('modal-cancel').addEventListener('click', () => closeConfirmModal(false));
  $('modal-confirm').addEventListener('click', () => closeConfirmModal(true));
  $('confirm-modal').addEventListener('click', (event) => {
    if (event.target === $('confirm-modal')) closeConfirmModal(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('confirm-modal').hidden) {
      closeConfirmModal(false);
    }
  });

  // ── Mobile Rail Drawer ────────────────────────────────────────────
  function setMobileRailOpen(open) {
    $('rail').classList.toggle('open', open);
    $('rail-backdrop').hidden = !open;
    $('btn-mobile-menu').setAttribute('aria-expanded', String(open));
  }

  $('btn-mobile-menu').addEventListener('click', () => {
    setMobileRailOpen(!$('rail').classList.contains('open'));
  });
  $('rail-backdrop').addEventListener('click', () => setMobileRailOpen(false));

  // ── Theme & Locale Sync ───────────────────────────────────────────
  function applyI18n() {
    document.querySelectorAll('[data-i18n]').forEach((node) => {
      node.textContent = t(node.dataset.i18n);
    });
    document.querySelectorAll('[data-i18n-placeholder]').forEach((node) => {
      node.placeholder = t(node.dataset.i18nPlaceholder);
    });
    document.querySelectorAll('[data-i18n-title]').forEach((node) => {
      node.title = t(node.dataset.i18nTitle);
    });
    updateCrumb();
    updateHealthUI();
    renderOverviewPlugins();
    renderRailTools();
    renderManagePlugins();
    renderGlobalTaskBar();
    if (state.licensesLoaded) renderLicenses();
  }

  function syncThemeLangControls() {
    const theme = bridge.getTheme();
    const lang = bridge.getLang();
    document.querySelectorAll('[data-set-theme]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.setTheme === theme);
      btn.setAttribute('aria-pressed', String(btn.dataset.setTheme === theme));
    });
    document.querySelectorAll('[data-set-lang]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.setLang === lang);
      btn.setAttribute('aria-pressed', String(btn.dataset.setLang === lang));
    });
  }

  function broadcastToAllIframes() {
    state.mountedFrames.forEach(({ iframe }) => {
      bridge.syncIframe(iframe);
    });
  }

  document.querySelectorAll('[data-set-theme]').forEach((btn) => {
    btn.addEventListener('click', () => {
      bridge.setTheme(btn.dataset.setTheme);
    });
  });

  document.querySelectorAll('[data-set-lang]').forEach((btn) => {
    btn.addEventListener('click', () => {
      bridge.setLang(btn.dataset.setLang);
    });
  });

  bridge.onChange(() => {
    syncThemeLangControls();
    applyI18n();
    broadcastToAllIframes();
  });

  // ── Keep-Alive Workspace Switching ────────────────────────────────
  function updateCrumb() {
    const crumb = $('topbar-crumb');
    const pluginActions = $('topbar-plugin-actions');
    if (state.view === 'hub-overview') {
      crumb.textContent = t('nav_overview');
      pluginActions.hidden = true;
    } else if (state.view === 'hub-updates') {
      crumb.textContent = t('nav_updates');
      pluginActions.hidden = true;
    } else if (state.view === 'hub-settings') {
      crumb.textContent = t('nav_settings');
      pluginActions.hidden = true;
    } else if (state.view.startsWith('tool-')) {
      const pid = state.view.slice(5);
      const plugin = findPlugin(pid);
      crumb.textContent = plugin ? plugin.name : pid;
      if (plugin && plugin.loaded) {
        $('topbar-open-new-tab').href = `${plugin.url_prefix}/`;
        pluginActions.hidden = false;
      } else {
        pluginActions.hidden = true;
      }
    }
  }

  function ensurePluginFrame(plugin) {
    if (state.mountedFrames.has(plugin.id)) {
      return state.mountedFrames.get(plugin.id);
    }
    const pane = el('section', 'view-pane no-pad plugin-frame-pane');
    pane.id = `view-tool-${plugin.id}`;
    pane.dataset.pluginId = plugin.id;
    pane.hidden = true;

    const iframe = document.createElement('iframe');
    iframe.className = 'plugin-iframe';
    iframe.src = `${plugin.url_prefix}/`;
    iframe.title = plugin.name;
    iframe.addEventListener('load', () => {
      bridge.syncIframe(iframe);
    });

    pane.appendChild(iframe);
    $('view-host').appendChild(pane);
    const entry = { pane, iframe };
    state.mountedFrames.set(plugin.id, entry);
    renderRailTools();
    return entry;
  }

  function switchView(viewId) {
    if (viewId.startsWith('tool-')) {
      const pid = viewId.slice(5);
      const plugin = findPlugin(pid);
      if (!plugin || !plugin.loaded) {
        showToast(plugin && plugin.error ? plugin.error : 'Plugin is not loaded', 'error');
        return;
      }
      ensurePluginFrame(plugin);
    }

    state.view = viewId;
    document.querySelectorAll('#view-host > .view-pane').forEach((pane) => {
      pane.hidden = pane.id !== `view-${viewId}`;
    });
    document.querySelectorAll('.rail .nav-btn[data-view]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.view === viewId);
    });

    updateCrumb();
    setMobileRailOpen(false);

    if (viewId === 'hub-settings') {
      if (!state.storageLoaded) fetchStorage();
      if (!state.logsLoaded) fetchLogs();
      if (!state.licensesLoaded) fetchLicenses();
    } else if (viewId === 'hub-updates') {
      fetchHealth();
    }
  }

  document.querySelectorAll('.rail .nav-btn[data-view]').forEach((btn) => {
    btn.addEventListener('click', () => switchView(btn.dataset.view));
  });

  $('topbar-reload-plugin').addEventListener('click', () => {
    if (!state.view.startsWith('tool-')) return;
    const pid = state.view.slice(5);
    const entry = state.mountedFrames.get(pid);
    if (entry && entry.iframe) {
      entry.iframe.src = entry.iframe.src;
    }
  });

  $('topbar-restart-pill').addEventListener('click', () => switchView('hub-updates'));
  $('btn-empty-go-install').addEventListener('click', () => switchView('hub-updates'));
  $('btn-rail-licenses').addEventListener('click', () => {
    switchView('hub-settings');
    requestAnimationFrame(() => {
      const card = $('hub-licenses-card');
      if (card && typeof card.scrollIntoView === 'function') {
        card.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
  });
  $('btn-clear-search').addEventListener('click', () => {
    $('hub-search').value = '';
    applySearchFilter();
    $('hub-search').focus();
  });

  // ── Render Left Rail Tools ────────────────────────────────────────
  function getPluginActiveTask(pluginId) {
    let found = null;
    state.activeTasks.forEach((task) => {
      if (task.plugin_id === pluginId && !found) {
        found = task;
      }
    });
    return found;
  }

  function renderRailTools() {
    const list = $('rail-tools-list');
    list.replaceChildren();
    const loadedPlugins = state.plugins.filter((p) => p.loaded);
    if (!loadedPlugins.length) {
      list.appendChild(el('div', 'rail-empty-hint', t('rail_empty')));
      return;
    }

    loadedPlugins.forEach((plugin) => {
      const row = el('div', 'rail-tool-row');
      const viewId = `tool-${plugin.id}`;
      const btn = el('button', 'nav-btn' + (state.view === viewId ? ' active' : ''));
      btn.type = 'button';
      btn.dataset.view = viewId;
      btn.title = plugin.name;

      const indicator = el('span', 'nav-indicator');
      indicator.setAttribute('aria-hidden', 'true');

      const badge = el('span', 'tool-badge-icon', pluginShortCode(plugin));
      badge.style.background = pluginGradient(plugin.id);
      badge.setAttribute('aria-hidden', 'true');

      const label = el('span', 'nav-btn-label', plugin.name);
      btn.append(indicator, badge, label);

      const activeTask = getPluginActiveTask(plugin.id);
      if (activeTask) {
        const pct = activeTask.progress !== null && activeTask.progress !== undefined
          ? `${Math.round(activeTask.progress)}%`
          : '…';
        btn.appendChild(el('span', 'nav-pill busy', pct));
      } else if (state.mountedFrames.has(plugin.id)) {
        btn.appendChild(el('span', 'nav-pill live', t('badge_ready')));
      }

      btn.addEventListener('click', () => switchView(viewId));

      const ext = el('a', 'rail-ext-link', '↗');
      ext.href = `${plugin.url_prefix}/`;
      ext.target = '_blank';
      ext.rel = 'noopener noreferrer';
      ext.title = `${t('btn_new_tab')} (${plugin.name})`;
      ext.setAttribute('aria-label', `${plugin.name} — ${t('btn_new_tab')}`);

      row.append(btn, ext);
      list.appendChild(row);
    });
  }

  // ── Render Overview Plugins + Full-Text Search ────────────────────
  function buildSearchHaystack(plugin) {
    const tags = [
      plugin.id,
      plugin.name,
      plugin.description,
      `v${plugin.version}`,
      plugin.url_prefix,
      plugin.bundled ? 'bundled built-in' : 'external installed',
      plugin.loaded ? 'ready loaded installed' : 'failed error',
      plugin.error || '',
    ];
    return tags.join(' ').toLowerCase();
  }

  function applySearchFilter() {
    const query = $('hub-search').value.trim().toLowerCase();
    const cards = [...$('hub-tool-grid').querySelectorAll('.tool-card')];
    if (!state.plugins.length) {
      $('empty-no-plugins').hidden = false;
      $('empty-no-match').hidden = true;
      return;
    }
    $('empty-no-plugins').hidden = true;
    let visible = 0;
    cards.forEach((card) => {
      const match = !query || (card.dataset.search || '').includes(query);
      card.hidden = !match;
      if (match) visible += 1;
    });
    $('empty-no-match').hidden = visible > 0;
  }

  $('hub-search').addEventListener('input', applySearchFilter);

  function renderOverviewPlugins() {
    const grid = $('hub-tool-grid');
    grid.replaceChildren();
    $('nav-plugins-count').textContent = String(state.plugins.length);

    if (!state.plugins.length) {
      $('overview-meta').textContent = '0 plugins';
      applySearchFilter();
      return;
    }

    const loadedCount = state.plugins.filter((p) => p.loaded).length;
    const failedCount = state.plugins.filter((p) => p.error).length;
    $('overview-meta').textContent =
      `${state.plugins.length} plugins · ${loadedCount} ${t('tag_ready')}` +
      (failedCount ? ` · ${failedCount} ${t('tag_failed')}` : '');

    state.plugins.forEach((plugin) => {
      const card = el('article', 'tool-card');
      card.dataset.search = buildSearchHaystack(plugin);

      const top = el('div', 'tool-card-top');
      const icon = el('div', 'tool-card-icon', pluginShortCode(plugin));
      icon.style.background = pluginGradient(plugin.id);
      icon.setAttribute('aria-hidden', 'true');

      const copy = el('div', 'tool-card-copy');
      copy.append(
        el('div', 'tool-card-name', plugin.name),
        el('div', 'tool-card-desc', plugin.description || plugin.id)
      );
      top.append(icon, copy);

      const tags = el('div', 'tag-row');
      if (plugin.loaded) {
        tags.appendChild(el('span', 'tag ok', `v${plugin.version} • ${t('tag_ready')}`));
      } else if (plugin.error) {
        tags.appendChild(el('span', 'tag danger', `v${plugin.version} • ${t('tag_failed')}`));
      } else {
        tags.appendChild(el('span', 'tag', `v${plugin.version}`));
      }
      tags.appendChild(el('span', 'tag', plugin.bundled ? t('tag_bundled') : t('tag_external')));

      card.append(top, tags);

      if (plugin.error) {
        const details = el('details', 'tool-error');
        details.append(
          el('summary', '', plugin.error),
          el('pre', '', plugin.error_detail || plugin.error)
        );
        card.appendChild(details);
      }

      const foot = el('div', 'tool-card-foot');
      foot.appendChild(el('span', 'tool-card-prefix', `${plugin.url_prefix}/`));

      const actions = el('div', 'tool-card-actions');
      if (plugin.loaded) {
        const newTab = el('a', 'btn btn-ghost btn-sm', '↗');
        newTab.href = `${plugin.url_prefix}/`;
        newTab.target = '_blank';
        newTab.rel = 'noopener noreferrer';
        newTab.title = t('btn_new_tab');
        newTab.setAttribute('aria-label', `${plugin.name} — ${t('btn_new_tab')}`);

        const openBtn = el('button', 'btn btn-accent btn-sm', t('btn_open'));
        openBtn.type = 'button';
        openBtn.addEventListener('click', () => switchView(`tool-${plugin.id}`));

        actions.append(newTab, openBtn);
      } else {
        const errBtn = el('button', 'btn btn-ghost btn-sm', t('tag_failed'));
        errBtn.type = 'button';
        errBtn.disabled = true;
        actions.append(errBtn);
      }

      foot.appendChild(actions);
      card.appendChild(foot);
      grid.appendChild(card);
    });

    applySearchFilter();
  }

  // ── Render Manage Plugins (Plugins & Updates View) ────────────────
  function renderManagePlugins() {
    const list = $('manage-plugins-list');
    list.replaceChildren();
    $('manage-plugins-count').textContent = `${state.plugins.length} plugins`;

    if (!state.plugins.length) {
      list.appendChild(el('p', 'muted-copy', t('empty_install_title')));
      return;
    }

    state.plugins.forEach((plugin) => {
      const row = el('div', 'storage-row');

      const main = el('div', 'storage-row-main');
      const icon = el('span', 'tool-badge-icon', pluginShortCode(plugin));
      icon.style.background = pluginGradient(plugin.id);
      icon.setAttribute('aria-hidden', 'true');

      const copy = el('div');
      copy.append(
        el('strong', '', `${plugin.name} (v${plugin.version})`),
        el('small', '', `${plugin.id} • ${plugin.url_prefix}/`)
      );
      main.append(icon, copy);

      const actions = el('div', 'row-actions');
      actions.appendChild(
        el('span', plugin.loaded ? 'tag ok' : 'tag danger', plugin.loaded ? t('tag_ready') : t('tag_failed'))
      );

      if (plugin.loaded) {
        const ext = el('a', 'btn btn-ghost btn-sm', t('btn_new_tab'));
        ext.href = `${plugin.url_prefix}/`;
        ext.target = '_blank';
        ext.rel = 'noopener noreferrer';
        actions.appendChild(ext);
      }

      if (plugin.bundled) {
        actions.appendChild(el('span', 'tag', t('tag_bundled')));
      } else {
        const uninstallBtn = el('button', 'btn btn-danger-soft btn-sm', t('btn_uninstall'));
        uninstallBtn.type = 'button';
        uninstallBtn.addEventListener('click', () => handleUninstallPlugin(plugin, uninstallBtn));
        actions.appendChild(uninstallBtn);
      }

      row.append(main, actions);
      list.appendChild(row);
    });
  }

  async function handleUninstallPlugin(plugin, button) {
    const ok = await showConfirmModal({
      title: t('uninstall_confirm_title'),
      body: t('uninstall_confirm_body', { name: plugin.name }),
      confirmLabel: t('btn_uninstall'),
      danger: true,
    });
    if (!ok) return;

    button.disabled = true;
    try {
      const response = await fetch(`/api/hub/plugins/${encodeURIComponent(plugin.id)}`, {
        method: 'DELETE',
        headers: HUB_HEADERS,
      });
      const result = await response.json().catch(() => ({ error: `HTTP ${response.status}` }));
      if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);

      state.health.restart_required = true;
      updateHealthUI();
      const msg = t('uninstall_ok', { name: plugin.name });
      $('install-status').className = 'status-line success';
      $('install-status').textContent = msg;
      showToast(msg);
      await fetchHealth();
    } catch (error) {
      showToast(error.message, 'error');
      button.disabled = false;
    }
  }

  // ── Plugin .ZIP Installer with XHR Upload Progress ────────────────
  $('install-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const fileInput = $('install-file');
    const file = fileInput.files && fileInput.files[0];
    const statusEl = $('install-status');
    const submitBtn = $('install-submit');
    const progressWrap = $('install-progress-wrap');
    const progressLabel = $('install-progress-label');
    const progressPct = $('install-progress-pct');
    const progressFill = $('install-progress-fill');

    if (!file) {
      statusEl.className = 'status-line error';
      statusEl.textContent = t('choose_zip_first');
      return;
    }

    const formData = new FormData();
    formData.append('package', file);

    submitBtn.disabled = true;
    fileInput.disabled = true;
    statusEl.className = 'status-line';
    statusEl.textContent = '';
    progressWrap.hidden = false;
    progressLabel.textContent = `${t('uploading_zip')} (${file.name})`;
    progressPct.textContent = '0%';
    progressFill.classList.remove('indeterminate');
    progressFill.style.width = '0%';

    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/hub/plugins/install');
    xhr.setRequestHeader('X-Tools-Hub', '1');

    xhr.upload.addEventListener('progress', (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.min(100, Math.round((e.loaded / e.total) * 100));
      progressPct.textContent = `${pct}%`;
      progressFill.style.width = `${pct}%`;
      if (pct >= 100) {
        progressLabel.textContent = t('extracting_zip');
        progressFill.classList.add('indeterminate');
      }
    });

    const finish = () => {
      submitBtn.disabled = false;
      fileInput.disabled = false;
      progressFill.classList.remove('indeterminate');
    };

    xhr.addEventListener('load', () => {
      finish();
      let result = {};
      try {
        result = JSON.parse(xhr.responseText || '{}');
      } catch (_) {
        result = { error: `Install failed (HTTP ${xhr.status})` };
      }

      if (xhr.status >= 200 && xhr.status < 300) {
        progressPct.textContent = '100%';
        progressFill.style.width = '100%';
        const key = result.staged ? 'install_ok_staged' : 'install_ok';
        const msg = t(key, { name: result.name || result.id, version: result.version || '' });
        statusEl.className = 'status-line success';
        statusEl.textContent = msg;
        $('install-form').reset();
        state.health.restart_required = true;
        updateHealthUI();
        showToast(msg);
        fetchHealth();
      } else {
        progressWrap.hidden = true;
        const errMsg = result.error || `Install failed (HTTP ${xhr.status})`;
        statusEl.className = 'status-line error';
        statusEl.textContent = errMsg;
        showToast(errMsg, 'error');
      }
    });

    xhr.addEventListener('error', () => {
      finish();
      progressWrap.hidden = true;
      const errMsg = 'Network error while uploading plugin ZIP';
      statusEl.className = 'status-line error';
      statusEl.textContent = errMsg;
      showToast(errMsg, 'error');
    });

    xhr.send(formData);
  });

  // ── Global Background Task Bar & SSE ──────────────────────────────
  function upsertTask(task) {
    if (!task || !task.plugin_id || !task.task_id) return;
    const key = `${task.plugin_id}:${task.task_id}`;
    if (TERMINAL_TASK_STATUSES.has(task.status)) {
      state.activeTasks.delete(key);
    } else {
      state.activeTasks.set(key, task);
    }
  }

  function replaceTasks(tasksList) {
    state.activeTasks.clear();
    (tasksList || []).forEach(upsertTask);
  }

  function renderGlobalTaskBar() {
    const bar = $('global-task-bar');
    const tasks = [...state.activeTasks.values()].sort((a, b) => (a.created_at || 0) - (b.created_at || 0));

    if (!tasks.length) {
      bar.hidden = true;
      return;
    }

    const task = tasks[0];
    const plugin = findPlugin(task.plugin_id);
    const pluginName = plugin ? plugin.name : task.plugin_id;

    bar.hidden = false;
    const icon = $('gtb-icon');
    icon.textContent = plugin ? pluginShortCode(plugin) : task.plugin_id.slice(0, 3).toUpperCase();
    icon.style.background = pluginGradient(task.plugin_id);

    $('gtb-title').textContent = `${pluginName} • ${task.title || t('running')}`;

    const moreBadge = $('gtb-more-badge');
    if (tasks.length > 1) {
      moreBadge.hidden = false;
      moreBadge.textContent = `+${tasks.length - 1}`;
    } else {
      moreBadge.hidden = true;
    }

    const etaStr = formatEta(task.eta_seconds);
    const subParts = [];
    if (task.stage) subParts.push(task.stage);
    if (etaStr) subParts.push(`${t('eta_prefix')}${etaStr}`);
    $('gtb-sub').textContent = subParts.join(' • ');

    $('gtb-stage').textContent = task.status === 'cancelling' ? t('cancelling') : (task.stage || t('running'));

    const fill = $('gtb-fill');
    if (task.progress === null || task.progress === undefined) {
      $('gtb-pct').textContent = '…';
      fill.classList.add('indeterminate');
    } else {
      const pct = Math.max(0, Math.min(100, Math.round(task.progress)));
      $('gtb-pct').textContent = `${pct}%`;
      fill.classList.remove('indeterminate');
      fill.style.width = `${pct}%`;
    }

    const openBtn = $('gtb-open');
    openBtn.disabled = !(plugin && plugin.loaded);
    openBtn.dataset.pluginId = task.plugin_id;

    const cancelBtn = $('gtb-cancel');
    cancelBtn.hidden = !task.cancellable;
    cancelBtn.disabled = task.status === 'cancelling';
    cancelBtn.dataset.pluginId = task.plugin_id;
    cancelBtn.dataset.taskId = task.task_id;
  }

  $('gtb-open').addEventListener('click', (event) => {
    const pid = event.currentTarget.dataset.pluginId;
    if (pid) switchView(`tool-${pid}`);
  });

  $('gtb-cancel').addEventListener('click', async (event) => {
    const btn = event.currentTarget;
    const pid = btn.dataset.pluginId;
    const tid = btn.dataset.taskId;
    if (!pid || !tid) return;
    btn.disabled = true;
    try {
      const resp = await fetch(
        `/api/hub/tasks/${encodeURIComponent(pid)}/${encodeURIComponent(tid)}/cancel`,
        { method: 'POST', headers: HUB_HEADERS }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      showToast(t('cancel_sent'));
    } catch (error) {
      showToast(error.message, 'error');
      btn.disabled = false;
    }
  });

  async function pollTasksOnce() {
    try {
      const resp = await fetch('/api/hub/tasks', { cache: 'no-store' });
      if (!resp.ok) return;
      const data = await resp.json();
      replaceTasks(data.tasks || []);
      renderGlobalTaskBar();
      renderRailTools();
    } catch (_) {
      /* ignore transient poll error */
    }
  }

  function startFallbackPolling() {
    if (state.pollTimer) return;
    pollTasksOnce();
    state.pollTimer = setInterval(pollTasksOnce, 3000);
  }

  function stopFallbackPolling() {
    if (!state.pollTimer) return;
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }

  function connectEvents() {
    if (typeof window.EventSource !== 'function') {
      startFallbackPolling();
      return;
    }
    try {
      const es = new EventSource('/api/hub/events');
      state.sse = es;

      es.addEventListener('open', () => {
        stopFallbackPolling();
      });

      es.addEventListener('snapshot', (event) => {
        try {
          const data = JSON.parse(event.data);
          replaceTasks(data.tasks || []);
          if (typeof data.restart_required === 'boolean') {
            state.health.restart_required = data.restart_required;
            updateHealthUI();
          }
          renderGlobalTaskBar();
          renderRailTools();
        } catch (_) { /* ignore malformed frame */ }
      });

      es.addEventListener('task_update', (event) => {
        try {
          const data = JSON.parse(event.data);
          upsertTask(data.task);
          renderGlobalTaskBar();
          renderRailTools();
        } catch (_) { /* ignore malformed frame */ }
      });

      es.addEventListener('hub_state', (event) => {
        try {
          const data = JSON.parse(event.data);
          if (typeof data.restart_required === 'boolean') {
            state.health.restart_required = data.restart_required;
            updateHealthUI();
          }
        } catch (_) { /* ignore malformed frame */ }
      });

      es.addEventListener('error', () => {
        startFallbackPolling();
      });
    } catch (_) {
      startFallbackPolling();
    }
  }

  // ── Settings & Storage ────────────────────────────────────────────
  async function fetchStorage() {
    const list = $('storage-plugin-list');
    try {
      const resp = await fetch('/api/hub/storage', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.storageLoaded = true;

      $('storage-total-badge').textContent = formatBytes(data.total_bytes);

      const metaParts = [];
      if (data.disk_free_bytes !== null && data.disk_free_bytes !== undefined) {
        metaParts.push(`Free: ${formatBytes(data.disk_free_bytes)} / ${formatBytes(data.disk_total_bytes)}`);
      }
      if (data.runtime_root) {
        metaParts.push(data.runtime_root);
      }
      $('storage-meta').textContent = metaParts.join(' • ');

      list.replaceChildren();
      const entries = data.plugins || [];
      if (!entries.length) {
        list.appendChild(el('p', 'muted-copy', '—'));
        return;
      }

      entries.forEach((item) => {
        const row = el('div', 'storage-row');
        const main = el('div');
        main.appendChild(el('strong', '', `${item.name} — ${formatBytes(item.total_bytes)}`));

        const cats = el('div', 'storage-cats');
        const order = ['models', 'runtimes', 'uploads', 'outputs', 'data'];
        let cleanableBytes = 0;
        order.forEach((cat) => {
          const stat = item.categories && item.categories[cat];
          if (!stat) return;
          if (cat === 'outputs' || cat === 'uploads') cleanableBytes += stat.bytes || 0;
          cats.appendChild(el('span', 'tag', `${cat}: ${formatBytes(stat.bytes)} (${stat.files})`));
        });
        main.appendChild(cats);

        const actions = el('div', 'row-actions');
        if (cleanableBytes > 0) {
          const btn = el('button', 'btn btn-ghost btn-sm', t('btn_prune_plugin'));
          btn.type = 'button';
          btn.addEventListener('click', () => runStorageCleanup(item.id));
          actions.appendChild(btn);
        }

        row.append(main, actions);
        list.appendChild(row);
      });
    } catch (error) {
      list.replaceChildren(el('p', 'status-line error', error.message));
    }
  }

  async function runStorageCleanup(pluginId) {
    const ok = await showConfirmModal({
      title: t('prune_confirm_title'),
      body: t('prune_confirm_body'),
      confirmLabel: t('btn_prune_outputs'),
      danger: true,
    });
    if (!ok) return;

    const statusEl = $('storage-cleanup-status');
    $('btn-prune-storage').disabled = true;
    try {
      const payload = { categories: ['outputs', 'uploads'], max_age_hours: 24 };
      if (pluginId) payload.plugin_id = pluginId;
      const resp = await fetch('/api/hub/storage/cleanup', {
        method: 'POST',
        headers: { ...HUB_HEADERS, 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(result.error || `HTTP ${resp.status}`);

      let msg = result.deleted_files > 0
        ? t('prune_done', { files: result.deleted_files, size: formatBytes(result.freed_bytes) })
        : t('prune_none');
      if (result.skipped_plugins && result.skipped_plugins.length) {
        msg += t('prune_skipped', { plugins: result.skipped_plugins.join(', ') });
      }
      statusEl.className = 'status-line success';
      statusEl.textContent = msg;
      showToast(msg);
      await fetchStorage();
    } catch (error) {
      statusEl.className = 'status-line error';
      statusEl.textContent = error.message;
      showToast(error.message, 'error');
    } finally {
      $('btn-prune-storage').disabled = false;
    }
  }

  $('btn-refresh-storage').addEventListener('click', fetchStorage);
  $('btn-prune-storage').addEventListener('click', () => runStorageCleanup(null));

  // ── Live Logs Viewer ──────────────────────────────────────────────
  async function fetchLogs() {
    const file = $('log-file-select').value || 'hub.log';
    const viewer = $('log-viewer');
    try {
      const resp = await fetch(`/api/hub/logs?file=${encodeURIComponent(file)}&lines=200`, { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.logsLoaded = true;
      if (!data.exists || !(data.lines && data.lines.length)) {
        viewer.textContent = t('logs_empty', { file });
      } else {
        viewer.textContent = data.lines.join('\n');
        viewer.scrollTop = viewer.scrollHeight;
      }
    } catch (error) {
      viewer.textContent = `Error: ${error.message}`;
    }
  }

  $('log-file-select').addEventListener('change', fetchLogs);
  $('btn-refresh-logs').addEventListener('click', fetchLogs);
  $('btn-copy-logs').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('log-viewer').textContent || '');
      showToast(t('logs_copied'));
    } catch (_) {
      showToast('Copy failed', 'error');
    }
  });

  // ── Third-Party Licenses ──────────────────────────────────────────
  function appendInlineMarkdown(parent, text) {
    const tokenRe = /`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+)/g;
    let lastIndex = 0;
    let match;

    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      if (match[1] !== undefined) {
        parent.appendChild(el('code', 'license-md-code', match[1]));
      } else if (match[2] !== undefined && match[3] !== undefined) {
        const link = el('a', 'license-md-link', match[2]);
        link.href = match[3];
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        parent.appendChild(link);
      } else if (match[4] !== undefined) {
        let rawUrl = match[4];
        let trailing = '';
        while (rawUrl.length > 0 && /[.,;:!?]$/.test(rawUrl)) {
          trailing = rawUrl.slice(-1) + trailing;
          rawUrl = rawUrl.slice(0, -1);
        }
        const link = el('a', 'license-md-link', rawUrl);
        link.href = rawUrl;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        parent.appendChild(link);
        if (trailing) {
          parent.appendChild(document.createTextNode(trailing));
        }
      }
      lastIndex = tokenRe.lastIndex;
    }

    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function renderSafeMarkdown(markdown) {
    const fragment = document.createDocumentFragment();
    const lines = String(markdown || '').split(/\r?\n/);
    let paragraphLines = [];
    let currentList = null;

    function flushParagraph() {
      if (!paragraphLines.length) return;
      const p = el('p', 'license-md-p');
      appendInlineMarkdown(p, paragraphLines.join(' '));
      fragment.appendChild(p);
      paragraphLines = [];
    }

    function flushList() {
      if (!currentList) return;
      fragment.appendChild(currentList);
      currentList = null;
    }

    lines.forEach((rawLine) => {
      const trimmed = rawLine.trim();
      if (!trimmed) {
        flushParagraph();
        flushList();
        return;
      }

      const headingMatch = /^(#{1,3})\s+(.*)$/.exec(trimmed);
      if (headingMatch) {
        flushParagraph();
        flushList();
        const level = headingMatch[1].length;
        const tag = level === 1 ? 'h4' : level === 2 ? 'h5' : 'h6';
        const heading = el(tag, `license-md-h${level}`);
        appendInlineMarkdown(heading, headingMatch[2].trim());
        fragment.appendChild(heading);
        return;
      }

      const bulletMatch = /^(\s*)[-*]\s+(.*)$/.exec(rawLine);
      if (bulletMatch) {
        flushParagraph();
        if (!currentList) {
          currentList = el('ul', 'license-md-list');
        }
        const li = el('li', bulletMatch[1].length >= 2 ? 'license-md-subitem' : '');
        appendInlineMarkdown(li, bulletMatch[2].trim());
        currentList.appendChild(li);
        return;
      }

      flushList();
      paragraphLines.push(trimmed);
    });

    flushParagraph();
    flushList();
    return fragment;
  }

  async function toggleLicenseFile(pluginId, filename, pill, panel, pre) {
    const cacheKey = `${pluginId}/${filename}`;
    const isOpen = state.openLicenseFiles.has(cacheKey);
    if (isOpen) {
      state.openLicenseFiles.delete(cacheKey);
      pill.classList.remove('active');
      pill.setAttribute('aria-expanded', 'false');
      panel.hidden = true;
      return;
    }

    state.openLicenseFiles.add(cacheKey);
    pill.classList.add('active');
    pill.setAttribute('aria-expanded', 'true');
    panel.hidden = false;

    if (state.licenseFileCache.has(cacheKey)) {
      pre.textContent = state.licenseFileCache.get(cacheKey);
      return;
    }

    pre.textContent = t('licenses_file_loading');
    try {
      const resp = await fetch(
        `/api/hub/licenses/${encodeURIComponent(pluginId)}/${encodeURIComponent(filename)}`,
        { cache: 'no-store' }
      );
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      const content = typeof data.content === 'string' ? data.content : '';
      state.licenseFileCache.set(cacheKey, content);
      pre.textContent = content;
    } catch (error) {
      pre.textContent = `${t('licenses_file_error')}: ${error.message}`;
    }
  }

  function renderLicenses() {
    const container = $('licenses-list');
    const badge = $('licenses-count-badge');
    if (!container || !badge) return;

    const entries = state.licensesData || [];
    badge.textContent = t('licenses_count', { count: entries.length });
    container.replaceChildren();

    if (!entries.length) {
      container.appendChild(el('p', 'muted-copy', t('licenses_empty')));
      return;
    }

    entries.forEach((item) => {
      const section = el('section', 'license-plugin');

      const head = el('div', 'license-plugin-head');
      const titleGroup = el('div', 'license-plugin-title');
      titleGroup.append(
        el('strong', '', item.name || item.id),
        el('span', 'tag', `v${item.version || '0.0.0'}`)
      );
      head.append(titleGroup, el('small', 'license-plugin-id', item.id));
      section.appendChild(head);

      if (item.notices_markdown) {
        const mdWrap = el('div', 'license-markdown');
        mdWrap.appendChild(renderSafeMarkdown(item.notices_markdown));
        section.appendChild(mdWrap);
      }

      const files = item.license_files || [];
      if (files.length) {
        const filesWrap = el('div', 'license-files-section');
        filesWrap.appendChild(el('div', 'license-files-label', t('licenses_files_label')));

        const pills = el('div', 'license-files-pills');
        const panels = el('div', 'license-files-panels');

        files.forEach((filename) => {
          const cacheKey = `${item.id}/${filename}`;
          const isOpen = state.openLicenseFiles.has(cacheKey);

          const pill = el('button', 'btn btn-ghost btn-sm license-file-pill' + (isOpen ? ' active' : ''), filename);
          pill.type = 'button';
          pill.setAttribute('aria-expanded', String(isOpen));

          const panel = el('div', 'license-file-panel');
          panel.hidden = !isOpen;
          const panelTitle = el('div', 'license-file-panel-title', filename);
          const pre = el('pre', 'license-file-viewer');
          if (isOpen && state.licenseFileCache.has(cacheKey)) {
            pre.textContent = state.licenseFileCache.get(cacheKey);
          }
          panel.append(panelTitle, pre);

          pill.addEventListener('click', () => toggleLicenseFile(item.id, filename, pill, panel, pre));
          pills.appendChild(pill);
          panels.appendChild(panel);
        });

        filesWrap.append(pills, panels);
        section.appendChild(filesWrap);
      }

      container.appendChild(section);
    });
  }

  async function fetchLicenses() {
    const container = $('licenses-list');
    try {
      const resp = await fetch('/api/hub/licenses', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.licensesData = Array.isArray(data.plugins) ? data.plugins : [];
      state.licensesLoaded = true;
      renderLicenses();
    } catch (error) {
      if (container) {
        container.replaceChildren(el('p', 'status-line error', error.message));
      }
    }
  }

  $('btn-refresh-licenses').addEventListener('click', fetchLicenses);

  // ── Health, Restart & Shutdown ────────────────────────────────────
  function updateHealthUI() {
    const { restart_required, can_restart, can_shutdown, instance_id } = state.health;
    const port = window.location.port ? ` :${window.location.port}` : '';
    $('rail-server-label').textContent = `${t('online')}${port}`;
    $('rail-restart-badge').hidden = !restart_required;
    $('topbar-restart-pill').hidden = !restart_required;
    $('restart-banner').hidden = !restart_required;
    $('overview-restart-banner').hidden = !restart_required;

    const hintText = can_restart ? t('restart_req_sub') : t('restart_req_manual');
    $('restart-banner-hint').textContent = hintText;
    $('overview-restart-sub').textContent = hintText;

    ['btn-rail-restart', 'btn-settings-restart', 'btn-banner-restart', 'btn-overview-restart'].forEach((id) => {
      const btn = $(id);
      if (btn) {
        btn.disabled = !can_restart;
        btn.title = can_restart ? '' : t('lifecycle_note_no_launcher');
      }
    });

    ['btn-rail-quit', 'btn-settings-quit'].forEach((id) => {
      const btn = $(id);
      if (btn) {
        btn.disabled = !can_shutdown;
        btn.title = can_shutdown ? '' : t('lifecycle_note_no_launcher');
      }
    });

    $('lifecycle-instance-tag').textContent = instance_id ? `#${instance_id.slice(0, 8)}` : '—';
    $('lifecycle-note').textContent = (can_restart || can_shutdown)
      ? t('lifecycle_note_ready')
      : t('lifecycle_note_no_launcher');
  }

  async function fetchHealth() {
    try {
      const resp = await fetch('/api/hub/health', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      state.health = {
        instance_id: data.instance_id || null,
        restart_required: Boolean(data.restart_required),
        can_restart: Boolean(data.can_restart),
        can_shutdown: Boolean(data.can_shutdown),
      };
      $('rail-status-dot').classList.remove('offline');
      updateHealthUI();
    } catch (_) {
      $('rail-status-dot').classList.add('offline');
      $('rail-server-label').textContent = t('offline');
    }
  }

  async function handleRestart() {
    if (!state.health.can_restart) return;
    const ok = await showConfirmModal({
      title: t('restart_confirm_title'),
      body: t('restart_confirm_body'),
      confirmLabel: t('btn_restart_now'),
      danger: false,
    });
    if (!ok) return;

    try {
      const resp = await fetch('/api/hub/restart', { method: 'POST', headers: HUB_HEADERS });
      const result = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(result.error || `Restart failed (HTTP ${resp.status})`);

      showToast(t('restarting_toast'), 'warn');
      $('install-status').className = 'status-line';
      $('install-status').textContent = t('restarting_toast');

      const oldInstanceId = result.instance_id || state.health.instance_id;
      for (let attempt = 0; attempt < 60; attempt += 1) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        try {
          const healthResp = await fetch('/api/hub/health', { cache: 'no-store' });
          if (healthResp.ok) {
            const health = await healthResp.json();
            if (health.app === 'tools-hub' && health.instance_id !== oldInstanceId) {
              window.location.reload();
              return;
            }
          }
        } catch (_) { /* server is restarting */ }
      }
      throw new Error(t('restart_timeout'));
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  async function handleShutdown(force) {
    if (!state.health.can_shutdown) return;
    if (!force) {
      const ok = await showConfirmModal({
        title: t('quit_confirm_title'),
        body: t('quit_confirm_body'),
        confirmLabel: t('btn_quit'),
        danger: true,
      });
      if (!ok) return;
    }

    try {
      const resp = await fetch('/api/hub/shutdown', {
        method: 'POST',
        headers: { ...HUB_HEADERS, 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: Boolean(force) }),
      });
      const result = await resp.json().catch(() => ({}));
      if (resp.status === 409 && !force) {
        const forceOk = await showConfirmModal({
          title: t('force_quit_title'),
          body: result.error || t('quit_confirm_body'),
          confirmLabel: t('force_quit_confirm'),
          danger: true,
        });
        if (forceOk) return handleShutdown(true);
        return;
      }
      if (!resp.ok) throw new Error(result.error || `Shutdown failed (HTTP ${resp.status})`);

      if (state.sse) state.sse.close();
      stopFallbackPolling();
      $('rail-status-dot').classList.add('offline');
      $('rail-server-label').textContent = t('offline');
      showToast(t('shutdown_done'), 'warn');
    } catch (error) {
      showToast(error.message, 'error');
    }
  }

  ['btn-rail-restart', 'btn-settings-restart', 'btn-banner-restart', 'btn-overview-restart'].forEach((id) => {
    const btn = $(id);
    if (btn) btn.addEventListener('click', handleRestart);
  });

  ['btn-rail-quit', 'btn-settings-quit'].forEach((id) => {
    const btn = $(id);
    if (btn) btn.addEventListener('click', () => handleShutdown(false));
  });

  // ── Fetch Plugins ─────────────────────────────────────────────────
  async function fetchPlugins() {
    try {
      const resp = await fetch('/api/hub/plugins', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.plugins = await resp.json();
      renderOverviewPlugins();
      renderRailTools();
      renderManagePlugins();
      renderGlobalTaskBar();
      updateCrumb();
    } catch (error) {
      console.error('[hub]', error);
      $('overview-meta').textContent = 'Could not load plugins';
      showToast('Failed to load plugins', 'error');
    }
  }

  // ── Init ──────────────────────────────────────────────────────────
  function init() {
    syncThemeLangControls();
    applyI18n();
    fetchHealth();
    fetchPlugins();
    connectEvents();
  }

  init();
})();
