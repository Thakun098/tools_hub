import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
const start = source.indexOf('function gpuAutoDownloadTarget(');
const end = source.indexOf('\nasync function setGpuAutoDownload(');
assert.ok(start >= 0 && end > start, 'gpuAutoDownloadTarget found in app.js');
const context = {};
vm.runInNewContext(`${source.slice(start, end)}\nthis.target = gpuAutoDownloadTarget;`, context);
const target = context.target;

let seed = Number(process.env.SEED || 20261201);
const random = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
const pick = (items) => items[Math.floor(random() * items.length)];
const VENDORS = ['nvidia', 'amd', 'intel'];
const STATUSES = ['not_downloaded', 'downloading', 'cancelling', 'completed', 'failed', 'cancelled', undefined];

function randomCase() {
  const backends = ['cuda', 'vulkan', 'other'].map((id) => ({
    id,
    vendors: VENDORS.filter(() => random() < 0.5),
    installed: random() < 0.3,
    download_available: random() < 0.7,
    download_status: pick(STATUSES),
  }));
  const data = {
    recommended_backend: pick(['cuda', 'vulkan', 'missing', null]),
    hardware: { vendors: VENDORS.filter(() => random() < 0.5) },
    backends,
  };
  return { data, preferences: { gpu_auto_download: pick([true, false, undefined]) } };
}

for (let run = 0; run < 2000; run += 1) {
  const { data, preferences } = randomCase();
  const result = target(data, preferences);
  const info = data.backends.find((item) => item.id === data.recommended_backend);
  const label = JSON.stringify({ data, preferences });
  const eligible = Boolean(
    preferences.gpu_auto_download !== false && info && !info.installed && info.download_available
      && info.vendors.some((vendor) => data.hardware.vendors.includes(vendor))
      && ['not_downloaded', 'failed', 'cancelled', undefined].includes(info.download_status),
  );
  assert.equal(result, eligible ? data.recommended_backend : null, label);
  if (preferences.gpu_auto_download === false) assert.equal(result, null, `opt-out respected ${label}`);
  if (info && ['downloading', 'cancelling', 'completed'].includes(info.download_status)) assert.equal(result, null, `no duplicate download ${label}`);
}
assert.equal(target(null, {}), null, 'no backend data yet');
console.log('gpu auto-download properties: 2000 cases passed');
