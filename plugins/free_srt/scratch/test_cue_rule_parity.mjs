// Browser side of the shared cue-rule fixtures (Python side: test_cue_rule_parity.py).
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const sourceCode = readFileSync(new URL('../static/js/srt.js', import.meta.url), 'utf8');
const moduleUrl = 'data:text/javascript;base64,' + Buffer.from(sourceCode).toString('base64');
const {CUE_LIMITS, displayLength, displayUnits, formatTime, parseTime} = await import(moduleUrl);
const fixtures = JSON.parse(readFileSync(new URL('./cue_rule_fixtures.json', import.meta.url), 'utf8'));

test('limits', () => {
  assert.deepEqual(CUE_LIMITS, fixtures.limits);
});

test('graphemes', () => {
  for (const {name, text, units} of fixtures.graphemes) assert.deepEqual(displayUnits(text), units, name);
});

test('display length', () => {
  for (const {text, length} of fixtures.display_length) assert.equal(displayLength(text), length, text);
});

test('timestamps', () => {
  for (const {ms, text} of fixtures.timestamps) {
    assert.equal(formatTime(ms), text);
    assert.equal(parseTime(text), ms, text);
  }
  for (const text of fixtures.invalid_timestamps) assert.equal(parseTime(text), null, text);
});
