import {splitCueText} from './srt.js';

export const HISTORY_LIMIT = 60;
const MIN_SPLIT_PART_MS = 500;

export const cloneCues = cues => cues.map(cue => ({...cue}));

function pushUndo(editor, snapshot) {
  editor.undo.push(snapshot);
  if (editor.undo.length > HISTORY_LIMIT) editor.undo.shift();
  editor.redo = [];
}

// Save the current cues before a change made outside applyEdit (add, replace, reset).
export function checkpoint(editor) {
  pushUndo(editor, cloneCues(editor.cues));
}

// Record `snapshot` as the state before an edit that already happened (typing in a field).
export function recordEdit(editor, snapshot) {
  if (JSON.stringify(snapshot) === JSON.stringify(editor.cues)) return false;
  pushUndo(editor, cloneCues(snapshot));
  return true;
}

// Run `change` on a copy of the cues. History changes only when the change succeeds,
// so a rejected edit keeps both the cues and the redo stack as they were.
export function applyEdit(editor, change) {
  const next = cloneCues(editor.cues);
  const error = change(next);
  if (error) return error;
  pushUndo(editor, editor.cues);
  editor.cues = next;
  return null;
}

export function undo(editor) {
  if (!editor.undo.length) return false;
  editor.redo.push(editor.cues);
  editor.cues = editor.undo.pop();
  return true;
}

export function redo(editor) {
  if (!editor.redo.length) return false;
  editor.undo.push(editor.cues);
  editor.cues = editor.redo.pop();
  return true;
}

export function deleteCue(cues, index) {
  if (cues.length === 1) return 'ต้องมีคำบรรยายอย่างน้อยหนึ่งบรรทัด';
  cues.splice(index, 1);
  return null;
}

export function mergeCue(cues, index) {
  const cue = cues[index], next = cues[index + 1];
  if (!next) return 'ไม่มีบรรทัดถัดไปให้รวม';
  cue.text = cue.text.trim() + ' ' + next.text.trim();
  cue.end_ms = next.end_ms;
  cues.splice(index + 1, 1);
  return null;
}

// selectionRatio: caret position in the text (0-1) or null. mediaMs: player time or null.
export function splitCue(cues, index, {selectionRatio = null, mediaMs = null} = {}) {
  const cue = cues[index];
  const lower = cue.start_ms + MIN_SPLIT_PART_MS, upper = cue.end_ms - MIN_SPLIT_PART_MS;
  if (upper <= lower) return 'ช่วงเวลาสั้นเกินไปสำหรับการแยก';
  const mediaInside = mediaMs !== null && mediaMs > lower && mediaMs < upper;
  const mediaRatio = mediaInside ? (mediaMs - cue.start_ms) / (cue.end_ms - cue.start_ms) : null;
  const parts = splitCueText(cue.text, selectionRatio ?? mediaRatio ?? 0.5);
  if (!parts) return 'ไม่พบจุดแบ่งที่ปลอดภัยสำหรับข้อความนี้';
  const targetTime = mediaInside ? mediaMs : Math.round(cue.start_ms + (cue.end_ms - cue.start_ms) * parts.ratio);
  const split = Math.min(upper, Math.max(lower, targetTime));
  cues.splice(index + 1, 0, {start_ms: split, end_ms: cue.end_ms, text: parts.right});
  cue.end_ms = split;
  cue.text = parts.left;
  return null;
}
