export function parseTime(value) {
  const match = /^(\d{1,3}):(\d{2}):(\d{2})[,.](\d{3})$/.exec(value.trim());
  if (!match) return null;
  const [, hours, minutes, seconds, milliseconds] = match;
  if (+minutes > 59 || +seconds > 59) return null;
  return (((+hours * 60) + +minutes) * 60 + +seconds) * 1000 + +milliseconds;
}

export function formatTime(value) {
  value = Math.max(0, Math.round(value));
  const hours = Math.floor(value / 3600000);
  value %= 3600000;
  const minutes = Math.floor(value / 60000);
  value %= 60000;
  const seconds = Math.floor(value / 1000);
  const milliseconds = value % 1000;
  return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')},${String(milliseconds).padStart(3, '0')}`;
}
