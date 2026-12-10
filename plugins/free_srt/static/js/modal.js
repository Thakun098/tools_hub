import { $ } from './dom.js';
import { getLang } from './i18n.js';

let toastTimer = null;

export function toast(message, type = 'ok') {
  const el = $('toast');
  if (!el) return;
  el.textContent = message;
  el.className = type === 'error' ? 'toast show error' : 'toast show';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.className = 'toast';
  }, 2800);
}

/**
 * Non-blocking confirmation modal (replaces all window.confirm() calls).
 * Resolves to: 'confirm' | 'secondary' | 'cancel'
 */
export function confirmModal({
  title,
  body,
  confirmText,
  cancelText,
  secondaryText = null,
  danger = false,
} = {}) {
  const backdrop = $('confirm-modal');
  const titleEl = $('modal-title');
  const bodyEl = $('modal-body');
  const confirmBtn = $('modal-confirm');
  const cancelBtn = $('modal-cancel');
  const secondaryBtn = $('modal-secondary');

  const isEn = getLang() === 'en';
  titleEl.textContent = title || (isEn ? 'Confirm action' : 'ยืนยันการทำงาน');
  bodyEl.textContent = body || '';
  confirmBtn.textContent = confirmText || (isEn ? 'Confirm' : 'ยืนยัน');
  cancelBtn.textContent = cancelText || (isEn ? 'Cancel' : 'ยกเลิก');
  confirmBtn.className = danger ? 'btn btn-danger-soft' : 'btn btn-accent';

  if (secondaryText) {
    secondaryBtn.textContent = secondaryText;
    secondaryBtn.hidden = false;
  } else {
    secondaryBtn.hidden = true;
  }

  backdrop.hidden = false;
  const previousFocus = document.activeElement;
  confirmBtn.focus();

  return new Promise(resolve => {
    const cleanup = result => {
      backdrop.hidden = true;
      confirmBtn.onclick = null;
      cancelBtn.onclick = null;
      secondaryBtn.onclick = null;
      backdrop.onclick = null;
      document.removeEventListener('keydown', onKey);
      if (previousFocus && typeof previousFocus.focus === 'function') {
        try { previousFocus.focus(); } catch {}
      }
      resolve(result);
    };

    const onKey = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        cleanup('cancel');
      }
    };

    confirmBtn.onclick = () => cleanup('confirm');
    cancelBtn.onclick = () => cleanup('cancel');
    secondaryBtn.onclick = () => cleanup('secondary');
    backdrop.onclick = event => {
      if (event.target === backdrop) cleanup('cancel');
    };
    document.addEventListener('keydown', onKey);
  });
}
