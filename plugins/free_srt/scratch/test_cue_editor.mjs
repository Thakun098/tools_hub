import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

// srt.js is inlined because data: URLs cannot resolve relative imports.
const srt = readFileSync(new URL('../static/js/srt.js', import.meta.url), 'utf8');
const srtUrl = 'data:text/javascript;base64,' + Buffer.from(srt).toString('base64');
const editorSource = readFileSync(new URL('../static/js/cue_editor.js', import.meta.url), 'utf8').replace("'./srt.js'", `'${srtUrl}'`);
const {applyEdit, deleteCue, mergeCue, recordEdit, redo, splitCue, undo, HISTORY_LIMIT} =
  await import('data:text/javascript;base64,' + Buffer.from(editorSource).toString('base64'));

const cue = (start_ms, end_ms, text) => ({start_ms, end_ms, text});
const editor = cues => ({cues, undo: [], redo: []});

test('rejected split keeps cues and redo history', () => {
  const state = editor([cue(0, 800, 'short one'), cue(1000, 3000, 'hello world')]);
  assert.equal(applyEdit(state, cues => mergeCue(cues, 0)), null);
  undo(state);
  const before = JSON.stringify(state);
  assert.equal(applyEdit(state, cues => splitCue(cues, 0)), 'ช่วงเวลาสั้นเกินไปสำหรับการแยก');
  assert.equal(JSON.stringify(state), before);
  assert.equal(state.redo.length, 1);
});

test('rejected delete of the last cue keeps redo history', () => {
  const state = editor([cue(0, 1000, 'a')]);
  state.redo = [[cue(0, 1000, 'b')]];
  assert.ok(applyEdit(state, cues => deleteCue(cues, 0)));
  assert.deepEqual(state.cues, [cue(0, 1000, 'a')]);
  assert.equal(state.redo.length, 1);
  assert.equal(state.undo.length, 0);
});

test('split, undo and redo round-trip', () => {
  const original = [cue(0, 4000, 'one two three four')];
  const state = editor(original);
  assert.equal(applyEdit(state, cues => splitCue(cues, 0, {selectionRatio: 0.5})), null);
  const split = state.cues;
  assert.deepEqual(split.map(c => c.text), ['one two', 'three four']);
  assert.equal(split[0].end_ms, split[1].start_ms);
  undo(state);
  assert.deepEqual(state.cues, original);
  redo(state);
  assert.deepEqual(state.cues, split);
});

test('split at media time inside the cue uses that time', () => {
  const state = editor([cue(0, 4000, 'one two three four')]);
  applyEdit(state, cues => splitCue(cues, 0, {mediaMs: 1200}));
  assert.equal(state.cues[0].end_ms, 1200);
  assert.equal(state.cues[1].start_ms, 1200);
});

test('merge on the last cue is rejected without a history entry', () => {
  const state = editor([cue(0, 1000, 'a'), cue(1000, 2000, 'b')]);
  assert.ok(applyEdit(state, cues => mergeCue(cues, 1)));
  assert.equal(state.undo.length, 0);
});

test('recordEdit ignores unchanged text and caps history', () => {
  const state = editor([cue(0, 1000, 'a')]);
  assert.equal(recordEdit(state, [cue(0, 1000, 'a')]), false);
  for (let i = 0; i < HISTORY_LIMIT + 5; i++) applyEdit(state, cues => { cues[0].text = String(i); });
  assert.equal(state.undo.length, HISTORY_LIMIT);
});
