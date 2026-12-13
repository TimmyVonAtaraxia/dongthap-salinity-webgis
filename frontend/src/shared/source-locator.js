// "PDF page 2, Phụ lục III, row 1" reads as "Nguồn: Danh mục cống, trang 2"; the stored text is not changed.
export function sourceLocatorText(locator) {
  const page = /^PDF page (\d+)/i.exec(locator || '');
  return page ? `Nguồn: Danh mục cống, trang ${page[1]}` : locator || '';
}
