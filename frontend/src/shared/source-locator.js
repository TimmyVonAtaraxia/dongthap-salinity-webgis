// "PDF page 2, Phụ lục III, row 1" reads as "Nguồn: Danh mục cống, trang 2"; file paths/row indices stay hidden.
export function sourceLocatorText(locator, fallback = 'Dữ liệu nguồn gốc') {
  if (!locator) return '';
  const page = /^PDF page (\d+)/i.exec(locator);
  if (page) return `Nguồn: Danh mục cống, trang ${page[1]}`;
  if (/[\\/]|(\.(csv|xlsx?|tsv|parquet)\b)|:row\s*\d+/i.test(locator)) {
    return /gate|cong/i.test(locator) ? 'Nguồn: Danh mục cống tổng hợp' : fallback;
  }
  return locator;
}
