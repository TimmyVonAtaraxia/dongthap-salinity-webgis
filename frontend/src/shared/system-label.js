// River-system codes stay in the API and CSV; people see the name.
const SYSTEMS = { CUA_TIEU_SONG_TIEN: 'Cửa Tiểu (sông Tiền)', HAM_LUONG: 'Hàm Luông', CUA_DAI: 'Cửa Đại' };
export const systemLabel = code => SYSTEMS[code] || code || '—';
