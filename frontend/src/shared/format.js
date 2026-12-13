// Display rounding only. CSV/Excel exports keep the stored precision.
const fixed = (value, digits) => Number.isFinite(value)
  ? value.toLocaleString('vi-VN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
  : '—';

// The 10 g/L cut is taken on the rounded value, so 9,996 prints as "10,0" and not "10,00".
export const fmtSalinity = gl => fixed(gl, Number.isFinite(gl) && Math.abs(Math.round(gl * 100) / 100) >= 10 ? 1 : 2);
export const fmtEc = msm => fixed(msm, 0);
export const fmtTideMetres = cm => fixed(Number.isFinite(cm) ? cm / 100 : cm, 2);
export const fmtKm = km => fixed(km, 1);
export const fmtWind = ms => fixed(ms, 1);

const COMPASS = ['Bắc', 'Đông Bắc', 'Đông', 'Đông Nam', 'Nam', 'Tây Nam', 'Tây', 'Tây Bắc'];
const ARROWS = ['↓', '↙', '←', '↖', '↑', '↗', '→', '↘'];   // points where the wind is going

/** "↖ Đông Nam · 4,2 m/s". The direction is where the wind comes from. */
export function windText(degrees, speed) {
  const parts = [];
  if (Number.isFinite(degrees)) {
    const i = Math.round((((degrees % 360) + 360) % 360) / 45) % 8;
    parts.push(`${ARROWS[i]} ${COMPASS[i]}`);
  }
  if (Number.isFinite(speed)) parts.push(`${speed.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} m/s`);
  return parts.join(' · ');
}
