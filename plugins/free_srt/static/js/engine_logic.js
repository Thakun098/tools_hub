export const DEFAULT_ENGINE = 'whisper';
export const SUPPORTED_ENGINES = ['whisper', 'paxa'];

export function normalizeEngine(value) {
  const normalized = String(value || DEFAULT_ENGINE).trim().toLowerCase();
  return SUPPORTED_ENGINES.includes(normalized) ? normalized : DEFAULT_ENGINE;
}

export function getEngineInfo(enginesData, engineId) {
  const target = normalizeEngine(engineId);
  return (enginesData?.engines || []).find(item => item.id === target) || null;
}

export function filterModelsByEngine(models, engineId) {
  const target = normalizeEngine(engineId);
  return (models || []).filter(model => normalizeEngine(model?.engine) === target);
}

export function selectModelForEngine(filteredModels, preferredModel) {
  const list = filteredModels || [];
  if (!list.length) return '';
  if (preferredModel && list.some(model => model.filename === preferredModel)) {
    return preferredModel;
  }
  const downloaded = list.find(model => model.status === 'downloaded');
  if (downloaded) return downloaded.filename;
  return list[0].filename || '';
}

export function isEngineRuntimeReady(engineId, enginesData) {
  const target = normalizeEngine(engineId);
  if (target === 'whisper') return true;
  const info = getEngineInfo(enginesData, target);
  if (info?.builtin) return true;
  return Boolean(info?.installed);
}

export function canStartTranscription({
  busy,
  hasInput,
  selectedModel,
  readyModels,
  engine,
  enginesData,
} = {}) {
  return (
    !busy
    && Boolean(hasInput)
    && Boolean(selectedModel)
    && Boolean(readyModels?.has?.(selectedModel))
    && isEngineRuntimeReady(engine, enginesData)
  );
}

export function shouldPollEngineDownload(enginesData, engineId) {
  const info = getEngineInfo(enginesData, engineId);
  return ['downloading', 'cancelling'].includes(info?.download_status);
}

export function computePillState({
  engine,
  computeMode,
  gpuBackend,
  computeBackends,
  threads,
} = {}) {
  if (normalizeEngine(engine) === 'paxa') {
    return { text: 'CPU • Paxa ASR', className: 'tag ok' };
  }

  if (computeMode === 'gpu' && computeBackends) {
    const targetId = gpuBackend === 'auto' ? computeBackends.recommended_backend : gpuBackend;
    const info = (computeBackends.backends || []).find(item => item.id === targetId) || null;
    if (info?.available) {
      return {
        text: `GPU • ${info.id === 'cuda' ? 'CUDA' : 'Vulkan'}`,
        className: 'tag ok',
      };
    }
    return { text: 'CPU (GPU fallback)', className: 'tag warn' };
  }

  return {
    text: threads ? `CPU • ${threads}T` : 'CPU',
    className: 'tag ok',
  };
}

export function modelAttribution(model) {
  if (!model?.attribution) return null;
  const text = model.license
    ? `${model.attribution} (${model.license})`
    : model.attribution;
  return {
    text,
    url: model.source_url || '',
  };
}
