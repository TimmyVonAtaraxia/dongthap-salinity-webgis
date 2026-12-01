"""Bounded public-source discovery; unknown capabilities never count as verified."""
from pathlib import Path
import json
import sys
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from bs4 import BeautifulSoup
from scripts.live.collect_live import stamp,utcnow
from scripts.live.sources import get

CANDIDATES=[
 ('Bến Tre','https://pclb.bentre.gov.vn/','Ban chỉ huy PCTT Bến Tre','Bình Đại, Sơn Đốc, An Thuận; Cửa Đại/Hàm Luông/Cổ Chiên'),
 ('Bến Tre','https://snnptnt.bentre.gov.vn/','Sở NN&PTNT Bến Tre','Bình Đại, Sơn Đốc, An Thuận'),
 ('Trà Vinh','https://snnptnt.travinh.gov.vn/','Sở NN&PTNT Trà Vinh','Cổ Chiên; trạm cụ thể cần kiểm'),
 ('Vĩnh Long','https://snnptnt.vinhlong.gov.vn/','Sở NN&PTNT Vĩnh Long','Sông Tiền/Cổ Chiên; trạm cụ thể cần kiểm'),
 ('Long An','https://pctt.longan.gov.vn/','PCTT Long An','Vàm Cỏ; ngoài trục Cửa Tiểu/Cửa Đại'),
 ('Quốc gia','https://thuyloivietnam.vn/','Cổng thủy lợi Việt Nam','Trạm theo bản tin/tỉnh'),
 ('Quốc gia','https://www.thuyloivietnam.vn/','Cổng thủy lợi Việt Nam (www)','Trạm theo bản tin/tỉnh'),
 ('Bến Tre','https://dost-bentre.gov.vn/','Cổng khoa học công nghệ Bến Tre','Bản tin mặn địa phương; trạm cần xác minh'),
 ('Vĩnh Long','https://snnmt.vinhlong.gov.vn/','Sở Nông nghiệp và Môi trường Vĩnh Long','Cửa Đại/Hàm Luông/Cổ Chiên; trạm cần xác minh'),
 ('Quốc gia','https://phongchongthientai.mard.gov.vn/','Cục quản lý đê điều và PCTT','Trạm theo bản tin/tỉnh'),
]


def qualifies(evidence):
    return all(evidence.get(k) is True for k in ('axis','machine','daily'))


def search_leads(raw):
    from xml.etree import ElementTree
    return [{'title':item.findtext('title',''), 'url':item.findtext('link','')}
            for item in ElementTree.fromstring(raw).findall('.//item')[:5]]


def main():
    folder=ROOT/'data/live/alternative_probe'/utcnow().strftime('%Y%m%dT%H%M%S%fZ')
    (folder/'raw').mkdir(parents=True)
    manifest=dict(retrieved_at_utc=stamp(utcnow()),files=[],errors=[],candidates=[])
    # Search feeds supplement direct official portal probes; results remain untrusted leads.
    searches={}
    for region in ('Bến Tre','Trà Vinh','Vĩnh Long','Long An'):
        try:
            raw,_,_=get('https://www.bing.com/search',folder,manifest,params={'q':f'bản tin độ mặn {region} Bình Đại Sơn Đốc quan trắc','format':'rss'})
            searches[region]=search_leads(raw)
        except Exception as exc: manifest['errors'].append({'search':region,'error':str(exc)})
    manifest['search_leads']=searches
    # Do not promote unrelated search-feed results as salinity source leads.
    relevant={region:[r for r in leads if any(token in (r['title']+' '+r['url']).lower()
              for token in ('mặn','salinity','xam-nhap','do-man','bentre.gov','travinh.gov','vinhlong.gov','longan.gov'))]
              for region,leads in searches.items()}
    for region,url,agency,stations in CANDIDATES:
        record=dict(region=region,url=url,agency=agency,stations=stations,axis=False if region=='Long An' else None,
                    machine=None,daily=None,archive=None,unit='chưa xác minh',terms='chưa xác minh',status='UNVERIFIED')
        try:
            raw,path,when=get(url,folder,manifest)
            soup=BeautifulSoup(raw,'html.parser')
            record.update(title=soup.title.get_text(' ',strip=True) if soup.title else '',retrieved_at_utc=when,
                          evidence_file=path.relative_to(ROOT).as_posix(),status='PORTAL_REACHABLE')
            from urllib.parse import urljoin
            links=[urljoin(url,a['href']) for a in soup.select('a[href]') if any(word in a.get_text(' ',strip=True).lower() for word in ('mặn','xâm nhập'))]
            record['salinity_links']=list(dict.fromkeys(links))[:4]
            record['formats_visible']='HTML portal; salinity table not yet verified'
            for link in record['salinity_links'][:2]:
                if urlparse(link).hostname!=urlparse(url).hostname: continue
                try:
                    body,child,_=get(link,folder,manifest)
                    record.setdefault('article_evidence',[]).append(child.relative_to(ROOT).as_posix())
                except Exception as exc: manifest['errors'].append({'url':link,'error':str(exc)})
        except Exception as exc: record['error']=str(exc)
        record['qualified']=qualifies(record)
        manifest['candidates'].append(record)
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    lines=['# Nguồn bản tin mặn công khai lân cận','',f'Kiểm truy cập: {manifest["retrieved_at_utc"]}.',
           f'Bằng chứng HTTP, search leads và SHA-256: [{folder.name}](../{folder.relative_to(ROOT).as_posix()}/manifest.json).',
           '', 'Các tên cơ quan và trạm dưới đây là đầu mối cần xác minh sau thay đổi cổng hành chính; HTTP 200 ở trang chủ chưa chứng minh bản tin dùng được.',
           '', '| Vùng | URL / cơ quan | Trạm/nhánh cần kiểm | Tần suất | Đơn vị / định dạng | Kho mùa trước | Điều khoản | Kết quả |',
           '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for r in manifest['candidates']:
        lines.append(f'| {r["region"]} | [{r["agency"]}]({r["url"]}) | {r["stations"]} | Chưa xác minh hằng ngày | {r["unit"]}; {r.get("formats_visible","chưa đọc được bảng/PDF")} | Chưa xác minh | {r["terms"]} | {r["status"]}: {r.get("error",r.get("title",""))} |')
    lines += ['', 'Chấm điểm (a) đúng trục Cửa Tiểu/Cửa Đại, (b) có bảng máy đọc được, (c) kho ≥1 mùa, (d) ra hằng ngày. '
              'Chỉ bằng chứng xác nhận mới tính điểm; chưa xác minh không tính đạt. Long An/Vàm Cỏ không đạt (a). '
              'Chưa có nguồn mới chứng minh đồng thời (a)+(b)+(d), nên 0/2 adapter mới được bật. '
              'Không thêm alias hoặc tọa độ suy đoán. Tiếp tục Tiền Giang làm nguồn chính; Nam Bộ period_max giữ riêng khỏi đỉnh ngày. '
              'Các leads tìm kiếm chưa được coi là nguồn đã xác nhận. Không đổi danh sách trạm protocol.']
    for region,leads in relevant.items():
        lines += ['',f'## Leads tìm kiếm {region}']+[f'- [{r["title"]}]({r["url"]})' for r in leads if r['url'].startswith('https://')]
        if not leads: lines.append('Feed tìm kiếm không trả lead mặn liên quan; không dùng kết quả đó làm bằng chứng nguồn.')
    (ROOT/'docs/research/nguon_ban_tin_man_cong_khai.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(folder.relative_to(ROOT))


if __name__=='__main__': main()
