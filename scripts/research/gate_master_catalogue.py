"""Unified master list of candidate structure records with source crosswalk. Read-only on every source.

Nothing is deleted or merged for good: one row per source record, with its candidate structure id, a category that
follows only what the source document states, and name-quality flags found by string checks.
Outputs: outputs/gate_reconciliation_20261205/{gate_master_catalogue.csv,gate_source_crosswalk.csv,
gate_catalogue_summary.json}
"""
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pandas as pd
import gate_reconciliation as rec

OUT = ROOT / 'outputs/gate_reconciliation_20261205'
LEGACY_ENCODING = re.compile(r'[¤§¸µ¶·©®«¬®Ðð]|Cèng|\xad')
ABBREVIATION = re.compile(r'\b(THT|HTX|TL|ĐN|TDA|UBND|PĐ|PH|TN|TB|AP|MH|NVT|TCS|PC|HT|TNĐ)\b')


def category(name):
    """Category from the wording of the record. The annex is a culvert list; works and groups are not single structures."""
    plain = ' '.join(name.lower().split())
    bare = plain.lstrip('() ')
    if re.match(r'(duy tu|sửa|sữa|nâng cấp)', bare):
        return 'HANG_MUC_SUA_CHUA_NANG_CAP'
    if re.match(r'hệ thống', bare) or re.search(r'\(\s*\d{2}\s*cái|\d{2}\s+cống', plain) or '+' in plain and 'cống' in plain:
        return 'CUM_NHIEU_CONG'
    if re.search(r'c[oóố]+n+g', bare) or bare.startswith('công'):
        return 'CONG_THEO_PHU_LUC'
    return 'CONG_THEO_PHU_LUC_TEN_KHONG_GHI_LOAI'


def name_flags(name):
    flags = []
    if LEGACY_ENCODING.search(name):
        flags.append('LOI_MA_HOA')
    if re.search(r'cốn?g(hở|tròn|ngầm|hộp)|[a-zà-ỹ]{18,}', name.lower()):
        flags.append('DINH_CHU')
    if re.search(r'c{2}ố{2}n|côống|coáng|coống|cổng|^công', name.lower()):
        flags.append('NGHI_SAI_CHINH_TA')
    if ABBREVIATION.search(name):
        flags.append('VIET_TAT')
    if 'cống' not in name.lower():
        flags.append('TEN_KHONG_CO_TU_CONG')
    if re.search(r'trạm bơm|\btb\b', name.lower()):
        flags.append('CO_NHAC_TRAM_BOM')
    return flags


def key(name):
    text = unicodedata.normalize('NFC', name.lower())
    return ' '.join(re.sub(r'[^\w]+', ' ', text).split())


def main():
    catalog_df, database, master, review, evidence, osm = rec.load()
    entities, catalog, users, master_by_id = rec.build_entities(catalog_df, database, master, review)
    structure = {member: e['gate_id'] for e in entities for member in e['members']}
    pl3 = master[master.record_id.str.startswith('PL3')]
    attributes = ['gate_name', 'legacy_area', 'aperture_m', 'length_m', 'year_built', 'bottom_elevation_m', 'service_area_ha']
    identical = {}
    for index, (_, group) in enumerate(pl3[pl3.duplicated(attributes, keep=False)].groupby(attributes, dropna=False), 1):
        identical.update({r: f'IDENT{index:03d}' for r in group.record_id})

    records = []
    for code, r in catalog.items():
        records.append(('DANH_MUC_TIEN_GIANG', code, rec.text(r.gate_name), rec.text(r.commune_district), '',
                        rec.text(r.structure_type), 'CONG_THEO_DANH_MUC_TIEN_GIANG' if 'Trạm bơm' not in rec.text(r.structure_type)
                        else 'TRAM_BOM_THEO_DANH_MUC'))
    for code, r in users.items():
        m = master_by_id.get(code)
        name = rec.text(m.gate_name) if m is not None else rec.text(r.gate_name)
        records.append(('CSDL_UNG_DUNG', code, name, rec.text(m.legacy_area) if m is not None else '', '', '',
                        'CONG_THEO_CSDL_UNG_DUNG'))
    for r in pl3.itertuples():
        records.append(('PHU_LUC_III_QD20_2025', r.record_id, rec.text(r.gate_name), rec.text(r.legacy_area),
                        rec.text(r.management_unit), rec.text(r.section) or 'KHONG_GHI_DE_MUC', category(rec.text(r.gate_name))))

    same_name = Counter(key(name) for _, _, name, *_ in records)
    same_place = Counter((key(name), key(area)) for _, _, name, area, *_ in records if area)
    members = Counter(structure.get(code, code) for _, code, *_ in records)
    rows = []
    for source, code, name, area, unit, heading, kind in records:
        flags = name_flags(name)
        inside = re.search(r'\(?\s*(\d{1,2})\s*cái', name.lower())
        rows.append(dict(candidate_id=structure.get(code, code), source_dataset=source, source_code=code, source_name=name,
                         locality=area, management_unit=unit, source_heading=heading, category=kind,
                         units_stated_in_name=int(inside.group(1)) if inside else '', name_flags=' '.join(flags),
                         identical_attribute_group=identical.get(code, ''), records_with_same_name=same_name[key(name)],
                         records_with_same_name_and_locality=same_place.get((key(name), key(area)), 0),
                         source_records_in_candidate=members[structure.get(code, code)],
                         identity_status='CHUA_DOI_SOAT'))
    with (OUT / 'gate_master_catalogue.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    with (OUT / 'gate_source_crosswalk.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['candidate_id', 'source_dataset', 'source_code', 'link_status'])
        writer.writerows([r['candidate_id'], r['source_dataset'], r['source_code'],
                          'DE_XUAT_GOP_CHUA_DUYET' if r['source_records_in_candidate'] > 1 else 'MOT_NGUON'] for r in rows)
    annex = [r for r in rows if r['source_dataset'] == 'PHU_LUC_III_QD20_2025']
    summary = {
        'source_records': len(rows),
        'candidate_structures_proposed': len(entities),
        'structures_reconciled_and_verified_by_owner': 0,
        'annex_rows': len(annex),
        'annex_names_with_cong': sum('TEN_KHONG_CO_TU_CONG' not in r['name_flags'] for r in annex),
        'annex_names_without_cong': sum('TEN_KHONG_CO_TU_CONG' in r['name_flags'] for r in annex),
        'annex_category': dict(Counter(r['category'] for r in annex)),
        'all_category': dict(Counter(r['category'] for r in rows)),
        'annex_heading': dict(Counter(r['source_heading'] for r in annex)),
        'name_flags': dict(Counter(f for r in annex for f in r['name_flags'].split())),
        'identical_attribute_rows': len(identical), 'identical_attribute_groups': len(set(identical.values())),
        'annex_rows_sharing_name_and_locality': sum(r['records_with_same_name_and_locality'] > 1 for r in annex),
        'units_stated_by_cluster_rows': sum(r['units_stated_in_name'] or 0 for r in annex),
    }
    (OUT / 'gate_catalogue_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
