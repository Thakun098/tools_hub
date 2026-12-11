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
      topbar_update_badge: 'มีอัปเดตใหม่',
      topbar_update_badge_count: 'มี {count} อัปเดต',
      topbar_update_badge_title: 'เปิดหน้าอัปเดต Tools Hub และปลั๊กอิน',
      updates_card_title: 'อัปเดต Tools Hub & แคตตาล็อก',
      btn_check_updates: 'ตรวจสอบอัปเดต',
      btn_checking_updates: 'กำลังตรวจสอบ…',
      btn_release_notes: 'รายละเอียดรุ่น ↗',
      hub_core_title: 'Tools Hub Core',
      catalog_plugins_title: 'ปลั๊กอินเพิ่มเติมในแคตตาล็อก',
      catalog_plugins_empty: 'ไม่พบปลั๊กอินใหม่ในแคตตาล็อก (หรือยังไม่ได้ตรวจสอบ)',
      updates_status_unchecked: 'ยังไม่ตรวจสอบ',
      updates_status_checking: 'กำลังตรวจสอบ…',
      updates_status_offline: 'โหมดออฟไลน์',
      updates_status_ok_updates: 'มี {count} อัปเดต',
      updates_status_ok_latest: 'เป็นรุ่นล่าสุดแล้ว',
      updates_status_error: 'ตรวจสอบไม่สำเร็จ',
      updates_last_checked: 'ตรวจสอบล่าสุด: {time}',
      updates_never_checked: 'ยังไม่ได้ตรวจสอบอัปเดต',
      updates_offline_note: 'เปิดใช้งานโหมดออฟไลน์ (TOOLS_HUB_OFFLINE) — ข้ามการตรวจสอบอัตโนมัติเมื่อเริ่มต้น',
      updates_hub_versions: 'รุ่นปัจจุบัน v{current} • Adapter v{adapter}',
      updates_hub_latest_suffix: ' • ล่าสุด v{latest}',
      updates_tag_up_to_date: 'ล่าสุดแล้ว',
      updates_tag_available: 'อัปเดตเป็น v{version}',
      updates_tag_catalog_new: 'พร้อมให้ติดตั้ง v{version}',
      updates_tag_incompatible: 'ไม่รองรับกับ Hub รุ่นนี้',
      updates_tag_local_only: 'ติดตั้งในเครื่องเท่านั้น',
      updates_tag_pending_restart: 'รอรีสตาร์ต',
      updates_compat_prefix: 'ต้องอัปเดต Tools Hub ก่อน: ',
      btn_install_plugin: 'ติดตั้ง',
      btn_installing_plugin: 'กำลังติดตั้ง…',
      btn_update_plugin: 'อัปเดตเป็น v{version}',
      btn_updating_plugin: 'กำลังอัปเดต…',
      updates_op_downloading: 'กำลังดาวน์โหลด {name}…',
      updates_op_verifying: 'กำลังตรวจสอบ SHA-256 ({name})…',
      updates_op_staging: 'กำลังเตรียมไฟล์อัปเดต {name}…',
      updates_op_installing: 'กำลังตรวจสอบไฟล์และติดตั้ง {name}…',
      updates_plugin_install_ok: 'ติดตั้ง {name} v{version} แล้ว — กรุณารีสตาร์ต Tools Hub เพื่อเริ่มใช้งาน',
      updates_plugin_update_ok_staged: 'เตรียมอัปเกรด {name} v{version} แบบ Staged แล้ว — กรุณารีสตาร์ต Tools Hub เพื่อสลับไฟล์อย่างปลอดภัย',
      btn_update_hub_short: 'อัปเดต Hub',
      btn_update_hub: 'อัปเดต Hub เป็น v{version}',
      btn_updating_hub: 'กำลังอัปเดต Hub…',
      hub_update_confirm_title: 'อัปเดต Tools Hub เป็น v{version}?',
      hub_update_confirm_body: 'ระบบจะดาวน์โหลด ตรวจสอบไฟล์ รีสตาร์ต Tools Hub บนพอร์ตเดิม และเชื่อมต่อใหม่โดยอัตโนมัติ (ปลั๊กอินและข้อมูลของคุณจะไม่ถูกลบ)',
      hub_update_disabled_source: 'โหมดซอร์สโค้ด: การอัปเดต Hub อัตโนมัติใช้ได้เฉพาะรุ่น Portable (ToolsHub.exe)',
      hub_update_disabled_busy: 'มีงานกำลังทำงานอยู่ — กรุณารอให้งานเสร็จหรือยกเลิกก่อนอัปเดต Tools Hub',
      hub_reconnecting_title: 'กำลังอัปเดต Tools Hub และเชื่อมต่อใหม่…',
      hub_reconnecting_sub: 'กำลังรอให้ Tools Hub รุ่นใหม่เริ่มทำงานบนพอร์ตเดิม (อย่าปิดหน้าต่างนี้)',
      hub_reconnecting_port_sub: 'กำลังรอให้ Tools Hub รุ่นใหม่เริ่มทำงานบนพอร์ต {port}…',
      hub_update_result_success_title: 'อัปเดต Tools Hub สำเร็จแล้ว',
      hub_update_result_success_detail: 'อัปเดตจาก v{from} เป็น v{to} เรียบร้อยแล้ว',
      hub_update_result_rollback_title: 'การอัปเดต Tools Hub ล้มเหลวและย้อนกลับอัตโนมัติ',
      hub_update_result_rollback_detail: 'ไม่สามารถอัปเดตเป็น v{to} ได้ จึงย้อนกลับเป็น v{from}: {error}',
      hub_update_timeout: 'Tools Hub ไม่กลับมาตอบสนองหลังอัปเดต กรุณาตรวจสอบ ToolsHub-update.log หรือเปิด ToolsHub.exe ใหม่',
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
      topbar_update_badge: 'Update available',
      topbar_update_badge_count: '{count} updates',
      topbar_update_badge_title: 'Open Tools Hub & Plugin updates',
      updates_card_title: 'Updates & Release Catalog',
      btn_check_updates: 'Check Now',
      btn_checking_updates: 'Checking…',
      btn_release_notes: 'Release notes ↗',
      hub_core_title: 'Tools Hub Core',
      catalog_plugins_title: 'Available in Release Catalog',
      catalog_plugins_empty: 'No additional catalog plugins found (or catalog not checked yet).',
      updates_status_unchecked: 'Not checked',
      updates_status_checking: 'Checking…',
      updates_status_offline: 'Offline mode',
      updates_status_ok_updates: '{count} update(s)',
      updates_status_ok_latest: 'Up to date',
      updates_status_error: 'Check failed',
      updates_last_checked: 'Last checked: {time}',
      updates_never_checked: 'Not checked yet',
      updates_offline_note: 'Offline mode enabled (TOOLS_HUB_OFFLINE) — automatic startup check skipped.',
      updates_hub_versions: 'Current v{current} • Adapter v{adapter}',
      updates_hub_latest_suffix: ' • Latest v{latest}',
      updates_tag_up_to_date: 'Up to date',
      updates_tag_available: 'Update: v{version}',
      updates_tag_catalog_new: 'Catalog: v{version}',
      updates_tag_incompatible: 'Incompatible',
      updates_tag_local_only: 'Local only',
      updates_tag_pending_restart: 'Restart required',
      updates_compat_prefix: 'Update Hub first: ',
      btn_install_plugin: 'Install',
      btn_installing_plugin: 'Installing…',
      btn_update_plugin: 'Update to v{version}',
      btn_updating_plugin: 'Updating…',
      updates_op_downloading: 'Downloading {name}…',
      updates_op_verifying: 'Verifying SHA-256 ({name})…',
      updates_op_staging: 'Staging update files for {name}…',
      updates_op_installing: 'Validating & installing {name}…',
      updates_plugin_install_ok: 'Installed {name} v{version} — restart Tools Hub to load it.',
      updates_plugin_update_ok_staged: 'Staged upgrade for {name} v{version} — restart Tools Hub to apply it.',
      btn_update_hub_short: 'Update Hub',
      btn_update_hub: 'Update Hub to v{version}',
      btn_updating_hub: 'Updating Hub…',
      hub_update_confirm_title: 'Update Tools Hub to v{version}?',
      hub_update_confirm_body: 'Tools Hub will download and verify the update, restart on the same port, and reconnect automatically. Your plugins and data remain untouched.',
      hub_update_disabled_source: 'Source mode: Hub core self-update only applies to packaged portable builds.',
      hub_update_disabled_busy: 'Active task in progress — let it finish or cancel it before updating Tools Hub.',
      hub_reconnecting_title: 'Updating Tools Hub and reconnecting…',
      hub_reconnecting_sub: 'Waiting for the updated Tools Hub to come back on the same port…',
      hub_reconnecting_port_sub: 'Waiting for the updated Tools Hub to come back on port {port}…',
      hub_update_result_success_title: 'Tools Hub updated successfully',
      hub_update_result_success_detail: 'Updated from v{from} to v{to}.',
      hub_update_result_rollback_title: 'Tools Hub update rolled back',
      hub_update_result_rollback_detail: 'Could not update to v{to} and automatically rolled back to v{from}: {error}',
      hub_update_timeout: 'Tools Hub did not reconnect after updating. Check ToolsHub-update.log or reopen ToolsHub.exe.',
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
      version: null,
      adapter_version: null,
      instance_id: null,
      restart_required: false,
      can_restart: false,
      can_shutdown: false,
    },
    updates: null,
    updatesChecking: false,
    updateOperationActive: null,
    catalogActionFeedback: null,
    updateProgressTimer: null,
    hubCoreReconnecting: false,
    hubCoreReconnectPort: null,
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
    renderUpdatesUI();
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
      fetchUpdatesStatus();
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
  $('topbar-update-badge').addEventListener('click', () => switchView('hub-updates'));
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
  function isSafeHttpUrl(url) {
    return typeof url === 'string' && (url.startsWith('https://') || url.startsWith('http://'));
  }

  function findUpdatePlugin(pluginId) {
    const entries = state.updates && Array.isArray(state.updates.plugins) ? state.updates.plugins : [];
    return entries.find((item) => item.id === pluginId) || null;
  }

  function formatCheckedTime(iso) {
    if (!iso) return '';
    try {
      const date = new Date(iso);
      if (!Number.isNaN(date.getTime())) {
        return date.toLocaleString();
      }
    } catch (_) { /* fallback */ }
    return String(iso);
  }

  function renderUpdatesUI() {
    const data = state.updates;
    const badge = $('topbar-update-badge');
    const badgeLabel = $('topbar-update-badge-label');
    const overallTag = $('updates-overall-tag');
    const lastCheckedEl = $('updates-last-checked');
    const errorEl = $('updates-error-line');
    const checkBtn = $('btn-check-updates');
    const hubCopy = $('hub-core-version-copy');
    const hubTag = $('hub-core-status-tag');
    const hubNotes = $('hub-core-release-notes');
    const hubUpdateBtn = $('btn-update-hub-core');
    const hubDisabledReason = $('hub-core-disabled-reason');
    const hubResultBanner = $('hub-core-result-banner');
    const hubResultTitle = $('hub-core-result-title');
    const hubResultDetail = $('hub-core-result-detail');
    const reconnectBanner = $('hub-core-reconnecting-banner');
    const reconnectSub = $('hub-reconnecting-sub');
    const catalogList = $('catalog-plugins-list');
    const activeOp = getActiveUpdateOperation();

    if (reconnectBanner) {
      reconnectBanner.hidden = !state.hubCoreReconnecting;
      if (state.hubCoreReconnecting && reconnectSub) {
        reconnectSub.textContent = state.hubCoreReconnectPort
          ? t('hub_reconnecting_port_sub', { port: state.hubCoreReconnectPort })
          : t('hub_reconnecting_sub');
      }
    }

    if (hubResultBanner && hubResultTitle && hubResultDetail) {
      const lastCore = data && data.last_core_update;
      if (lastCore && lastCore.status === 'rolled_back') {
        hubResultBanner.hidden = false;
        hubResultBanner.className = 'update-result-banner rollback';
        hubResultTitle.textContent = t('hub_update_result_rollback_title');
        const reasonParts = [];
        if (lastCore.error) reasonParts.push(lastCore.error);
        if (lastCore.rollback_error) reasonParts.push(lastCore.rollback_error);
        hubResultDetail.textContent = t('hub_update_result_rollback_detail', {
          from: lastCore.from_version || currentVersion || '—',
          to: lastCore.to_version || '—',
          error: reasonParts.join(' | ') || 'Unknown error',
        });
      } else if (lastCore && lastCore.status === 'success') {
        hubResultBanner.hidden = false;
        hubResultBanner.className = 'update-result-banner success';
        hubResultTitle.textContent = t('hub_update_result_success_title');
        hubResultDetail.textContent = t('hub_update_result_success_detail', {
          from: lastCore.from_version || '—',
          to: lastCore.to_version || currentVersion || '—',
        });
      } else {
        hubResultBanner.hidden = true;
        hubResultTitle.textContent = '';
        hubResultDetail.textContent = '';
      }
    }

    if (checkBtn) {
      checkBtn.disabled = state.updatesChecking;
      checkBtn.textContent = state.updatesChecking ? t('btn_checking_updates') : t('btn_check_updates');
    }

    const hasUpdates = Boolean(data && data.has_updates);
    if (badge) {
      badge.hidden = !hasUpdates;
      if (hasUpdates && badgeLabel) {
        const count = Number(data.update_count || 1);
        badgeLabel.textContent = count > 1
          ? t('topbar_update_badge_count', { count })
          : t('topbar_update_badge');
      }
    }

    const hub = (data && data.hub) || {};
    const currentVersion = hub.current_version || state.health.version || '—';
    const adapterVersion = hub.adapter_version || state.health.adapter_version || '—';
    if (hubCopy) {
      let text = t('updates_hub_versions', { current: currentVersion, adapter: adapterVersion });
      if (hub.latest_version) {
        text += t('updates_hub_latest_suffix', { latest: hub.latest_version });
      }
      hubCopy.textContent = text;
    }

    if (hubTag) {
      if (state.updatesChecking) {
        hubTag.className = 'tag';
        hubTag.textContent = t('updates_status_checking');
      } else if (hub.status === 'update_available') {
        hubTag.className = 'tag warn';
        hubTag.textContent = t('updates_tag_available', { version: hub.latest_version });
      } else if (hub.status === 'up_to_date') {
        hubTag.className = 'tag ok';
        hubTag.textContent = t('updates_tag_up_to_date');
      } else {
        hubTag.className = 'tag';
        hubTag.textContent = t('updates_status_unchecked');
      }
    }

    if (hubNotes) {
      if (isSafeHttpUrl(hub.release_url)) {
        hubNotes.href = hub.release_url;
        hubNotes.hidden = false;
      } else {
        hubNotes.href = '#';
        hubNotes.hidden = true;
      }
    }

    const selfUpdateSupported = hub.self_update_supported !== undefined
      ? Boolean(hub.self_update_supported)
      : Boolean(hub.is_frozen);
    const hasActiveTasks = state.activeTasks.size > 0;
    const isHubOpActive = Boolean(activeOp && activeOp.kind === 'hub');
    const showHubUpdateBtn = Boolean(
      hub.update_available || isHubOpActive || (data && !selfUpdateSupported)
    );
    let hubDisableReason = '';
    if (data && !selfUpdateSupported) {
      hubDisableReason = t('hub_update_disabled_source');
    } else if (hasActiveTasks) {
      hubDisableReason = t('hub_update_disabled_busy');
    }

    if (hubDisabledReason) {
      if (hubDisableReason && (hub.update_available || (data && !selfUpdateSupported))) {
        hubDisabledReason.hidden = false;
        hubDisabledReason.textContent = hubDisableReason;
      } else {
        hubDisabledReason.hidden = true;
        hubDisabledReason.textContent = '';
      }
    }

    if (hubUpdateBtn) {
      hubUpdateBtn.hidden = !showHubUpdateBtn;
      if (showHubUpdateBtn) {
        hubUpdateBtn.textContent = isHubOpActive
          ? t('btn_updating_hub')
          : (hub.latest_version ? t('btn_update_hub', { version: hub.latest_version }) : t('btn_update_hub_short'));
        const canTrigger = Boolean(
          hub.update_available
          && selfUpdateSupported
          && !hasActiveTasks
          && !activeOp
          && !state.hubCoreReconnecting
        );
        hubUpdateBtn.disabled = !canTrigger;
        hubUpdateBtn.title = hubDisableReason || '';
      }
    }

    if (overallTag) {
      if (state.updatesChecking) {
        overallTag.className = 'tag';
        overallTag.textContent = t('updates_status_checking');
      } else if (!data) {
        overallTag.className = 'tag';
        overallTag.textContent = t('updates_status_unchecked');
      } else if (data.error) {
        overallTag.className = 'tag danger';
        overallTag.textContent = t('updates_status_error');
      } else if (data.offline_mode && !data.last_checked_at) {
        overallTag.className = 'tag';
        overallTag.textContent = t('updates_status_offline');
      } else if (data.has_updates) {
        overallTag.className = 'tag warn';
        overallTag.textContent = t('updates_status_ok_updates', { count: data.update_count || 1 });
      } else if (data.last_checked_at) {
        overallTag.className = 'tag ok';
        overallTag.textContent = t('updates_status_ok_latest');
      } else {
        overallTag.className = 'tag';
        overallTag.textContent = t('updates_status_unchecked');
      }
    }

    if (lastCheckedEl) {
      lastCheckedEl.textContent = data && data.last_checked_at
        ? t('updates_last_checked', { time: formatCheckedTime(data.last_checked_at) })
        : t('updates_never_checked');
    }

    if (errorEl) {
      if (data && data.error) {
        errorEl.hidden = false;
        errorEl.className = 'status-line error';
        errorEl.textContent = data.error;
      } else if (data && data.offline_mode && !data.last_checked_at) {
        errorEl.hidden = false;
        errorEl.className = 'status-line';
        errorEl.textContent = t('updates_offline_note');
      } else {
        errorEl.hidden = true;
        errorEl.textContent = '';
      }
    }

    if (catalogList) {
      catalogList.replaceChildren();
      const catalogOnly = ((data && data.plugins) || []).filter((p) => !p.installed && p.in_catalog);
      if (!catalogOnly.length) {
        catalogList.appendChild(el('p', 'muted-copy', t('catalog_plugins_empty')));
      } else {
        catalogOnly.forEach((item) => {
          const row = el('div', 'storage-row');
          row.dataset.pluginId = item.id;
          const main = el('div', 'storage-row-main');
          const icon = el('span', 'tool-badge-icon', pluginShortCode(item));
          icon.style.background = pluginGradient(item.id);
          icon.setAttribute('aria-hidden', 'true');

          const copy = el('div');
          copy.append(
            el('strong', '', `${item.name} (v${item.latest_version})`),
            el('small', '', item.description || item.id)
          );
          if (!item.compatible && item.compatibility_reason) {
            copy.appendChild(el('div', 'compat-notice', `${t('updates_compat_prefix')}${item.compatibility_reason}`));
          }
          main.append(icon, copy);

          const actions = el('div', 'row-actions');
          if (item.pending_restart) {
            actions.appendChild(el('span', 'tag warn', t('updates_tag_pending_restart')));
          } else if (!item.compatible) {
            actions.appendChild(el('span', 'tag warn', t('updates_tag_incompatible')));
          } else {
            actions.appendChild(el('span', 'tag ok', t('updates_tag_catalog_new', { version: item.latest_version })));
          }
          if (isSafeHttpUrl(item.release_url)) {
            const notesLink = el('a', 'btn btn-ghost btn-sm', t('btn_release_notes'));
            notesLink.href = item.release_url;
            notesLink.target = '_blank';
            notesLink.rel = 'noopener noreferrer';
            actions.appendChild(notesLink);
          }

          const isThisActive = Boolean(activeOp && activeOp.kind === 'plugin' && activeOp.target_id === item.id);
          const installBtn = el(
            'button',
            'btn btn-accent btn-sm',
            isThisActive ? t('btn_installing_plugin') : t('btn_install_plugin')
          );
          installBtn.type = 'button';
          installBtn.dataset.pluginInstall = item.id;
          if (item.pending_restart || !item.compatible || !item.can_install || Boolean(activeOp)) {
            installBtn.disabled = true;
            if (!item.compatible && item.compatibility_reason) {
              installBtn.title = `${t('updates_compat_prefix')}${item.compatibility_reason}`;
            }
          } else {
            installBtn.addEventListener('click', () => installPluginFromCatalog(item));
          }
          actions.appendChild(installBtn);

          row.append(main, actions);
          appendPluginRowFeedback(row, item.id, activeOp);
          catalogList.appendChild(row);
        });
      }
    }
    renderCatalogOperationProgress();
  }

  function getActiveUpdateOperation() {
    return (state.updates && state.updates.active_operation) || state.updateOperationActive;
  }

  function formatUpdateOperationCopy(op) {
    if (!op) return { label: '', pctText: '0%', pct: 0, indeterminate: false };
    const name = op.name || op.target_id || 'plugin';
    let label;
    if (op.stage === 'verifying') {
      label = t('updates_op_verifying', { name });
    } else if (op.stage === 'staging') {
      label = t('updates_op_staging', { name });
    } else if (op.stage === 'installing') {
      label = t('updates_op_installing', { name });
    } else {
      label = t('updates_op_downloading', { name });
      if (op.downloaded_bytes > 0 && op.total_bytes > 0) {
        label += ` (${formatBytes(op.downloaded_bytes)} / ${formatBytes(op.total_bytes)})`;
      } else if (op.downloaded_bytes > 0) {
        label += ` (${formatBytes(op.downloaded_bytes)})`;
      }
    }
    const hasPct = typeof op.progress === 'number' && Number.isFinite(op.progress);
    const pct = hasPct ? Math.max(0, Math.min(100, Math.round(op.progress))) : 0;
    const indeterminate = op.stage === 'verifying' || op.stage === 'staging' || op.stage === 'installing' || !hasPct;
    return {
      label,
      pctText: hasPct ? `${pct}%` : '…',
      pct,
      indeterminate,
    };
  }

  function renderCatalogOperationProgress() {
    const wrap = $('catalog-update-progress-wrap');
    const labelEl = $('catalog-update-progress-label');
    const pctEl = $('catalog-update-progress-pct');
    const fillEl = $('catalog-update-progress-fill');
    const statusEl = $('catalog-update-status');
    const op = getActiveUpdateOperation();

    if (wrap && labelEl && pctEl && fillEl) {
      if (op) {
        const info = formatUpdateOperationCopy(op);
        wrap.hidden = false;
        labelEl.textContent = info.label;
        pctEl.textContent = info.pctText;
        fillEl.classList.toggle('indeterminate', info.indeterminate);
        fillEl.style.width = info.indeterminate ? '40%' : `${info.pct}%`;
      } else {
        wrap.hidden = true;
        fillEl.classList.remove('indeterminate');
      }
    }

    if (statusEl) {
      const fb = state.catalogActionFeedback;
      if (fb && fb.message) {
        statusEl.hidden = false;
        statusEl.className = `status-line ${fb.kind === 'error' ? 'error' : 'success'}`;
        statusEl.textContent = fb.message;
      } else {
        statusEl.hidden = true;
        statusEl.textContent = '';
      }
    }

    document.querySelectorAll('[data-plugin-row-progress]').forEach((node) => {
      const pid = node.dataset.pluginRowProgress;
      if (!op || op.target_id !== pid) return;
      const info = formatUpdateOperationCopy(op);
      const lbl = node.querySelector('[data-role="label"]');
      const pct = node.querySelector('[data-role="pct"]');
      const fill = node.querySelector('[data-role="fill"]');
      if (lbl) lbl.textContent = info.label;
      if (pct) pct.textContent = info.pctText;
      if (fill) {
        fill.classList.toggle('indeterminate', info.indeterminate);
        fill.style.width = info.indeterminate ? '40%' : `${info.pct}%`;
      }
    });
  }

  function appendPluginRowFeedback(row, pluginId, activeOp) {
    const isThisActive = Boolean(activeOp && activeOp.kind === 'plugin' && activeOp.target_id === pluginId);
    const fb = state.catalogActionFeedback && state.catalogActionFeedback.pluginId === pluginId
      ? state.catalogActionFeedback
      : null;
    if (!isThisActive && !fb) return;

    const wrap = el('div', 'row-inline-feedback');
    if (isThisActive) {
      const info = formatUpdateOperationCopy(activeOp);
      const prog = el('div', 'upload-progress');
      prog.dataset.pluginRowProgress = pluginId;
      const head = el('div', 'upload-progress-head');
      const lbl = el('span', '', info.label);
      lbl.dataset.role = 'label';
      const pct = el('strong', '', info.pctText);
      pct.dataset.role = 'pct';
      head.append(lbl, pct);
      const track = el('div', 'progress-track');
      const fill = el('div', 'progress-fill' + (info.indeterminate ? ' indeterminate' : ''));
      fill.dataset.role = 'fill';
      fill.style.width = info.indeterminate ? '40%' : `${info.pct}%`;
      track.appendChild(fill);
      prog.append(head, track);
      wrap.appendChild(prog);
    }
    if (fb && fb.message) {
      const line = el('p', `status-line ${fb.kind === 'error' ? 'error' : 'success'}`, fb.message);
      line.setAttribute('role', 'status');
      wrap.appendChild(line);
    }
    row.appendChild(wrap);
  }

  function stopUpdateProgressPolling() {
    if (state.updateProgressTimer) {
      clearInterval(state.updateProgressTimer);
      state.updateProgressTimer = null;
    }
  }

  async function pollActiveOperationOnce() {
    try {
      const resp = await fetch('/api/hub/updates/status', { cache: 'no-store' });
      if (!resp.ok) return;
      state.updates = await resp.json();
      renderCatalogOperationProgress();
    } catch (_) {
      /* ignore transient poll error */
    }
  }

  async function installPluginFromCatalog(item) {
    if (!item || !item.id || getActiveUpdateOperation()) return;
    state.catalogActionFeedback = null;
    state.updateOperationActive = {
      kind: 'plugin',
      target_id: item.id,
      name: item.name || item.id,
      version: item.latest_version || null,
      stage: 'downloading',
      progress: 0,
      downloaded_bytes: 0,
      total_bytes: item.size_bytes || null,
    };
    renderUpdatesUI();
    renderManagePlugins();

    stopUpdateProgressPolling();
    state.updateProgressTimer = setInterval(pollActiveOperationOnce, 250);

    try {
      const resp = await fetch(`/api/hub/updates/plugins/${encodeURIComponent(item.id)}`, {
        method: 'POST',
        headers: HUB_HEADERS,
      });
      const result = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
      if (!resp.ok) {
        throw new Error(result.error || `HTTP ${resp.status}`);
      }

      const msgKey = result.staged ? 'updates_plugin_update_ok_staged' : 'updates_plugin_install_ok';
      const msg = t(msgKey, {
        name: result.name || item.name || item.id,
        version: result.version || item.latest_version || '',
      });
      state.catalogActionFeedback = { pluginId: item.id, kind: 'success', message: msg };
      state.health.restart_required = true;
      updateHealthUI();
      showToast(msg);
      await fetchHealth();
    } catch (error) {
      const errMsg = error.message || 'Plugin update failed';
      state.catalogActionFeedback = { pluginId: item.id, kind: 'error', message: errMsg };
      showToast(errMsg, 'error');
    } finally {
      stopUpdateProgressPolling();
      state.updateOperationActive = null;
      await fetchUpdatesStatus();
    }
  }

  async function fetchUpdatesStatus() {
    try {
      const resp = await fetch('/api/hub/updates/status', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.updates = await resp.json();
      renderUpdatesUI();
      renderManagePlugins();
      return state.updates;
    } catch (_) {
      return null;
    }
  }

  async function checkForUpdates({ manual = false } = {}) {
    if (state.updatesChecking) return null;
    state.updatesChecking = true;
    renderUpdatesUI();
    try {
      const resp = await fetch('/api/hub/updates/check', {
        method: 'POST',
        headers: HUB_HEADERS,
      });
      const data = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      state.updates = data;
      if (manual && data.error) {
        showToast(data.error, 'error');
      }
      return data;
    } catch (error) {
      if (manual) showToast(error.message, 'error');
      return null;
    } finally {
      state.updatesChecking = false;
      renderUpdatesUI();
      renderManagePlugins();
    }
  }

  async function pollHubCoreReconnect(oldInstanceId) {
    const deadline = Date.now() + 150000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      try {
        const healthResp = await fetch('/api/hub/health', { cache: 'no-store' });
        if (healthResp.ok) {
          const health = await healthResp.json();
          if (health.app === 'tools-hub' && health.status === 'ok' && health.instance_id !== oldInstanceId) {
            window.location.reload();
            return true;
          }
        }
      } catch (_) { /* server is restarting */ }
    }
    state.hubCoreReconnecting = false;
    state.hubCoreReconnectPort = null;
    renderUpdatesUI();
    throw new Error(t('hub_update_timeout'));
  }

  async function updateHubCore() {
    const hub = (state.updates && state.updates.hub) || {};
    if (!hub.update_available || !hub.self_update_supported || state.activeTasks.size > 0 || getActiveUpdateOperation() || state.hubCoreReconnecting) {
      return;
    }
    const targetVersion = hub.latest_version || '';
    const ok = await showConfirmModal({
      title: t('hub_update_confirm_title', { version: targetVersion }),
      body: t('hub_update_confirm_body'),
      confirmLabel: t('btn_update_hub', { version: targetVersion }),
      danger: false,
    });
    if (!ok) return;

    state.catalogActionFeedback = null;
    state.updateOperationActive = {
      kind: 'hub',
      target_id: 'hub',
      name: t('hub_core_title'),
      version: targetVersion || null,
      stage: 'downloading',
      progress: 0,
      downloaded_bytes: 0,
      total_bytes: hub.size_bytes || null,
    };
    renderUpdatesUI();
    renderManagePlugins();

    stopUpdateProgressPolling();
    state.updateProgressTimer = setInterval(pollActiveOperationOnce, 250);

    const oldInstanceId = state.health.instance_id;
    try {
      const resp = await fetch('/api/hub/updates/core', {
        method: 'POST',
        headers: HUB_HEADERS,
      });
      const result = await resp.json().catch(() => ({ error: `HTTP ${resp.status}` }));
      if (!resp.ok) {
        throw new Error(result.error || `HTTP ${resp.status}`);
      }

      stopUpdateProgressPolling();
      state.updateOperationActive = null;
      state.hubCoreReconnecting = true;
      state.hubCoreReconnectPort = result.port || window.location.port || null;
      if (state.sse) state.sse.close();
      stopFallbackPolling();
      renderUpdatesUI();
      showToast(t('hub_reconnecting_title'), 'warn');

      await pollHubCoreReconnect(result.instance_id || oldInstanceId);
    } catch (error) {
      const errMsg = error.message || 'Hub core update failed';
      state.catalogActionFeedback = { pluginId: 'hub', kind: 'error', message: errMsg };
      showToast(errMsg, 'error');
    } finally {
      stopUpdateProgressPolling();
      state.updateOperationActive = null;
      if (!state.hubCoreReconnecting) {
        await fetchUpdatesStatus();
      }
    }
  }

  async function initUpdates() {
    const data = await fetchUpdatesStatus();
    if (data && data.last_core_update && data.last_core_update.status === 'rolled_back') {
      showToast(t('hub_update_result_rollback_title'), 'warn');
    }
    if (data && data.auto_check_enabled && !data.last_checked_at && !data.checking) {
      checkForUpdates({ manual: false });
    }
  }

  const checkUpdatesBtn = $('btn-check-updates');
  if (checkUpdatesBtn) {
    checkUpdatesBtn.addEventListener('click', () => checkForUpdates({ manual: true }));
  }

  const updateHubCoreBtn = $('btn-update-hub-core');
  if (updateHubCoreBtn) {
    updateHubCoreBtn.addEventListener('click', updateHubCore);
  }

  function renderManagePlugins() {
    const list = $('manage-plugins-list');
    list.replaceChildren();
    $('manage-plugins-count').textContent = `${state.plugins.length} plugins`;

    if (!state.plugins.length) {
      list.appendChild(el('p', 'muted-copy', t('empty_install_title')));
      return;
    }

    const activeOp = getActiveUpdateOperation();
    state.plugins.forEach((plugin) => {
      const row = el('div', 'storage-row');
      row.dataset.pluginId = plugin.id;
      const updateInfo = findUpdatePlugin(plugin.id);

      const main = el('div', 'storage-row-main');
      const icon = el('span', 'tool-badge-icon', pluginShortCode(plugin));
      icon.style.background = pluginGradient(plugin.id);
      icon.setAttribute('aria-hidden', 'true');

      const copy = el('div');
      copy.append(
        el('strong', '', `${plugin.name} (v${plugin.version})`),
        el('small', '', `${plugin.id} • ${plugin.url_prefix}/`)
      );
      if (updateInfo && !updateInfo.compatible && updateInfo.compatibility_reason) {
        copy.appendChild(el('div', 'compat-notice', `${t('updates_compat_prefix')}${updateInfo.compatibility_reason}`));
      }
      main.append(icon, copy);

      const actions = el('div', 'row-actions');
      actions.appendChild(
        el('span', plugin.loaded ? 'tag ok' : 'tag danger', plugin.loaded ? t('tag_ready') : t('tag_failed'))
      );

      if (updateInfo) {
        if (updateInfo.status === 'pending_restart' || updateInfo.pending_restart) {
          actions.appendChild(el('span', 'tag warn', t('updates_tag_pending_restart')));
        } else if (updateInfo.status === 'incompatible') {
          actions.appendChild(el('span', 'tag warn', t('updates_tag_incompatible')));
        } else if (updateInfo.status === 'update_available') {
          actions.appendChild(el('span', 'tag warn', t('updates_tag_available', { version: updateInfo.latest_version })));
        } else if (updateInfo.status === 'up_to_date') {
          actions.appendChild(el('span', 'tag ok', t('updates_tag_up_to_date')));
        } else if (updateInfo.status === 'local_only') {
          actions.appendChild(el('span', 'tag', t('updates_tag_local_only')));
        }
        if (isSafeHttpUrl(updateInfo.release_url)) {
          const notesLink = el('a', 'btn btn-ghost btn-sm', t('btn_release_notes'));
          notesLink.href = updateInfo.release_url;
          notesLink.target = '_blank';
          notesLink.rel = 'noopener noreferrer';
          actions.appendChild(notesLink);
        }
      }

      const isThisActive = Boolean(activeOp && activeOp.kind === 'plugin' && activeOp.target_id === plugin.id);
      if (!plugin.bundled && updateInfo && !updateInfo.pending_restart) {
        if (!updateInfo.compatible && updateInfo.latest_version) {
          const updateBtn = el(
            'button',
            'btn btn-accent btn-sm',
            t('btn_update_plugin', { version: updateInfo.latest_version })
          );
          updateBtn.type = 'button';
          updateBtn.dataset.pluginUpdate = plugin.id;
          updateBtn.disabled = true;
          if (updateInfo.compatibility_reason) {
            updateBtn.title = `${t('updates_compat_prefix')}${updateInfo.compatibility_reason}`;
          }
          actions.appendChild(updateBtn);
        } else if (updateInfo.can_update) {
          const updateBtn = el(
            'button',
            'btn btn-accent btn-sm',
            isThisActive
              ? t('btn_updating_plugin')
              : t('btn_update_plugin', { version: updateInfo.latest_version })
          );
          updateBtn.type = 'button';
          updateBtn.dataset.pluginUpdate = plugin.id;
          updateBtn.disabled = Boolean(activeOp);
          updateBtn.addEventListener('click', () => installPluginFromCatalog(updateInfo));
          actions.appendChild(updateBtn);
        }
      }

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
        uninstallBtn.disabled = isThisActive;
        uninstallBtn.addEventListener('click', () => handleUninstallPlugin(plugin, uninstallBtn));
        actions.appendChild(uninstallBtn);
      }

      row.append(main, actions);
      appendPluginRowFeedback(row, plugin.id, activeOp);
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
      renderUpdatesUI();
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
          renderUpdatesUI();
        } catch (_) { /* ignore malformed frame */ }
      });

      es.addEventListener('task_update', (event) => {
        try {
          const data = JSON.parse(event.data);
          upsertTask(data.task);
          renderGlobalTaskBar();
          renderRailTools();
          renderUpdatesUI();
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
        version: data.version || null,
        adapter_version: data.adapter_version || null,
        instance_id: data.instance_id || null,
        restart_required: Boolean(data.restart_required),
        can_restart: Boolean(data.can_restart),
        can_shutdown: Boolean(data.can_shutdown),
      };
      $('rail-status-dot').classList.remove('offline');
      updateHealthUI();
      renderUpdatesUI();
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
    initUpdates();
  }

  init();
})();
