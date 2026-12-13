// Real dates for people: "Hôm nay 14/12", "Ngày mai 15/12", "T4 16/12".
const WEEKDAY = ['CN', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7'];
const DAY_MS = 86400000;

export const todayIso = (now = new Date()) => new Date(now.getTime() + 7 * 3600000).toISOString().slice(0, 10);

export function dayLabel(iso, today = todayIso()) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  if (!match) return '—';
  const at = Date.UTC(+match[1], +match[2] - 1, +match[3]);
  const offset = Math.round((at - Date.parse(`${today}T00:00:00Z`)) / DAY_MS);
  const lead = offset === 0 ? 'Hôm nay' : offset === 1 ? 'Ngày mai' : WEEKDAY[new Date(at).getUTCDay()];
  return `${lead} ${match[3]}/${match[2]}`;
}

export const addDays = (iso, days) => new Date(Date.parse(`${iso}T00:00:00Z`) + days * DAY_MS).toISOString().slice(0, 10);
