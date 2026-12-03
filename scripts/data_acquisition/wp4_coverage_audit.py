"""WP4 (lượt mới): audit độ phủ toàn bộ dữ liệu độ mặn đã thu thập, theo ba policy tier riêng biệt:

- STRICT: chỉ trạm có tọa độ đã VERIFIED (chưa có trạm nào trong số liệu mới đạt mức này).
- RESEARCH: trạm có tọa độ, kể cả PROVISIONAL/approximate (BDJ, Zenodo 23497554).
- SOURCE_CHAINAGE: không có tọa độ GPS, chỉ có khoảng cách cửa biển do nguồn công bố (XMAN, JICA 1935-42).
  Đây KHÔNG đồng nghĩa với tọa độ đã xác minh - nhắc lại rõ trong mọi dòng xuất ra.

Không cộng các loại quan trắc không tương thích (period_max, campaign, hourly đều tính riêng).
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203'
OUT5 = OUT / 'round5'


def all_gaps(df, time_col, dist_col):
    """Flat list of consecutive-position gaps (km) pooled across every time-key, for median/max reporting."""
    out = []
    for _, g in df.groupby(time_col):
        out.extend(g.sort_values(dist_col)[dist_col].diff().dropna().tolist())
    return pd.Series(out, dtype=float)


def anchor_day_counts(df, group_cols, loc_col):
    """For each group, count distinct physical locations per time-key, then how many time-keys reach >=2,3,5,8."""
    g = df.groupby(group_cols)[loc_col].nunique().reset_index(name='n_locations')
    out = {'n_time_keys': len(g)}
    for n in (2, 3, 5, 8):
        out['time_keys_ge_%d' % n] = int((g.n_locations >= n).sum())
    out['max_locations_in_one_time_key'] = int(g.n_locations.max()) if len(g) else 0
    return out


def main():
    rows = []

    # Tier SOURCE_CHAINAGE: XMAN + Ben Tre archive period-max bulletins (distance from mouth, no GPS)
    pm = pd.read_csv(OUT / 'period_max_observations.csv')
    pm = pm[pm.km.notna()].copy()
    pm['km'] = pm.km.astype(float)
    for river, g in pm.groupby('river'):
        stats = anchor_day_counts(g, ['period_end'], 'station')
        gaps = all_gaps(g, 'period_end', 'km')
        rows.append({'policy_tier': 'SOURCE_CHAINAGE', 'river': river, 'obs_type': 'PERIOD_MAX (bulletin)', 'n_distinct_stations_by_name': g.station.nunique(),
                     **stats, 'median_gap_km': round(float(gaps.median()), 1) if len(gaps) else None,
                     'max_gap_km': round(float(gaps.max()), 1) if len(gaps) else None,
                     'interpolation_support_km': round(float(g.km.max() - g.km.min()), 1) if len(g) else None,
                     'note': 'Khoảng cách là chainage công bố, KHÔNG phải tọa độ GPS đã xác minh.'})

    # Tier DEVELOPMENT (campaign, Nam Mang Thit): count days with >=N campaign positions
    nmt_path = ROOT / 'data/staging/siwrp_20261203/nmt_observations.csv'
    if nmt_path.exists():
        nmt = pd.read_csv(nmt_path)
        nmt_river = nmt[nmt.station_code.isin(['NMT_MT12', 'NMT_MT13'])]  # the only two on the main river per earlier audit
        stats = anchor_day_counts(nmt_river, ['observation_date'], 'station_code')
        rows.append({'policy_tier': 'RESEARCH (CAMPAIGN_OBSERVATION)', 'river': 'Măng Thít (chỉ MT12, MT13 trên sông)', 'obs_type': 'CAMPAIGN_OBSERVATION',
                     'n_distinct_stations_by_name': nmt_river.station_code.nunique(), **stats, 'median_gap_km': None, 'max_gap_km': None,
                     'interpolation_support_km': None, 'note': 'Chỉ 2/13 điểm NMT nằm trên sông chính; 11 điểm còn lại là kênh/cống nội đồng, không tính vào neo.'})

    # Tier RESEARCH: BDJ static stations, surface visits with coordinates, grouped per branch per day
    bdj = pd.read_csv(ROOT / 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin', sep=';')
    bdj['Datetime'] = pd.to_datetime(bdj.Datetime, errors='coerce')
    bdj['date'] = bdj.Datetime.dt.date
    surf_all_depths = bdj[(bdj.Depth <= 1) & bdj.Sal.notna()]
    # one row per (date, distance-from-mouth): several stations at the same cross-section (left/medial/right
    # bank) share one Dist2mouth and are ONE along-river anchor, not several (matches the round-4 BDJ audit).
    surf = surf_all_depths.sort_values('Depth').groupby(['date', 'Waterbody', 'Dist2mouth'], as_index=False).first()
    for branch, g in surf.groupby('Waterbody'):
        stats = anchor_day_counts(g, ['date'], 'Dist2mouth')
        gaps = all_gaps(g, 'date', 'Dist2mouth')
        rows.append({'policy_tier': 'RESEARCH (coordinates published, CC0)', 'river': branch, 'obs_type': 'BDJ static station (surface <=1m)',
                     'n_distinct_stations_by_name': g.Station.nunique(), **stats,
                     'median_gap_km': round(float(gaps.median()), 1) if len(gaps) else None,
                     'max_gap_km': round(float(gaps.max()), 1) if len(gaps) else None,
                     'interpolation_support_km': round(float(g.Dist2mouth.max() - g.Dist2mouth.min()), 1) if len(g) else None,
                     'note': 'Tọa độ công bố trong nguồn (CC0), nhưng chưa đối chiếu station master (STRICT).'})

    df = pd.DataFrame(rows)
    df.to_csv(OUT5 / 'wp4_coverage_audit_by_tier.csv', index=False)
    pd.set_option('display.width', 160)
    print(df.to_string(index=False))
    print('\nKhông có trạm nào đạt tier STRICT (VERIFIED) trong dữ liệu đợt 4-5 - mọi dòng trên đều PROVISIONAL hoặc SOURCE_CHAINAGE.')


if __name__ == '__main__':
    main()
