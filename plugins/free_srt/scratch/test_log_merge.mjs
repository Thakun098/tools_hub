import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const sourceCode = readFileSync(new URL('../static/js/log_merge.js', import.meta.url), 'utf8');
const moduleUrl = 'data:text/javascript;base64,' + Buffer.from(sourceCode).toString('base64');
const {mergeLogs} = await import(moduleUrl);

test('incremental log merges match the last 500 server lines before and after a polling gap', () => {
  const allLines = Array.from({length: 1110}, (_, index) => `line ${index}`);
  let state = {lines: [], total: 0};
  let previousTotal = 0;

  for (const total of [3, 3, 490, 510, 1105, 1110]) {
    const serverLogs = allLines.slice(Math.max(0, total - 500), total);
    const delta = allLines.slice(Math.max(previousTotal, total - 500), total);
    state = mergeLogs(state, {logs: delta, log_total: total});

    assert.equal(state.total, total);
    assert.equal(state.lines.length, serverLogs.length);
    assert.equal(state.lines.join('\n'), serverLogs.join('\n'));
    previousTotal = total;
  }
});

const serverLines = Array.from({length: 505}, (_, index) => `line ${index}`);

test('replaying a log response leaves the same state as applying it once', () => {
  const initial = {lines: serverLines.slice(0, 10), total: 10};
  const response = {logs: serverLines.slice(10, 15), log_total: 15};
  const expected = {lines: serverLines.slice(0, 15), total: 15};

  const once = mergeLogs(initial, response);
  assert.deepEqual(once, expected);
  assert.deepEqual(mergeLogs(once, response), expected);
});

test('overlapping responses from the same since append only unseen lines', () => {
  const initial = {lines: serverLines.slice(0, 10), total: 10};
  const first = mergeLogs(initial, {logs: serverLines.slice(10, 15), log_total: 15});
  assert.deepEqual(first, {lines: serverLines.slice(0, 15), total: 15});

  const second = mergeLogs(first, {logs: serverLines.slice(10, 17), log_total: 17});
  assert.deepEqual(second, {lines: serverLines.slice(0, 17), total: 17});
});

test('a stale log response leaves the current lines and total unchanged', () => {
  const current = {lines: serverLines.slice(0, 17), total: 17};
  const stale = {logs: serverLines.slice(10, 15), log_total: 15};

  assert.deepEqual(mergeLogs(current, stale), {lines: serverLines.slice(0, 17), total: 17});
});

test('overlapping responses retain the exact server suffix across the 500-line cap', () => {
  const initial = {lines: serverLines.slice(0, 498), total: 498};
  const first = mergeLogs(initial, {logs: serverLines.slice(498, 500), log_total: 500});
  assert.deepEqual(first, {lines: serverLines.slice(0, 500), total: 500});

  const second = mergeLogs(first, {logs: serverLines.slice(498, 505), log_total: 505});
  assert.deepEqual(second, {lines: serverLines.slice(5, 505), total: 505});
});
