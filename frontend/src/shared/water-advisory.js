// Reference marks stored as EC (mS/m); g/L = 0.0064 × EC. Sources: docs/ke_hoach_sua_theo_gop_y_2026-12-16.md, việc 4.
export const ADVISORY_PRESETS = {
  common: { open_below_ec: 156.25, close_above_ec: 625 },
  fruit: { open_below_ec: 78.125, close_above_ec: 156.25 },
  rice: { open_below_ec: 156.25, close_above_ec: 312.5 },
};

export const PRESET_INFO = {
  common: {
    label: 'Ranh xâm nhập mặn', hint: '1 và 4 g/L · phổ biến nhất', note: 'Mốc theo dõi xâm nhập mặn.',
    levels: ['Dưới 1 g/L: chưa tới ranh mặn', '1 – 4 g/L: đã nhiễm mặn', 'Từ 4 g/L trở lên: mặn cao'],
  },
  fruit: {
    label: 'Cây ăn trái', hint: '0,5 và 1 g/L', note: 'Mốc tham khảo, có thể khác theo giống và giai đoạn.',
    levels: ['Dưới 0,5 g/L: trong ngưỡng cả ba cây', '0,5 – 1 g/L: không tưới sầu riêng', 'Từ 1 g/L trở lên: không tưới sầu riêng, chôm chôm, măng cụt'],
  },
  rice: {
    label: 'Lúa theo giai đoạn', hint: '1 và 2 g/L', note: 'Mốc tham khảo, có thể khác theo giống và giai đoạn.',
    levels: ['Dưới 1 g/L: trong ngưỡng các giai đoạn', '1 – 2 g/L: chỉ hợp mạ, đẻ nhánh; tránh lúc làm đòng, trổ', 'Từ 2 g/L trở lên: không đưa vào ruộng'],
  },
};

/** Preset whose pair equals these two marks, or null for a hand-typed pair. */
export function presetFor(open, close) {
  return Object.keys(ADVISORY_PRESETS).find(id => ADVISORY_PRESETS[id].open_below_ec === Number(open)
    && ADVISORY_PRESETS[id].close_above_ec === Number(close)) || null;
}

export function cropAdvisories(ec) {
  const valid = typeof ec === 'number' && Number.isFinite(ec) && ec >= 0;
  return Object.entries(ADVISORY_PRESETS).map(([id, { open_below_ec: openBelowEc, close_above_ec: closeAboveEc }]) => {
    const status = !valid ? 'missing' : ec < openBelowEc ? 'below' : ec < closeAboveEc ? 'transition' : 'above';
    const level = PRESET_INFO[id].levels[['below', 'transition', 'above'].indexOf(status)];
    const summary = valid ? level : 'Chưa có số liệu để đối chiếu';
    const text = valid ? `${level} · cần đo kiểm tại nơi lấy nước` : 'Thiếu EC hợp lệ để đối chiếu';
    return { id, label: PRESET_INFO[id].label, openBelowEc, closeAboveEc, status, summary, text };
  });
}
