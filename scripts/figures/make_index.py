"""Write outputs/thesis/figures/FIGURE_INDEX.html: one offline page (no server, no dependency) to browse, filter, copy captions and LaTeX of every figure.
Run after build_all.py. The page references the PNG/PDF/SVG files by relative path and embeds captions and metadata as JSON."""
import csv
import html
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / 'outputs/thesis/figures'
GROUP_LABEL = {'01_study_area': '01 Khu vực nghiên cứu', '02_data_inventory': '02 Kiểm kê dữ liệu', '03_data_quality': '03 Chất lượng dữ liệu', '04_coastal_water_level': '04 Mực nước ven biển',
               '05_tidal_propagation': '05 Truyền triều', '06_bathymetry': '06 Đáy sông', '07_temporal_forecasting': '07 Dự báo theo thời gian', '08_spatial_interpolation': '08 Nội suy không gian',
               '09_system_architecture': '09 Kiến trúc hệ thống', '10_webgis_interface': '10 Giao diện WebGIS', '11_limitations': '11 Giới hạn'}
MISSING = [
    ('Khoảng cách Euclid và khoảng cách theo mạng GRIT giữa các điểm neo', 'Chưa có bảng khoảng cách cặp neo đã khóa; cần tính từ station_location_v5 và routes_v1 (không tính trong đợt này).'),
    ('Phân bố các công trình cống thủy lợi trên bản đồ', 'Có danh mục cống (15 DB, 27 danh mục) nhưng tọa độ liên kết sông còn chờ chủ dự án duyệt; chưa vẽ để tránh coi là vị trí đã xác minh.'),
    ('So sánh cách tổng hợp giờ GTSM v2 và v3', 'Bằng chứng số (rmse 0,0003 m so với 0,15 m) có trong manifest nhưng bảng chuỗi 10 phút chưa được lưu vào kho; cần tải lại tệp 10 phút để vẽ.'),
    ('Scatter và histogram cấp điểm của chênh lệch cao trình Hull – PANGAEA, bản đồ chênh lệch', 'Chỉ có tóm tắt đã lưu (bed_datum_diagnostic.json); cần chạy lại bed_datum_diag.py từ hai nguồn gốc.'),
    ('Hồ sơ cao trình đáy hướng về Tân Châu', 'Tuyến routes_v1 chỉ đến Mỹ Thuận; chưa có tuyến lên Tân Châu.'),
    ('So sánh EC đo trực tiếp và EC quy đổi từ độ mặn; nhãn ngày trước/sau hiệu chỉnh; bản tin đăng lại', 'Dữ liệu có trong data/derived/ec_peak_events_20261201 và outputs/data_quality nhưng chưa dựng hình khoa học trong đợt này.'),
    ('Mặt cắt EC/độ mặn dọc tuyến từ dữ liệu thật', 'Hiện có trong giao diện (chế độ Ngày); chưa xuất thành hình tĩnh.'),
    ('Dự báo ngày V1–V5, feature importance, ablation, kiểm định giữa các mùa, điều kiện biên cửa sông', 'Kết quả nằm trong outputs/daily_research và docs/research; không dựng lại để không chạm tài sản đã khóa và protocol.'),
    ('ERD cấp nghiệp vụ PostgreSQL/PostGIS và sơ đồ quy trình dự báo chi tiết', 'Cần đọc schema thật từ thư mục sql/ và DB; chưa thực hiện.'),
    ('Phân bố lưu lượng theo mùa (histogram), ma trận độ phủ EC chi tiết hơn', 'Một phần có trong FIG-PROP-004 và FIG-DATA-003; chưa có hình riêng.'),
]


def main():
    rows = list(csv.DictReader((OUT / 'figure_catalog.csv').open(encoding='utf-8-sig', newline='')))
    caps = json.loads((OUT / 'captions.json').read_text(encoding='utf-8'))
    items = []
    for r in rows:
        c = caps.get(r['id'], {})
        items.append({**r, 'group_label': GROUP_LABEL.get(r['group'], r['group']), 'caption_vi': c.get('caption_vi', ''), 'method': c.get('method', ''), 'meaning': c.get('meaning', ''),
                      'findings': c.get('findings', ''), 'limits': c.get('limits', ''), 'refs': c.get('refs') or [], 'latex': c.get('latex', ''), 'defense': 'DEFENSE' in r['priority'].split('|')})
    data = json.dumps({'items': items, 'missing': [{'what': a, 'why': b} for a, b in MISSING]}, ensure_ascii=False).replace('</', '<\\/')
    page = TEMPLATE.replace('__DATA__', data)
    (OUT / 'FIGURE_INDEX.html').write_text(page, encoding='utf-8')
    print('index:', len(items), 'figures ->', OUT / 'FIGURE_INDEX.html')


TEMPLATE = r'''<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Thư viện hình luận văn · WebGIS Đồng Tháp (NỘI BỘ)</title>
<style>
:root{--bg:#fff;--ink:#14333d;--muted:#5c6f77;--rule:#dfe6e8;--acc:#0b4f6c;--warn:#9a3412;--card:#f7f9fa}
@media(prefers-color-scheme:dark){:root{--bg:#10191d;--ink:#e6eef1;--muted:#9db0b8;--rule:#2a3a40;--acc:#7cc4e4;--warn:#fdba74;--card:#17242a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "Be Vietnam Pro","Segoe UI",system-ui,sans-serif}
header{padding:20px clamp(16px,3vw,40px);border-bottom:1px solid var(--rule)}h1{margin:0 0 4px;font-size:1.4rem}
.banner{margin-top:8px;padding:8px 12px;border-left:4px solid var(--warn);background:var(--card);font-size:.9rem}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:end;padding:14px clamp(16px,3vw,40px);position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--rule);z-index:5}
.bar label{display:grid;gap:2px;font-size:.78rem;color:var(--muted)}.bar select,.bar input{min-height:34px;padding:0 8px;border:1px solid var(--rule);border-radius:8px;background:var(--bg);color:var(--ink);font:inherit}
.bar input[type=search]{min-width:220px}.count{margin-left:auto;font-size:.85rem;color:var(--muted)}
main{padding:18px clamp(16px,3vw,40px)}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px}
.card{border:1px solid var(--rule);border-radius:12px;overflow:hidden;background:var(--card);display:flex;flex-direction:column;cursor:pointer}.card:focus-visible{outline:3px solid var(--acc)}
.card img{width:100%;height:170px;object-fit:contain;background:#fff;border-bottom:1px solid var(--rule)}.card .t{padding:10px 12px;font-size:.9rem}.card .id{font-weight:700;color:var(--acc);font-size:.8rem}
.tags{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}.tag{font-size:.68rem;padding:1px 7px;border-radius:99px;border:1px solid var(--rule);color:var(--muted)}.tag.core{border-color:#0f766e;color:#0f766e}.tag.def{border-color:#8B5CF6;color:#8B5CF6}.tag.int{border-color:var(--warn);color:var(--warn)}
dialog{width:min(1100px,96vw);max-height:94vh;border:1px solid var(--rule);border-radius:14px;padding:0;background:var(--bg);color:var(--ink)}dialog::backdrop{background:rgba(0,0,0,.55)}
.dh{display:flex;justify-content:space-between;align-items:start;gap:12px;padding:14px 18px;border-bottom:1px solid var(--rule)}.dh h2{margin:0;font-size:1.05rem}
.db{padding:14px 18px;overflow:auto;max-height:calc(94vh - 70px)}.db img{width:100%;max-height:60vh;object-fit:contain;background:#fff;border:1px solid var(--rule);border-radius:8px}
dl{display:grid;grid-template-columns:150px 1fr;gap:6px 14px;margin:14px 0}dt{color:var(--muted);font-size:.85rem}dd{margin:0}
button,.btn{font:inherit;min-height:34px;padding:0 12px;border:1px solid var(--acc);border-radius:8px;background:transparent;color:var(--acc);cursor:pointer;text-decoration:none;display:inline-flex;align-items:center}
button.p{background:var(--acc);color:var(--bg)}pre{background:var(--card);border:1px solid var(--rule);padding:10px;border-radius:8px;overflow:auto;font-size:.8rem;white-space:pre-wrap}
.acts{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}.miss li{margin-bottom:6px}.status{color:var(--warn);font-size:.85rem}
</style></head><body>
<header><h1>Thư viện hình luận văn · WebGIS Đồng Tháp</h1>
<div>Mở trực tiếp bằng trình duyệt; không cần máy chủ hay thư viện. Mọi hình là NỘI BỘ (Private Data by Default).</div>
<div class="banner" role="note">Không commit, không đăng lên Internet khi chưa được chủ dự án duyệt. Hình dẫn xuất từ Hull (CC BY-NC-SA 4.0), Copernicus, FES2022b, MRC có thể mang giới hạn quyền sử dụng; PDF/SVG chứa dữ liệu vẽ nên cũng thuộc diện nội bộ. Quyền dùng trong báo cáo học thuật khác với quyền công bố báo cáo lên Internet.</div></header>
<div class="bar" role="search"><label>Tìm<input type="search" id="q" placeholder="tên, nguồn, từ khóa"></label>
<label>Nhóm<select id="fg"><option value="">Tất cả</option></select></label>
<label>Chương đề xuất<select id="fc"><option value="">Tất cả</option></select></label>
<label>Mức dùng<select id="fp"><option value="">Tất cả</option><option>CORE_THESIS</option><option>SUPPORTING</option><option>APPENDIX</option><option>DEFENSE</option><option>INTERNAL_RESEARCH</option><option>SUPERSEDED</option></select></label>
<label>Loại<select id="fk"><option value="">Tất cả</option><option value="plot">Biểu đồ / bản đồ</option><option value="diagram">Sơ đồ</option><option value="screenshot">Ảnh giao diện</option></select></label>
<label><span>Bộ 07/12</span><select id="fd"><option value="">Tất cả hình</option><option value="1">Chỉ hình cho buổi 07/12 (DEFENSE)</option></select></label><span class="count" id="n"></span></div>
<main><div class="grid" id="g"></div>
<section style="margin-top:28px"><h2>Hình còn thiếu dữ liệu hoặc bằng chứng</h2><ul class="miss" id="miss"></ul></section></main>
<dialog id="d"><div class="dh"><h2 id="dt"></h2><button id="x" aria-label="Đóng">Đóng</button></div><div class="db" id="db"></div></dialog>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);const $=id=>document.getElementById(id);
const uniq=a=>[...new Set(a)].sort();
for(const g of uniq(D.items.map(i=>i.group_label)))$('fg').add(new Option(g,g));
for(const c of uniq(D.items.map(i=>i.chapter)))$('fc').add(new Option(c,c));
$('miss').innerHTML=D.missing.map(m=>`<li><b>${esc(m.what)}</b><br><span class="status">${esc(m.why)}</span></li>`).join('');
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
function match(i){const q=$('q').value.trim().toLowerCase();
 if(q&&![i.id,i.title_vi,i.title_en,i.sources,i.keywords,i.caption_vi].join(' ').toLowerCase().includes(q))return false;
 if($('fg').value&&i.group_label!==$('fg').value)return false;if($('fc').value&&i.chapter!==$('fc').value)return false;
 if($('fp').value&&!i.priority.split('|').includes($('fp').value))return false;if($('fk').value&&i.kind!==$('fk').value)return false;
 if($('fd').value&&!i.defense)return false;return true}
function render(){const list=D.items.filter(match);$('n').textContent=`${list.length}/${D.items.length} hình`;
 $('g').innerHTML=list.map(i=>`<article class="card" tabindex="0" data-id="${i.id}"><img loading="lazy" src="${esc(i.png)}" alt="${esc(i.title_vi)}"><div class="t"><div class="id">${i.id}</div>${esc(i.title_vi)}<div class="tags">${i.priority.split('|').map(p=>`<span class="tag ${p==='CORE_THESIS'?'core':p==='DEFENSE'?'def':p==='INTERNAL_RESEARCH'?'int':''}">${p}</span>`).join('')}<span class="tag">${esc(i.kind)}</span></div></div></article>`).join('')}
['q','fg','fc','fp','fk','fd'].forEach(id=>$(id).addEventListener('input',render));
$('g').addEventListener('click',e=>{const c=e.target.closest('.card');if(c)open(c.dataset.id)});
$('g').addEventListener('keydown',e=>{if(e.key==='Enter'){const c=e.target.closest('.card');if(c)open(c.dataset.id)}});
function open(id){const i=D.items.find(x=>x.id===id);$('dt').textContent=`${i.id} · ${i.title_vi}`;
 const row=(k,v)=>v?`<dt>${k}</dt><dd>${esc(v)}</dd>`:'';
 $('db').innerHTML=`<img src="${esc(i.png)}" alt="${esc(i.title_vi)}"><div class="acts"><a class="btn" href="${esc(i.png)}" target="_blank">PNG 300 dpi</a><a class="btn" href="${esc(i.pdf)}" target="_blank">PDF vector</a><a class="btn" href="${esc(i.svg)}" target="_blank">SVG</a>${i.slide_png?`<a class="btn" href="${esc(i.slide_png)}" target="_blank">Bản slide</a>`:''}<button class="p" id="cc">Sao chép caption</button><button id="cl">Sao chép LaTeX</button></div><div class="status" id="cm"></div>
 <dl>${row('Tên tiếng Anh',i.title_en)}${row('Chú thích (caption)',i.caption_vi)}${row('Nguồn dữ liệu',i.sources)}${row('Phương pháp',i.method)}${row('Ý nghĩa',i.meaning)}${row('Phát hiện chính',i.findings)}${row('Giới hạn khoa học',i.limits)}${row('Chương phù hợp',i.chapter)}${row('Tài liệu cần trích',(i.refs||[]).join('; '))}${row('Mức dùng',i.priority.replaceAll('|',', '))}${row('Trạng thái công bố',i.publication_status)}${row('Script tạo hình',i.script)}${row('Dữ liệu đầu vào',i.inputs)}${row('Phiên bản nghiên cứu',i.research_version)}${row('Nguồn gốc hình',i.origin)}${row('Tạo lúc (UTC)',i.generated_at_utc)}</dl><h3>Đoạn LaTeX đề xuất</h3><pre>${esc(i.latex)}</pre>`;
 $('cc').onclick=()=>copy(`${i.title_vi}. ${i.caption_vi} Nguồn: ${i.sources}. Giới hạn: ${i.limits}`);$('cl').onclick=()=>copy(i.latex);
 $('d').showModal()}
async function copy(t){try{await navigator.clipboard.writeText(t);$('cm').textContent='Đã sao chép.'}catch{const a=document.createElement('textarea');a.value=t;document.body.append(a);a.select();document.execCommand('copy');a.remove();$('cm').textContent='Đã sao chép.'}}
$('x').onclick=()=>$('d').close();$('d').addEventListener('click',e=>{if(e.target===$('d'))$('d').close()});render();
</script></body></html>'''


if __name__ == '__main__':
    main()
