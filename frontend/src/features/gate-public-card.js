// Gate page, left side: one conclusion, one chart and the facts from the dossier (plan 16/12, việc 9).
import { node, num } from '../shared/ui.js';
import { chartLegend } from '../shared/chart-legend.js';
import { workspaceAPI as api } from '../shared/workspace-api.js';
import { barChart } from '../shared/sparkline.js';
import { addDays } from '../shared/day-label.js';
import { fmtSalinity, fmtKm } from '../shared/format.js';
import { salinityItems, headline } from './station-drawer.js';

const EXTERIOR_MAX = 1, HIGH = 4;   // g/L, the same marks as the screening rule and the default map preset
const shortDate = iso => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
const todayIso = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' }).format(new Date());
const located = gate => gate.map_coordinate_status !== 'PLACEHOLDER' && Boolean(gate.coordinates || gate.geometry?.coordinates);

/** Advice to measure, never an order to open or close. */
export function gateVerdict(reading, measured, station, km, today) {
  if (!reading) return { level: 'unknown', title: 'Chưa có số đo gần cống, đo trước khi lấy nước', text: 'Không có trạm đủ gần để tham chiếu.' };
  const level = reading.value < EXTERIOR_MAX ? 'safe' : reading.value < HIGH ? 'caution' : 'risk';
  const title = { safe: 'Chưa thấy mặn, vẫn đo trước khi lấy nước', caution: 'Đã nhiễm mặn, đo lại trước khi lấy nước',
    risk: 'Mặn cao, chưa nên lấy nước khi chưa đo lại' }[level];
  const when = measured ? `lúc 07h ngày ${shortDate(reading.day)}` : `ngày ${shortDate(reading.day)}`;
  return { level, title, text: `Trạm ${station} gần cống (cách ${fmtKm(km)} km) ${measured ? 'đo' : 'dự báo'} ${fmtSalinity(reading.value)} g/L ${when}.` };
}

/** One entry per physical structure; entries with coordinates first. */
export function orderGates(gates, groups = []) {
  const byCode = new Map(gates.map(gate => [gate.gate_code, gate]));
  const hidden = new Set();
  for (const group of groups) {
    const present = (group.members || []).filter(code => byCode.has(code));
    const keep = present.find(code => located(byCode.get(code))) || present[0];
    for (const code of present) if (code !== keep) hidden.add(code);
  }
  return gates.filter(gate => !hidden.has(gate.gate_code))
    .sort((a, b) => Number(located(b)) - Number(located(a)));
}

export function createGatePublicCard(host) {
  let ticket = 0;
  return {
    async show(gate, nearby) {
      const mine = ++ticket;
      if (!host || !gate) return;
      const banner = node('div', undefined, 'gate-verdict'), body = node('div');
      const facts = node('dl', undefined, 'gate-facts');
      const near = nearby?.[0];
      for (const [label, value] of [
        ['Trạm tham chiếu', near ? `${near.name} (${fmtKm(near.km)} km, đường chim bay)` : 'Chưa có'],
        ['Khẩu độ (theo hồ sơ)', Number.isFinite(gate.opening_width_m) ? `${num(gate.opening_width_m)} m` : 'Chưa có'],
        ['Diện tích phục vụ (theo hồ sơ)', Number.isFinite(gate.service_area_ha) ? `${num(gate.service_area_ha)} ha` : 'Chưa có'],
      ]) facts.append(node('dt', label), node('dd', value));
      const paint = verdict => {
        banner.dataset.level = verdict.level;
        banner.replaceChildren(node('strong', verdict.title), node('p', verdict.text));
      };
      banner.dataset.level = 'unknown';
      banner.append(node('strong', 'Đang đọc số liệu gần cống…'));
      host.replaceChildren(banner, body, facts, node('p', 'Trang chỉ giúp rà soát, không ra lệnh đóng mở cống.', 'subtle'));
      if (!near) { paint(gateVerdict(null)); return; }
      const today = todayIso(), base = `/station-research/stations/${encodeURIComponent(near.station_id)}`;
      try {
        const [data, ahead] = await Promise.all([
          api(`${base}/series?${new URLSearchParams({ statistic: 'at_07h', vars: 'salinity', date_from: addDays(today, -20), date_to: addDays(today, 6), resolution: 'day' })}`, { timeoutMs: 60_000 }),
          api(`${base}/forecast7`, { timeoutMs: 60_000 }).catch(() => null),
        ]);
        if (mine !== ticket) return;
        const now = headline(data, ahead, today);
        const recent = now.measured && now.measured.day >= addDays(today, -1) ? now.measured : null;
        paint(gateVerdict(recent || now.forecast, Boolean(recent), near.name, near.km, today));
        const items = salinityItems(data, ahead, today);
        const chart = barChart(host.ownerDocument, items,
          { label: 'Độ mặn tại trạm tham chiếu (g/L)', format: fmtSalinity, tickLabel: shortDate, lines: [EXTERIOR_MAX, HIGH] });
        const hasDashed = items.some(i => i.style === 'dashed');
        const hasHeld = items.some(i => i.style === 'held');
        const legend = chartLegend(host.ownerDocument, [
          { kind: 'bar', color: '#0f766e', label: 'Đã đo' },
          ...(hasDashed || !hasHeld ? [{ kind: 'bar', color: '#99d5cf', label: 'Dự báo' }] : []),
          ...(hasHeld ? [{ kind: 'bar-held', color: '#0f766e', fill: '#e6f4f2', label: 'Dự báo giữ số đo cuối' }] : []),
          { kind: 'dashed', color: '#b91c1c', label: 'Mốc 1 và 4 g/L' },
        ]);
        body.replaceChildren(...(chart
          ? [node('h4', 'Độ mặn tại trạm tham chiếu: 7 ngày qua và 7 ngày tới'), chart, legend]
          : [node('p', 'Trạm chưa có số đo trong 7 ngày này.', 'subtle')]));
      } catch (error) {
        if (mine !== ticket) return;
        banner.replaceChildren(node('strong', 'Chưa đọc được số liệu gần cống'), node('p', error.message));
      }
    },
  };
}
