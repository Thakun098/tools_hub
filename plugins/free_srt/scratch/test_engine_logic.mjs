import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const sourceCode = readFileSync(new URL('../static/js/engine_logic.js', import.meta.url), 'utf8');
const moduleUrl = 'data:text/javascript;base64,' + Buffer.from(sourceCode).toString('base64');
const {
  DEFAULT_ENGINE,
  SUPPORTED_ENGINES,
  normalizeEngine,
  getEngineInfo,
  filterModelsByEngine,
  selectModelForEngine,
  isEngineRuntimeReady,
  canStartTranscription,
  shouldPollEngineDownload,
  computePillState,
  modelAttribution,
} = await import(moduleUrl);

const SAMPLE_MODELS = [
  { filename: 'ggml-base.bin', engine: 'whisper', status: 'not_downloaded' },
  { filename: 'ggml-small.bin', status: 'downloaded' },
  {
    filename: 'paxa-poopeyasr-50m-int8',
    engine: 'paxa',
    status: 'not_downloaded',
    attribution: 'Paxa PoopeyASR by Paxa Labs',
    license: 'CC BY-SA 4.0',
    source_url: 'https://huggingface.co/paxalabs/paxa-poopeyasr-50m',
  },
];

const ENGINES_NOT_INSTALLED = {
  default_engine: 'whisper',
  engines: [
    { id: 'whisper', builtin: true, installed: true, download_status: 'not_downloaded' },
    { id: 'paxa', builtin: false, installed: false, download_status: 'not_downloaded' },
  ],
};

const ENGINES_INSTALLED = {
  default_engine: 'whisper',
  engines: [
    { id: 'whisper', builtin: true, installed: true, download_status: 'not_downloaded' },
    { id: 'paxa', builtin: false, installed: true, download_status: 'installed' },
  ],
};

test('normalizeEngine defaults unknown/empty values to whisper and accepts paxa', () => {
  assert.equal(DEFAULT_ENGINE, 'whisper');
  assert.deepEqual(SUPPORTED_ENGINES, ['whisper', 'paxa']);
  assert.equal(normalizeEngine('paxa'), 'paxa');
  assert.equal(normalizeEngine('  PAXA  '), 'paxa');
  assert.equal(normalizeEngine('whisper'), 'whisper');
  assert.equal(normalizeEngine('unknown'), 'whisper');
  assert.equal(normalizeEngine(null), 'whisper');
  assert.equal(normalizeEngine(undefined), 'whisper');
});

test('getEngineInfo locates engine entry or returns null', () => {
  assert.equal(getEngineInfo(ENGINES_NOT_INSTALLED, 'paxa')?.id, 'paxa');
  assert.equal(getEngineInfo(ENGINES_NOT_INSTALLED, 'whisper')?.builtin, true);
  assert.equal(getEngineInfo(null, 'paxa'), null);
});

test('filterModelsByEngine separates whisper and paxa models', () => {
  const whisperModels = filterModelsByEngine(SAMPLE_MODELS, 'whisper');
  assert.deepEqual(whisperModels.map(m => m.filename), ['ggml-base.bin', 'ggml-small.bin']);

  const paxaModels = filterModelsByEngine(SAMPLE_MODELS, 'paxa');
  assert.deepEqual(paxaModels.map(m => m.filename), ['paxa-poopeyasr-50m-int8']);
});

test('selectModelForEngine prefers matching preferred model, then downloaded, then first', () => {
  const whisperModels = filterModelsByEngine(SAMPLE_MODELS, 'whisper');
  assert.equal(selectModelForEngine(whisperModels, 'ggml-base.bin'), 'ggml-base.bin');
  assert.equal(selectModelForEngine(whisperModels, 'paxa-poopeyasr-50m-int8'), 'ggml-small.bin');
  assert.equal(selectModelForEngine(whisperModels, ''), 'ggml-small.bin');

  const paxaModels = filterModelsByEngine(SAMPLE_MODELS, 'paxa');
  assert.equal(selectModelForEngine(paxaModels, 'ggml-small.bin'), 'paxa-poopeyasr-50m-int8');
  assert.equal(selectModelForEngine([], 'ggml-small.bin'), '');
});

test('isEngineRuntimeReady is always true for whisper and requires installed for paxa', () => {
  assert.equal(isEngineRuntimeReady('whisper', null), true);
  assert.equal(isEngineRuntimeReady('whisper', ENGINES_NOT_INSTALLED), true);
  assert.equal(isEngineRuntimeReady('paxa', null), false);
  assert.equal(isEngineRuntimeReady('paxa', ENGINES_NOT_INSTALLED), false);
  assert.equal(isEngineRuntimeReady('paxa', ENGINES_INSTALLED), true);
});

test('canStartTranscription gates on busy, input, model readiness, and engine runtime', () => {
  const ready = new Set(['ggml-small.bin', 'paxa-poopeyasr-50m-int8']);

  assert.equal(canStartTranscription({
    busy: false,
    hasInput: true,
    selectedModel: 'ggml-small.bin',
    readyModels: ready,
    engine: 'whisper',
    enginesData: ENGINES_NOT_INSTALLED,
  }), true);

  assert.equal(canStartTranscription({
    busy: true,
    hasInput: true,
    selectedModel: 'ggml-small.bin',
    readyModels: ready,
    engine: 'whisper',
    enginesData: ENGINES_NOT_INSTALLED,
  }), false);

  assert.equal(canStartTranscription({
    busy: false,
    hasInput: true,
    selectedModel: 'paxa-poopeyasr-50m-int8',
    readyModels: ready,
    engine: 'paxa',
    enginesData: ENGINES_NOT_INSTALLED,
  }), false);

  assert.equal(canStartTranscription({
    busy: false,
    hasInput: true,
    selectedModel: 'paxa-poopeyasr-50m-int8',
    readyModels: ready,
    engine: 'paxa',
    enginesData: ENGINES_INSTALLED,
  }), true);

  assert.equal(canStartTranscription({
    busy: false,
    hasInput: true,
    selectedModel: 'paxa-poopeyasr-50m-int8',
    readyModels: new Set(['ggml-small.bin']),
    engine: 'paxa',
    enginesData: ENGINES_INSTALLED,
  }), false);
});

test('shouldPollEngineDownload polls only during downloading and cancelling', () => {
  assert.equal(shouldPollEngineDownload(ENGINES_NOT_INSTALLED, 'paxa'), false);
  assert.equal(shouldPollEngineDownload({
    engines: [{ id: 'paxa', download_status: 'downloading' }],
  }, 'paxa'), true);
  assert.equal(shouldPollEngineDownload({
    engines: [{ id: 'paxa', download_status: 'cancelling' }],
  }, 'paxa'), true);
  assert.equal(shouldPollEngineDownload({
    engines: [{ id: 'paxa', download_status: 'failed' }],
  }, 'paxa'), false);
});

test('computePillState handles Paxa ASR and preserves Whisper CPU/GPU pill states', () => {
  assert.deepEqual(computePillState({
    engine: 'paxa',
    computeMode: 'gpu',
    gpuBackend: 'cuda',
    computeBackends: { recommended_backend: 'cuda', backends: [{ id: 'cuda', available: true }] },
    threads: '8',
  }), { text: 'CPU • Paxa ASR', className: 'tag ok' });

  assert.deepEqual(computePillState({
    engine: 'whisper',
    computeMode: 'gpu',
    gpuBackend: 'auto',
    computeBackends: { recommended_backend: 'cuda', backends: [{ id: 'cuda', available: true }] },
    threads: '8',
  }), { text: 'GPU • CUDA', className: 'tag ok' });

  assert.deepEqual(computePillState({
    engine: 'whisper',
    computeMode: 'gpu',
    gpuBackend: 'vulkan',
    computeBackends: { recommended_backend: 'vulkan', backends: [{ id: 'vulkan', available: true }] },
  }), { text: 'GPU • Vulkan', className: 'tag ok' });

  assert.deepEqual(computePillState({
    engine: 'whisper',
    computeMode: 'gpu',
    gpuBackend: 'cuda',
    computeBackends: { recommended_backend: 'cuda', backends: [{ id: 'cuda', available: false }] },
  }), { text: 'CPU (GPU fallback)', className: 'tag warn' });

  assert.deepEqual(computePillState({
    engine: 'whisper',
    computeMode: 'cpu',
    threads: '6',
  }), { text: 'CPU • 6T', className: 'tag ok' });

  assert.deepEqual(computePillState({
    engine: 'whisper',
    computeMode: 'cpu',
    threads: '',
  }), { text: 'CPU', className: 'tag ok' });
});

test('modelAttribution formats attribution with license and source_url', () => {
  assert.deepEqual(modelAttribution(SAMPLE_MODELS[2]), {
    text: 'Paxa PoopeyASR by Paxa Labs (CC BY-SA 4.0)',
    url: 'https://huggingface.co/paxalabs/paxa-poopeyasr-50m',
  });
  assert.deepEqual(modelAttribution({ attribution: 'Custom Author' }), {
    text: 'Custom Author',
    url: '',
  });
  assert.equal(modelAttribution(SAMPLE_MODELS[0]), null);
});
