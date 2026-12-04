export function mergeLogs(state, response) {
  const total = Number.isInteger(response?.log_total) ? response.log_total : state?.total || 0;
  const previousTotal = state?.total || 0;
  if (total <= previousTotal) return state || {lines: [], total: 0};
  const logs = response?.logs || [];
  const firstIndex = total - logs.length;
  const offset = Math.max(0, previousTotal - firstIndex);
  const lines = [...(state?.lines || []), ...logs.slice(offset)].slice(-500);
  return {lines, total};
}
