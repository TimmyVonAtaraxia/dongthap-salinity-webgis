"""Public source adapters; bounded requests, raw evidence, no historical backdating."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time
import unicodedata
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests

from scripts.live.collect_live import ROOT, read_rows, stamp, utcnow, write_rows

SOURCES=('tiengiang','nambo','mrc','openmeteo','cmems')
_last_request=0.


def get(url,folder,manifest,*,method='GET',**kwargs):
    global _last_request
    time.sleep(max(0,1.05-(time.monotonic()-_last_request)))
    _last_request=time.monotonic()
    with requests.request(method,url,timeout=(10,25),stream=True,**kwargs) as response:
        if response.status_code in (401,403) or 'captcha' in response.headers.get('location','').lower():
            raise ValueError(f'Access restricted ({response.status_code}); manual source review required')
        content=bytearray()
        for block in response.iter_content(65536):
            content.extend(block)
            if len(content)>25_000_000: raise ValueError('Source response exceeds 25 MB budget')
        path=folder/'raw'/f'{len(manifest["files"]):04d}.bin'
        path.write_bytes(content)
        manifest['files'].append(dict(file=path.relative_to(folder).as_posix(),url=response.url,
                                     retrieved_at_utc=stamp(utcnow()),http_status=response.status_code,
                                     sha256=hashlib.sha256(content).hexdigest(),bytes=len(content)))
        response.raise_for_status()
        return bytes(content),path,manifest['files'][-1]['retrieved_at_utc']


def row(station,day,agg,value,source,path,index,when):
    return dict(station=station,observation_date=day,observation_time_local='',aggregation=agg,
                ec_mS_m=float(value),source_id=source,source_file=path.relative_to(ROOT).as_posix(),
                source_row=index,retrieved_at_utc=when)


def tiengiang(since,now,folder,manifest):
    SEARCH=('http://thuyloitiengiang.vn/tim-kiem?p_p_id=IPORTALSEARCHWEB_INSTANCE_yvfi'
            '&p_p_lifecycle=2&p_p_state=normal&p_p_mode=view&p_p_resource_id=searchArticle&p_p_cacheability=cacheLevelPage')
    ARTICLE='http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id={}'
    DATE_RE=re.compile(r'ngày\s+(\d{1,2})/(\d{1,2})/(20\d{2})',re.I)
    from scripts.normalize_tiengiang_dry_bulletins_20261129 import extract_newer
    raw,_,_=get(SEARCH,folder,manifest,method='POST',data={'keyword':'mặn','dirs':''})
    items=json.loads(raw)['data']
    history=[];failed=[]
    for path in (ROOT/'data/live/tiengiang').glob('*/manifest.json'):
        prior=json.loads(path.read_text(encoding='utf-8'))
        history.extend(prior.get('article_ids',[]));failed.extend(prior.get('failed_article_ids',[]))
    latest=max(map(int,history),default=0)
    targets=[]
    for item in items:
        match=DATE_RE.search(item.get('name',''))
        if not match or 'Báo cáo tình hình mặn' not in item.get('name',''): continue
        day,month,year=map(int,match.groups())
        issued=datetime(year,month,day).date()
        recent=set(sorted(map(int,history))[-5:])
        if issued>=since and (int(item['id'])>=latest or int(item['id']) in recent or str(item['id']) in failed): targets.append((item,issued))
    rows=[];manifest['article_ids']=[]
    for item,issued in sorted(targets,key=lambda pair:int(pair[0]['id']))[-60:]:
        try:
            raw,path,when=get(ARTICLE.format(item['id']),folder,manifest)
        except Exception as exc:
            manifest.setdefault('failed_article_ids',[]).append(str(item['id']))
            manifest['errors'].append({'article_id':str(item['id']),'error':str(exc)})
            continue
        report=dict(report_date=issued.isoformat(),createdDate=item.get('createdDate',''),url=ARTICLE.format(item['id']))
        soup=BeautifulSoup(raw,'html.parser')
        extracted=[r for table in soup.find_all('table') for r in extract_newer(table,report)]
        for index,r in enumerate(extracted,2):
            if not r['observation_time']: continue
            agg=r['aggregation_type'].replace('tidal_peak_sáng','tidal_peak_am').replace('tidal_peak_chiều','tidal_peak_pm')
            rows.append(row(r['station_id'].removeprefix('TG_'),r['observation_time'][:10],agg,
                            float(r['value'])/0.0064,'tiengiang',path,index,when))
        manifest['article_ids'].append(str(item['id']))
        # Publish normalized successes before advancing the persisted cursor.
        from scripts.live.collect_live import EC_COLUMNS
        write_rows(folder/'normalized.csv',rows,EC_COLUMNS)
        (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return rows,[]


def nambo_links(raw,base):
    soup=BeautifulSoup(raw,'html.parser')
    return list(dict.fromkeys(urljoin(base,a['href']) for a in soup.select('a[href]')
                if ('mặn' in a.get_text(' ',strip=True).lower() or re.search(r'(?:ma-n|man)',a['href'],re.I))
                and re.search(r'/\d{4,}-',a['href'])))


def nambo(since,now,folder,manifest):
    from scripts.normalize_kttv_nam_bo_salinity_20261129 import extract,SEARCH
    from pypdf import PdfReader
    import io
    raw,_,_=get(SEARCH,folder,manifest,params={'searchword':'xâm nhập mặn','searchphrase':'all','limit':50})
    links=nambo_links(raw,SEARCH)[:30]
    rows=[];forecast=[];seen_pdfs=set()
    manifest['discovered_articles']=len(links)
    for link in links:
        html,_,_=get(link,folder,manifest)
        for a in BeautifulSoup(html,'html.parser').select('a[href]'):
            url=urljoin(link,a['href']);match=re.search(r'_(20\d{6})_1530\.pdf',url,re.I)
            if not match: continue
            issued=datetime.strptime(match[1],'%Y%m%d').date()
            if issued<since: continue
            if url in seen_pdfs: continue
            seen_pdfs.add(url)
            pdf,path,when=get(url,folder,manifest)
            text=unicodedata.normalize('NFC','\n'.join(p.extract_text(extraction_mode='layout') or '' for p in PdfReader(io.BytesIO(pdf)).pages))
            observed,predicted,errors=extract(text,issued,url)
            manifest['errors'].extend(errors)
            for i,r in enumerate(observed,2): rows.append(row(r['station_id'],r['observation_time'][:10],'period_max',float(r['value'])/0.0064,'nambo',path,i,when))
            forecast.extend(predicted)
    if forecast: write_rows(folder/'bulletin_forecasts.csv',forecast,sorted(set().union(*(r.keys() for r in forecast))))
    return rows,[]


def mrc(since,now,folder,manifest):
    MRC='https://timeseries.api.mrcmekong.org/api/v1/ts/data/timeSeriesCorrectedData'
    INVENTORY=Path(__file__).with_name('mrc_series.json')
    import pandas as pd
    inventory=json.loads(INVENTORY.read_text(encoding='utf-8'))
    features=[];rows=[]
    targets={'019803':('TAN_CHAU',{'Water Level','Conductivity'}),'019804':('MY_THUAN',{'Conductivity'}),
             '019805':('MY_THO',{'Conductivity'}),'985203':('VAM_KENH',{'Water Level'}),
             '014901':('KRATIE',{'Discharge'})}
    for sensor in inventory:
        code=sensor.get('stationCode')
        if code not in targets or sensor.get('parameter') not in targets[code][1]: continue
        station=targets[code][0];parameter=sensor['parameter']
        start='2024-01-01' if parameter=='Conductivity' else since.isoformat()
        try:
            raw,path,when=get(f'{MRC}/{sensor["uniqueId"]}',folder,manifest,params={'sd':start+'T00:00:00Z','ed':stamp(now)})
            document=json.loads(raw)
            points=document.get('Points',[])
            daily={}
            for i,p in enumerate(points,2):
                value=p.get('Value',{}).get('Numeric')
                if value is None: continue
                timestamp=pd.Timestamp(p['Timestamp'])
                timestamp=timestamp.tz_localize('UTC') if timestamp.tzinfo is None else timestamp
                day=timestamp.tz_convert('Asia/Ho_Chi_Minh').date().isoformat()
                if parameter=='Conductivity':
                    unit=sensor.get('unit','')
                    factor=0.1 if unit in ('µS/cm','μS/cm','uS/cm') else 1 if unit=='mS/m' else None
                    if factor is None: raise ValueError(f'Unverified EC unit: {unit}')
                    rows.append(row(station,day,'spot',float(value)*factor,'mrc',path,i,when))
                else: daily.setdefault(day,[]).append(float(value))
            for day,values in daily.items():
                features.append(dict(station=station,date_local=day,variable='discharge_m3s' if parameter=='Discharge' else 'level_m',value=sum(values)/len(values),n=len(values),retrieved_at_utc=when,source_file=path.relative_to(ROOT).as_posix(),source_id='mrc',series_id=sensor['uniqueId'],series_label=sensor['label'],unit=sensor['unit']))
        except Exception as exc: manifest['errors'].append({'station':station,'parameter':parameter,'error':str(exc)})
    return rows,features


def openmeteo(since,now,folder,manifest):
    raw,path,when=get('https://api.open-meteo.com/v1/forecast',folder,manifest,params={
        'latitude':10.2635,'longitude':106.7504,'hourly':'wind_speed_10m,pressure_msl',
        'timezone':'Asia/Ho_Chi_Minh','wind_speed_unit':'ms','forecast_days':8})
    doc=json.loads(raw);hourly=doc['hourly'];daily={}
    for i,token in enumerate(hourly['time']):
        day=token[:10];daily.setdefault(day,{'wind':[],'pressure':[]})
        for name,key in [('wind','wind_speed_10m'),('pressure','pressure_msl')]:
            if hourly[key][i] is not None: daily[day][name].append(hourly[key][i])
    features=[]
    for day,vals in daily.items():
        for variable,key in [('wind_max_t','wind'),('msl_t','pressure')]:
            if len(vals[key])!=24: continue
            value=max(vals[key]) if key=='wind' else sum(vals[key])/24
            features.append(dict(date_local=day,variable=variable,value=value,source_id='openmeteo_forecast',retrieved_at_utc=when,source_file=path.relative_to(ROOT).as_posix()))
    manifest['units']=doc.get('hourly_units')
    return [],features


def cmems(since,now,folder,manifest):
    import copernicusmarine as marine
    import xarray as xr
    from datetime import timedelta
    query=dict(dataset_id='cmems_mod_glo_phy-so_anfc_0.083deg_P1D-m',variables=['so'],
               minimum_longitude=106.78,maximum_longitude=106.78,minimum_latitude=10.2635,
               maximum_latitude=10.2635,minimum_depth=0,maximum_depth=1,
               start_datetime=max(since,now.date()-timedelta(days=8)).isoformat(),end_datetime=now.date().isoformat())
    estimate=marine.subset(**query,dry_run=True,disable_progress_bar=True)
    manifest['dry_run']=str(estimate)
    if estimate.file_size is None or estimate.file_size*1_000_000 > 500_000_000:
        raise ValueError('Missing or excessive CMEMS dry-run size; owner review required')
    manifest['estimated_bytes']=estimate.file_size*1_000_000
    marine.subset(**query,output_directory=str(folder/'raw'),output_filename='so.nc',disable_progress_bar=True)
    path=folder/'raw/so.nc';when=stamp(utcnow())
    manifest['files'].append(dict(file='raw/so.nc',sha256=hashlib.sha256(path.read_bytes()).hexdigest(),retrieved_at_utc=when,url=query['dataset_id']))
    features=[]
    with xr.open_dataset(path) as ds:
        series=ds.so.mean([d for d in ds.so.dims if d!='time']).to_series().dropna()
        for day,value in series.items(): features.append(dict(date_local=str(day)[:10],variable='so_offshore_t1',value=float(value),source_id=query['dataset_id'],retrieved_at_utc=when,source_file=path.relative_to(ROOT).as_posix()))
    return [],features


def fetch_source(source,since,now,folder,manifest):
    return globals()[source](since,now,folder,manifest)
