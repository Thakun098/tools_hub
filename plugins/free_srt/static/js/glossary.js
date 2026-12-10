import { $ } from './dom.js';
import { appState } from './state.js';
import { pluginUrl } from './api.js';
import { getLang } from './i18n.js';
import { confirmModal, toast } from './modal.js';

let onApplyCuesCb = () => {};

export function configureGlossary({ onApplyCues } = {}) {
  if (onApplyCues) onApplyCuesCb = onApplyCues;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function updateGlossaryBadges() {
  const count = appState.glossary.filter(e => String(e.from || '').trim()).length;
  const badge = $('glossary-count-badge');
  if (badge) badge.textContent = count ? `(${count})` : '';
  const summary = $('glossary-drawer-summary');
  if (summary && count > 0) {
    const preview = appState.glossary
      .filter(e => String(e.from || '').trim())
      .slice(0, 4)
      .map(e => (e.to ? `${e.from} → ${e.to}` : `${e.from} (×)`))
      .join(', ');
    summary.textContent = getLang() === 'en'
      ? `${count} terms saved: ${preview}`
      : `บันทึกไว้ ${count} คำ: ${preview}`;
  }
}

export async function loadGlossary() {
  try {
    const response = await fetch('/api/glossary');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    appState.glossary = data.entries || [];
  } catch (error) {
    appState.glossary = [];
    console.error(error);
  }
  renderGlossary();
  updateGlossaryBadges();
}

function glossaryEntriesForSave() {
  const entries = appState.glossary.map(e => ({
    from: String(e.from || '').trim(),
    to: String(e.to || '').trim(),
  }));
  if (entries.some(e => !e.from && e.to)) {
    throw new Error(getLang() === 'en' ? 'Enter the source term in the left field' : 'กรอกคำที่ต้องการตรวจในช่องซ้าย');
  }
  return entries.filter(e => e.from);
}

function scheduleGlossarySave() {
  clearTimeout(appState.glossaryTimer);
  try {
    glossaryEntriesForSave();
    $('glossary-message').textContent = getLang() === 'en' ? 'Auto-saving...' : 'กำลังรอบันทึกอัตโนมัติ...';
    appState.glossaryTimer = setTimeout(() => saveGlossary(false), 650);
  } catch (error) {
    $('glossary-message').textContent = error.message;
  }
}

async function saveGlossary(announce = true) {
  clearTimeout(appState.glossaryTimer);
  const isEn = getLang() === 'en';
  try {
    const entries = glossaryEntriesForSave();
    $('glossary-message').textContent = isEn ? 'Saving...' : 'กำลังบันทึก...';
    const response = await fetch('/api/glossary', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entries }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    appState.glossary = data.entries;
    updateGlossaryBadges();
    $('glossary-message').textContent = isEn
      ? 'Auto-saved — will assist future runs.'
      : 'บันทึกอัตโนมัติแล้ว และจะช่วยงานถัดไป';
    if (announce) toast(isEn ? 'Glossary saved' : 'บันทึกสมุดคำศัพท์แล้ว');
    return true;
  } catch (error) {
    $('glossary-message').textContent = error.message;
    if (announce) toast(error.message, 'error');
    return false;
  }
}

export function renderGlossary() {
  const list = $('glossary-list');
  if (!list) return;
  const isEn = getLang() === 'en';
  list.replaceChildren();

  appState.glossary.forEach((entry, index) => {
    const row = document.createElement('div');
    row.className = 'glossary-row';
    row.dataset.index = String(index);

    const from = document.createElement('input');
    from.dataset.key = 'from';
    from.value = String(entry.from ?? '');
    from.placeholder = isEn ? 'Misheard / remove' : 'คำที่ผิด / คำที่ต้องการลบ';

    const to = document.createElement('input');
    to.dataset.key = 'to';
    to.value = String(entry.to ?? '');
    to.placeholder = isEn ? 'Replacement (blank = delete)' : 'คำที่ถูก (เว้นว่างเพื่อลบ)';

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn btn-danger-soft btn-sm';
    remove.dataset.remove = String(index);
    remove.setAttribute('aria-label', isEn ? 'Remove term' : 'ลบคำ');
    remove.textContent = '×';

    row.append(from, to, remove);
    list.appendChild(row);
  });
}

export function openGlossary() {
  const isEn = getLang() === 'en';
  $('glossary-message').textContent = isEn
    ? 'Type on the left to auto-save • Leave right blank to delete the term.'
    : 'กรอกช่องซ้ายเพื่อบันทึกอัตโนมัติ · เว้นช่องขวาว่างเพื่อลบคำนั้น';
  renderGlossary();
  $('glossary-dialog').showModal();
}

export function bindGlossaryEvents() {
  $('open-glossary')?.addEventListener('click', openGlossary);
  $('open-glossary-top')?.addEventListener('click', openGlossary);
  $('close-glossary')?.addEventListener('click', () => $('glossary-dialog').close());

  $('glossary-list')?.addEventListener('input', event => {
    const input = event.target.closest('input');
    if (!input) return;
    const row = input.closest('.glossary-row');
    if (!row) return;
    appState.glossary[+row.dataset.index][input.dataset.key] = input.value;
    scheduleGlossarySave();
  });

  $('glossary-list')?.addEventListener('click', event => {
    const btn = event.target.closest('[data-remove]');
    if (!btn) return;
    appState.glossary.splice(+btn.dataset.remove, 1);
    renderGlossary();
    updateGlossaryBadges();
    scheduleGlossarySave();
  });

  $('add-term')?.addEventListener('click', () => {
    appState.glossary.push({ from: '', to: '' });
    renderGlossary();
    const inputs = $('glossary-list').querySelectorAll('input');
    if (inputs.length >= 2) inputs[inputs.length - 2].focus();
  });

  $('save-glossary')?.addEventListener('click', () => saveGlossary(true));
  $('export-glossary')?.addEventListener('click', () => {
    location.href = pluginUrl('/api/glossary/export');
  });
  $('import-glossary')?.addEventListener('click', () => $('glossary-import-file').click());

  $('glossary-import-file')?.addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    const isEn = getLang() === 'en';
    try {
      const text = await file.text();
      let entries;
      try {
        const parsed = JSON.parse(text);
        entries = Array.isArray(parsed) ? parsed : parsed.entries;
      } catch {
        entries = text
          .split('\n')
          .map(line => line.replace('\r', ''))
          .filter(line => line.trim())
          .map(line => {
            const parts = line.includes('\t') ? line.split('\t') : line.split(',');
            return {
              from: (parts[0] || '').trim(),
              to: (parts.slice(1).join(',') || '').trim(),
            };
          });
      }
      if (!Array.isArray(entries) || !entries.length) {
        throw new Error(isEn ? 'No glossary entries found in file' : 'ไม่พบรายการคำศัพท์ในไฟล์');
      }
      entries = entries
        .map(entry => ({ from: String(entry.from || '').trim(), to: String(entry.to || '').trim() }))
        .filter(entry => entry.from || entry.to);

      const choice = await confirmModal({
        title: isEn ? 'Replace glossary?' : 'แทนที่สมุดคำศัพท์?',
        body: isEn
          ? `Replace the current glossary with ${entries.length} entries from this file?`
          : `แทนที่สมุดคำศัพท์ปัจจุบันด้วย ${entries.length} รายการจากไฟล์นี้หรือไม่?`,
        confirmText: isEn ? 'Replace' : 'แทนที่',
        cancelText: isEn ? 'Cancel' : 'ยกเลิก',
      });
      if (choice !== 'confirm') return;

      appState.glossary = entries;
      renderGlossary();
      updateGlossaryBadges();
      if (await saveGlossary(false)) {
        toast(isEn ? `Imported ${entries.length} glossary entries` : `นำเข้าสมุดคำศัพท์แล้ว ${entries.length} รายการ`);
      }
    } catch (error) {
      $('glossary-message').textContent = error.message;
      toast(error.message, 'error');
    }
  });

  $('apply-glossary')?.addEventListener('click', async () => {
    const isEn = getLang() === 'en';
    if (!appState.taskId) {
      toast(isEn ? 'No subtitles open to update' : 'ยังไม่มีคำบรรยายให้แก้', 'error');
      return;
    }
    const valid = appState.glossary.filter(e => String(e.from || '').trim());
    let count = 0;
    valid.forEach(entry => {
      const pattern = new RegExp(escapeRegExp(entry.from), 'gi');
      appState.cues.forEach(cue => {
        count += (cue.text.match(pattern) || []).length;
      });
    });
    if (!count) {
      toast(isEn ? 'No glossary terms matched in these subtitles' : 'ไม่พบคำจากสมุดในคำบรรยายนี้');
      return;
    }
    const choice = await confirmModal({
      title: isEn ? 'Apply glossary to subtitles?' : 'ใช้สมุดคำศัพท์กับคำบรรยายนี้?',
      body: isEn
        ? `Replace or remove ${count} matching occurrences in the current subtitles?`
        : `ใช้สมุดคำศัพท์แก้ไขหรือลบ ${count} จุดในคำบรรยายนี้หรือไม่?`,
      confirmText: isEn ? 'Apply' : 'ใช้งาน',
      cancelText: isEn ? 'Cancel' : 'ยกเลิก',
    });
    if (choice !== 'confirm') return;

    onApplyCuesCb(valid, escapeRegExp, count);
    $('glossary-dialog').close();
  });
}
