// Shared borderless visual legend for SVG charts across map drawer, gate card, station page, and Data Explorer.

/**
 * Build a clean flex legend with line/bar/dot/area/mark swatches matching SVG strokes and fills.
 * @param {Document} doc
 * @param {Array<{kind?: string, color?: string, fill?: string, symbol?: string, label: string, title?: string}>} items
 * @param {{className?: string, meta?: string}} [options]
 */
export function chartLegend(doc, items = [], { className = '', meta = '' } = {}) {
  const wrap = doc.createElement('div');
  wrap.className = `chart-legend ${className}`.trim();
  wrap.setAttribute('role', 'list');

  for (const item of items) {
    if (!item || !item.label) continue;
    const kind = item.kind || 'line';
    const row = doc.createElement('span');
    row.className = 'chart-legend-item';
    row.setAttribute('role', 'listitem');
    if (item.title) row.title = item.title;

    const swatch = doc.createElement('span');
    swatch.className = `chart-swatch chart-swatch-${kind}`;
    swatch.setAttribute('aria-hidden', 'true');

    if (kind === 'mark') {
      swatch.textContent = item.symbol || '→';
      if (item.color && swatch.style) swatch.style.color = item.color;
    } else if (swatch.style?.setProperty) {
      if (item.color) swatch.style.setProperty('--swatch-color', item.color);
      if (item.fill) swatch.style.setProperty('--swatch-fill', item.fill);
    } else if (swatch.style) {
      if (item.color) swatch.style['--swatch-color'] = item.color;
      if (item.fill) swatch.style['--swatch-fill'] = item.fill;
    }

    const text = doc.createElement('span');
    text.textContent = item.label;
    row.append(swatch, text);
    wrap.append(row);
  }

  if (meta) {
    const metaEl = doc.createElement('span');
    metaEl.className = 'chart-legend-meta';
    metaEl.textContent = meta;
    wrap.append(metaEl);
  }

  return wrap;
}
