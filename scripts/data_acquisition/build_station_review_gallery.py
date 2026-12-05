"""STATION_REVIEW.html v3 — entity-centred, offline, internal. Reads station_entities.json only (single source with the
CSV tables). One block per ENTITY (not per coordinate); coordinates are listed as location candidates with role.
Decisions are exported with concrete candidate_id + reason; nothing is applied anywhere.
"""
import html
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
OUT = R5 / 'STATION_REVIEW.html'

data = json.loads((R5 / 'station_entities.json').read_text(encoding='utf-8'))
ents, cands, series, rels = data['entities'], data['candidates'], data['series'], data['relations']
sem = {r['metric']: r['value'] for r in data['semantics']}

def esc(x):
    return html.escape(str(x if x is not None else ''))


def svg_for(entity_id):
    pts = [c for c in cands if c['entity_id'] == entity_id]
    lats = [float(c['lat']) for c in pts]
    lons = [float(c['lon']) for c in pts]
    lat0 = sum(lats) / len(lats)
    kx = 111.195 * math.cos(math.radians(lat0))
    ky = 111.195
    xs = [(lon - min(lons)) * kx for lon in lons]
    ys = [(max(lats) - lat) * ky for lat in lats]
    span = max(max(xs), max(ys), 0.5)
    W, H, pad = 360, 200, 28
    scale = (min(W, H) - 2 * pad) / span
    parts = [f'<svg viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="Sơ đồ vị trí tương đối {esc(entity_id)}">',
             f'<rect width="{W}" height="{H}" fill="#f7f9fb" stroke="#cfd6dd"/>']
    for c, x, y in zip(pts, xs, ys):
        cx, cy = pad + x * scale, pad + y * scale
        role, link = c['coord_role'], c['link_status']
        if role == 'REPRESENTATIVE':
            shape = f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7" fill="#2e7d32" stroke="#124d16" stroke-width="2"/>'
        elif role == 'REJECTED':
            shape = (f'<path d="M{cx-5:.1f} {cy-5:.1f}L{cx+5:.1f} {cy+5:.1f}M{cx-5:.1f} {cy+5:.1f}L{cx+5:.1f} {cy-5:.1f}" '
                     f'stroke="#c62828" stroke-width="2.5"/>')
        elif link == 'UNVERIFIED_CANDIDATE':
            shape = f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="6" fill="none" stroke="#b26a00" stroke-width="2.5"/>'
        else:
            shape = f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="#1565c0"/>'
        label = c['candidate_id'].split(':', 1)[-1][:22]
        parts.append(shape + f'<text x="{cx+9:.1f}" y="{cy+4:.1f}" font-size="9" fill="#333">{esc(label)}</text>')
    bar_km = 1 if span <= 8 else (5 if span <= 40 else 10)
    parts.append(f'<line x1="{pad}" y1="{H-10}" x2="{pad+bar_km*scale:.1f}" y2="{H-10}" stroke="#333" stroke-width="2"/>'
                 f'<text x="{pad}" y="{H-14}" font-size="9">{bar_km} km (sơ đồ tương đối, không phải bản đồ nền)</text></svg>')
    return ''.join(parts)


def entity_block(e, decision=False):
    eid = e['entity_id']
    mine = [c for c in cands if c['entity_id'] == eid]
    ser = [s for s in series if s['entity_id'] == eid]
    h = [f'<section class="entity" data-entity-id="{esc(eid)}"><h3>{esc(e["vn_name"])} <small>({esc(eid)})</small></h3>',
         f'<div class="meta">Nhánh: {esc(e["branch"])} {esc(e.get("branch_note",""))} · Quan hệ danh tính: <b>{esc(e["identity_status"])}</b> · '
         f'Tọa độ đại diện: <b>{esc(e["representative_candidate_id"] or "chưa chọn")}</b> '
         f'({esc(e["representative_lat"])}, {esc(e["representative_lon"])}; chất lượng nguồn {esc(e["representative_quality"])} — không nâng cấp) · '
         f'Ứng viên vị trí neo (nghiên cứu, chưa xác minh): <b>{esc(e["anchor_precision"])}</b>'
         f'{" — " + esc(e["anchor_block_reasons"]) if e["anchor_block_reasons"] else ""}</div>',
         svg_for(eid),
         '<table><tr><th>Candidate ID</th><th>Vai trò</th><th>Chất lượng</th><th>Vị trí</th><th>Cách đại diện</th><th>Quan hệ</th><th>Căn cứ</th></tr>']
    for c in mine:
        h.append(f'<tr data-candidate-id="{esc(c["candidate_id"])}" class="role-{esc(c["coord_role"])}">'
                 f'<td>{esc(c["candidate_id"])}</td><td>{esc(c["coord_role"])}{" · " + esc(c["link_status"]) if c["link_status"] else ""}</td>'
                 f'<td>{esc(c["coord_quality"])}</td><td>{esc(c["lat"])}, {esc(c["lon"])}</td>'
                 f'<td>{esc(c["distance_to_representative_km"])} km</td><td>{esc(c["identity_relation_to_representative"])}</td>'
                 f'<td>{esc(c["reason"])}</td></tr>')
    h.append('</table>')
    if ser:
        h.append('<div class="meta"><b>Chuỗi dữ liệu liên quan</b> (liên kết theo tên/mã, không theo tọa độ): ' +
                 '; '.join(esc(f'{s["series_id"]} [{s["link_basis"]}]') for s in ser) + '</div>')
    h.append(f'<div class="meta"><b>Vị trí lấy mẫu được tài liệu xác nhận:</b> {esc(e["documented_sampling_locations"])}'
             f' · <b>Ghi chú:</b> {esc(e["note"])}</div>')
    if decision:
        opts = ''.join(f'<option value="{esc(c["candidate_id"])}">{esc(c["candidate_id"])}</option>' for c in mine)
        h.append(f'<div class="decide" data-entity="{esc(eid)}"><label>Quyết định <select class="dec">'
                 '<option value="UNRESOLVED">UNRESOLVED (giữ nguyên)</option>'
                 '<option value="ACCEPT_CANDIDATE">ACCEPT_CANDIDATE</option>'
                 '<option value="KEEP_MULTIPLE_LOCATIONS">KEEP_MULTIPLE_LOCATIONS</option>'
                 '<option value="REJECT_MATCH">REJECT_MATCH</option></select></label> '
                 f'<label>Ứng viên <select class="cand">{opts}</select></label> '
                 '<label>Lý do <input class="why" size="50" placeholder="bắt buộc khi ACCEPT_CANDIDATE"></label></div>')
    h.append('</section>')
    return ''.join(h)


def section(title, items, decision=False, note=''):
    if not items:
        return ''
    return (f'<h2>{esc(title)} ({len(items)})</h2><p class="meta">{esc(note)}</p>' +
            ''.join(entity_block(e, decision) for e in items))


already = [e for e in ents if e['anchor_precision'] == 'APPROVED_V5']
mt = [e for e in ents if int(e['documented_sampling_locations']) > 0]
unresolved = [e for e in ents if e['identity_status'] == 'UNRESOLVED_IDENTITY']
merged = [e for e in ents if e['identity_status'] in ('CONFIRMED_MATCH', 'PROBABLE_MATCH') and e not in already]
single = [e for e in ents if e not in already + mt + unresolved + merged]

sem_rows = ''.join(f'<tr><td>{esc(r["metric"])}</td><td><b>{esc(r["value"])}</b></td><td>{esc(r["definition"])}</td></tr>' for r in data['semantics'])
rel_rows = ''.join(f'<tr><td>{esc(r["entity_a"])}</td><td>{esc(r["entity_b"])}</td><td>{esc(r["relation"])}</td><td>{esc(r["evidence"])}</td></tr>' for r in rels)

page = f"""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<title>STATION_REVIEW — thực thể trạm (nội bộ)</title>
<style>
body{{font-family:system-ui,Arial,sans-serif;max-width:1100px;margin:20px auto;padding:0 14px;color:#1a1a1a}}
h2{{border-bottom:2px solid #333;margin-top:30px}} h3{{margin:0 0 6px}} .warn{{background:#fff3cd;border:1px solid #e0b000;padding:8px 12px;border-radius:6px}}
.entity{{border:1px solid #ccc;border-radius:8px;padding:10px 14px;margin:12px 0}} table{{border-collapse:collapse;width:100%;font-size:12px;margin:6px 0}}
td,th{{border:1px solid #ddd;padding:3px 6px;text-align:left;vertical-align:top}} .meta{{font-size:12px;color:#444;margin:4px 0}}
.role-REJECTED td{{background:#fdecea}} .role-REPRESENTATIVE td{{background:#e8f5e9}} #export{{position:sticky;bottom:0;background:#fff;border-top:2px solid #333;padding:8px 0}}
.legend span{{margin-right:14px}}
</style></head><body>
<h1>STATION_REVIEW — thực thể trạm và tọa độ ứng viên (nội bộ, read-only)</h1>
<div class="warn">Một trạm = một thực thể; nhiều tọa độ chỉ là <i>location candidates</i>. Tọa độ REJECTED/PENDING không tự tạo trạm mới.
Chất lượng tọa độ nguồn không bị nâng cấp khi được chọn làm đại diện nghiên cứu. Không tự áp dụng vào hệ thống; không công khai.</div>
<p class="legend meta"><span>● xanh lá = đại diện</span><span>● xanh dương = ứng viên khác</span><span>○ cam = chưa xác minh</span><span>✕ đỏ = bị loại</span></p>
<h2>Thống kê (đếm đúng ngữ nghĩa — tọa độ ≠ trạm)</h2>
<table id="semantics"><tr><th>Chỉ số</th><th>Giá trị</th><th>Định nghĩa</th></tr>{sem_rows}</table>
{section('Quyết định đã tồn tại từ v5 (giữ nguyên, không duyệt lại)', already, note='Đại diện đã được owner duyệt; tọa độ REJECTED chỉ là ứng viên bị loại.')}
{section('Đã hợp nhất ở lớp nghiên cứu (CONFIRMED/PROBABLE)', merged, note='Một thực thể, nhiều tọa độ nguồn; không cần owner duyệt từng tọa độ lệch nhỏ.')}
{section('Một thực thể, một tọa độ ứng viên đại diện', single)}
{section('Tách riêng có căn cứ tài liệu (mã điểm lấy mẫu độc lập)', mt, note='Điểm có mã lấy mẫu độc lập được tài liệu xác nhận.')}
{section('Cần owner quyết định', unresolved, decision=True, note='Nhóm ứng viên chưa xác minh: chưa chọn tọa độ chính, không tính neo.')}
<h2>Quan hệ giữa các thực thể</h2><table><tr><th>A</th><th>B</th><th>Quan hệ</th><th>Căn cứ</th></tr>{rel_rows}</table>
<div id="export"><button onclick="exp('json')">Xuất quyết định (JSON)</button> <button onclick="exp('csv')">Xuất quyết định (CSV)</button>
<span id="msg" class="meta"></span></div>
<script>
function collect(){{
  const out=[]; let bad=null;
  document.querySelectorAll('.decide').forEach(d=>{{
    const decision=d.querySelector('.dec').value, cand=d.querySelector('.cand').value, why=d.querySelector('.why').value.trim();
    if(decision==='ACCEPT_CANDIDATE' && (!cand || !why)) bad=d.dataset.entity;
    out.push({{entity_id:d.dataset.entity, decision:decision, candidate_id: decision==='ACCEPT_CANDIDATE'?cand:'', reason:why}});
  }});
  return {{out,bad}};
}}
function exp(kind){{
  const {{out,bad}}=collect();
  if(bad){{document.getElementById('msg').textContent='ACCEPT_CANDIDATE cần chọn ứng viên và ghi lý do: '+bad;return;}}
  let text,name;
  if(kind==='json'){{text=JSON.stringify(out,null,2);name='station_review_decisions.json';}}
  else{{text='entity_id,decision,candidate_id,reason\\n'+out.map(r=>[r.entity_id,r.decision,r.candidate_id,r.reason].map(v=>'"'+String(v).replace(/"/g,'""')+'"').join(',')).join('\\n');name='station_review_decisions.csv';}}
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{{type:'text/plain;charset=utf-8'}}));a.download=name;document.body.appendChild(a);a.click();a.remove();
  document.getElementById('msg').textContent='Đã xuất '+name+' — chưa áp dụng vào dữ liệu.';
}}
</script></body></html>"""

OUT.write_text(page, encoding='utf-8')
n_blocks = page.count('class="entity"')
n_rows = page.count('data-candidate-id=')
print(f'wrote {OUT}: {n_blocks} entity blocks, {n_rows} candidate rows')
