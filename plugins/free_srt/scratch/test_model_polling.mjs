import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const sourceCode = readFileSync(new URL('../static/js/model_polling.js', import.meta.url), 'utf8');
const moduleUrl = 'data:text/javascript;base64,' + Buffer.from(sourceCode).toString('base64');
const {shouldPollModels} = await import(moduleUrl);

test('polls when any model is downloading', () => {
  assert.equal(shouldPollModels([{status: 'downloaded'}, {status: 'downloading'}]), true);
});

test('polls when any model is cancelling', () => {
  assert.equal(shouldPollModels([{status: 'not_downloaded'}, {status: 'cancelling'}]), true);
});

test('stops polling when every model is inactive', () => {
  assert.equal(shouldPollModels([
    {status: 'downloaded'},
    {status: 'not_downloaded'},
    {status: 'failed'},
    {status: 'cancelled'},
  ]), false);
});

test('does not poll an empty model list', () => {
  assert.equal(shouldPollModels([]), false);
});
