export const pluginBase = (document.documentElement.dataset.baseUrl || '').replace(/\/$/, '');

export function pluginUrl(path) {
  const value = String(path || '');
  return value.startsWith('/') ? pluginBase + value : value;
}

export function installBaseUrlInterceptors() {
  const nativeFetch = globalThis.fetch?.bind(globalThis);
  if (nativeFetch && !globalThis.__freesrtFetchWrapped) {
    globalThis.__freesrtFetchWrapped = true;
    globalThis.fetch = (resource, options) =>
      nativeFetch(typeof resource === 'string' ? pluginUrl(resource) : resource, options);
  }
  if (globalThis.XMLHttpRequest && !XMLHttpRequest.prototype.__freesrtOpenWrapped) {
    XMLHttpRequest.prototype.__freesrtOpenWrapped = true;
    const nativeOpen = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function openWithBase(method, url, ...rest) {
      return nativeOpen.call(this, method, typeof url === 'string' ? pluginUrl(url) : url, ...rest);
    };
  }
}

export function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value >= 1073741824) return `${(value / 1073741824).toFixed(2)} GB`;
  if (value >= 1048576) return `${(value / 1048576).toFixed(1)} MB`;
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${value} B`;
}

export function deriveStem(name) {
  const base = String(name || '').trim().split(/[\\/]/).pop() || '';
  const stem = base.replace(/\.[^.]+$/, '').trim();
  return stem || 'transcription';
}
