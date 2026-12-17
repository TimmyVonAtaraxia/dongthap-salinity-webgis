// Words for the simple map (plan 16/12, việc 6 and 7). Pure: no DOM, no requests.
const NEAR_KM = 5;   // a station farther than this says nothing about the place
const vi = (value, digits = 1) => Number(value).toLocaleString('vi-VN', { maximumFractionDigits: digits, minimumFractionDigits: digits });
const dayMonth = day => `${day.slice(8, 10)}/${day.slice(5, 7)}`;

export function dayChoices(now = new Date(), count = 7) {
  const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' }).format(now);
  return Array.from({ length: count }, (_, offset) => {
    const day = new Date(Date.parse(`${today}T00:00:00Z`) + offset * 86_400_000).toISOString().slice(0, 10);
    return { day, label: `${['Hôm nay ', 'Ngày mai '][offset] || ''}${dayMonth(day)}` };
  });
}

export function freshnessText(data) {
  if (!data?.date) return 'Chưa có số đo mới';
  const base = `Số đo mới nhất: ${String(data.time || '07:00').slice(0, 2)}h ngày ${dayMonth(data.date)}, ${data.stations} trạm`;
  if (!data.collected_at_utc) return base;
  const parsed = Date.parse(data.collected_at_utc);
  if (!Number.isFinite(parsed)) return base;
  const clock = new Intl.DateTimeFormat('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(parsed));
  return `${base} · Thu thập ${clock}`;
}

function kilometres([lonA, latA], [lonB, latB]) {
  const rad = Math.PI / 180, x = (lonB - lonA) * rad * Math.cos(((latA + latB) / 2) * rad), y = (latB - latA) * rad;
  return Math.hypot(x, y) * 6371;
}

export function levelWord(ec, thresholds) {
  return ec < thresholds.open_below_ec ? 'chưa mặn' : ec < thresholds.close_above_ec ? 'mặn nhẹ' : 'mặn cao';
}

export function placeSentence(center, stations, thresholds) {
  const near = (stations || [])
    .filter(s => Array.isArray(s.coordinate) && Number.isFinite(s.ec_mS_m))
    .map(s => ({ ...s, km: kilometres(center, s.coordinate) }))
    .sort((a, b) => a.km - b.km)[0];
  if (!near || near.km > NEAR_KM) return 'Chưa có trạm gần đây.';
  return `Ước tính độ mặn nước gần vị trí này: ${levelWord(near.ec_mS_m, thresholds)}, ${vi(near.ec_mS_m * 0.0064)} g/L (${near.km < 0.1 ? `tại trạm ${near.name}` : `theo trạm ${near.name}, cách ${vi(near.km)} km`}).`;
}
