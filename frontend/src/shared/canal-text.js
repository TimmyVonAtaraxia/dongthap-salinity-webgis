// Wording and colouring of the canal estimate (plan 16/12, việc 11).
import { ecWarningLevel } from '../features/gated-waterways.js';
import { fmtSalinity, fmtKm } from './format.js';

export const salinityLevel = (value, thresholds) => ecWarningLevel(value / 0.0064, thresholds);

export function canalSentence({ value, km, basis, thresholds }) {
  if (!Number.isFinite(value)) return 'Chưa đủ dữ liệu để ước tính.';
  const word = { safe: 'chưa mặn', caution: 'mặn nhẹ', risk: 'mặn cao' }[salinityLevel(value, thresholds)];
  return [`Ước tính độ mặn nước tại đoạn kênh gần vị trí này: ${word}, ${fmtSalinity(value)} g/L.`,
    Number.isFinite(km) ? `Trạm gần nhất cách ${fmtKm(km)} km theo đường nước.` : '',
    basis === 'OBSERVED' ? 'Tính từ số đo ở trạm.' : basis === 'MIXED' ? 'Tính từ số đo và số dự báo ở trạm.' : 'Tính từ số dự báo ở trạm.',
    'Nếu cống đang đóng, nước bên trong có thể nhạt hơn số này.'].filter(Boolean).join(' ');
}

/** Grid cells to paint, as canvas pixels: row 0 of the grid is the southern edge. */
export function cellColors(grid, cells, values, thresholds) {
  return cells.filter(([, , segment]) => Number.isFinite(values[segment]))
    .map(([row, column, segment]) => ({ x: column, y: grid.rows - 1 - row, level: salinityLevel(values[segment], thresholds) }));
}
