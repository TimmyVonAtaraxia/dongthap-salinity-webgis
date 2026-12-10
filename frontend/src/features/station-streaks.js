// Short streak along the nearest waterway around a station that is not on the Tiền chainage.
// It is coloured with the value AT THAT STATION and fades out on both sides; it is not interpolation.
const KM = Math.PI / 180 * 6371;

function along(coordinates) {
  const out = [0];
  for (let i = 1; i < coordinates.length; i++) {
    const [a, b] = [coordinates[i - 1], coordinates[i]];
    const kx = Math.cos((a[1] + b[1]) / 2 * Math.PI / 180);
    out.push(out[i - 1] + Math.hypot((b[0] - a[0]) * kx, b[1] - a[1]) * KM);
  }
  return out;
}

function pointAt(coordinates, distances, d) {
  const end = Math.max(1, distances.findIndex(value => value >= d));
  const start = end - 1, span = distances[end] - distances[start];
  const f = span > 0 ? (d - distances[start]) / span : 0;
  return coordinates[start].map((v, k) => v + (coordinates[end][k] - v) * f);
}

// Cut the streak into pieces; opacity is 1 at the station and falls to `minAlpha` at each end.
export function streakPieces(coordinates, stationFraction, { pieces = 12, minAlpha = 0.08 } = {}) {
  if (!Array.isArray(coordinates) || coordinates.length < 2) return [];
  const distances = along(coordinates), total = distances.at(-1);
  if (!(total > 0)) return [];
  const station = Math.min(1, Math.max(0, Number(stationFraction) || 0)) * total;
  const sides = [station, total - station];
  return Array.from({ length: pieces }, (_, i) => {
    const from = total * i / pieces, to = total * (i + 1) / pieces, mid = (from + to) / 2;
    const side = mid < station ? sides[0] : sides[1];
    const alpha = side > 0 ? Math.max(minAlpha, 1 - Math.abs(mid - station) / side) : 1;
    const inside = coordinates.filter((_, j) => distances[j] > from && distances[j] < to);
    return { coordinates: [pointAt(coordinates, distances, from), ...inside.map(p => p.slice()), pointAt(coordinates, distances, to)], alpha: Math.round(alpha * 1000) / 1000 };
  });
}

export const STREAK_LEGEND = 'Vệt ngắn quanh trạm ngoài sông Tiền: giá trị tại trạm, không phải nội suy.';
