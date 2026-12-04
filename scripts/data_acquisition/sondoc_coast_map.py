"""Verify the coast normal at the Ham Luong mouth and draw the geometry map (no salinity values are read).

Land/sea domain: FES2022b mask (1/30 degree; 0 = native ocean, 1 = extrapolated, which here is the land side).
No Ben Tre coastline polygon is held locally, so the mask boundary is the coastline estimate; the Tien Giang province
polygon north of Cua Dai is drawn and used as an independent check of the orientation.
"""
import json
import sys
from pathlib import Path

import matplotlib
import netCDF4
import numpy as np

matplotlib.use('Agg')
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from sondoc_era5 import PRIMARY, SEAWARD_AZIMUTH, SENSITIVITY  # noqa: E402

OUT = ROOT / 'outputs/data_acquisition_20261203/round5'
MASK = ROOT / 'data/raw/tides/fes2022b/ocean_tide_extrapolated/mask_fes2022B.nc'
OUTLETS = ROOT / 'outputs/spatial/grit_delta_network_20261029/audit.json'


def km_offsets(lon, lat, lon0, lat0):
    return (lon - lon0) * 111.2 * np.cos(np.radians(lat0)), (lat - lat0) * 111.2


def seaward_azimuth(lon, lat, ocean, lon0, lat0, radius_km):
    X, Y = np.meshgrid(lon, lat)
    x, y = km_offsets(X, Y, lon0, lat0)
    inside = x * x + y * y <= radius_km ** 2
    s, l = inside & ocean, inside & ~ocean
    vx, vy = x[s].mean() - x[l].mean(), y[s].mean() - y[l].mean()          # from land centroid to sea centroid
    return float(np.degrees(np.arctan2(vx, vy)) % 360)


def side_shares(lon, lat, ocean, lon0, lat0, azimuth, step_km=(10, 15, 20, 25, 30)):
    """Share of ocean cells sampled along a ray from the mouth in the given compass direction."""
    a = np.radians(azimuth)
    hits = []
    for d in step_km:
        px = lon0 + d * np.sin(a) / (111.2 * np.cos(np.radians(lat0)))
        py = lat0 + d * np.cos(a) / 111.2
        hits.append(bool(ocean[np.abs(lat - py).argmin(), np.abs(lon - px).argmin()]))
    return sum(hits) / len(hits)


def main():
    mouth = json.loads(OUTLETS.read_text(encoding='utf-8'))['mouth_outlet_candidates']['ham_luong']
    fes = json.loads((ROOT / 'data/external/fes2022b_mouths_20261129/manifest.json').read_text(encoding='utf-8'))['grid_selection']['ham_luong']
    with netCDF4.Dataset(MASK) as d:
        lon, lat = np.asarray(d['lon'][:]), np.asarray(d['lat'][:])
        i = np.flatnonzero((lon >= 105.9) & (lon <= 107.35))
        j = np.flatnonzero((lat >= 9.35) & (lat <= 10.6))
        ocean = np.asarray(d['mask'][j[0]:j[-1] + 1, i[0]:i[-1] + 1]) == 0
    lon, lat = lon[i], lat[j]
    az = {r: round(seaward_azimuth(lon, lat, ocean, mouth['lon'], mouth['lat'], r), 1) for r in (20, 30, 40, 60)}
    check = dict(seaward_azimuth_by_radius_km=az, adopted_seaward=SEAWARD_AZIMUTH, adopted_onshore=(SEAWARD_AZIMUTH + 180) % 360,
                 ocean_share_toward_117=side_shares(lon, lat, ocean, mouth['lon'], mouth['lat'], SEAWARD_AZIMUTH),
                 ocean_share_toward_297=side_shares(lon, lat, ocean, mouth['lon'], mouth['lat'], (SEAWARD_AZIMUTH + 180) % 360))
    assert check['ocean_share_toward_117'] > 0.8 and check['ocean_share_toward_297'] < 0.2, check
    (OUT / 'sondoc_coast_normal_check.json').write_text(json.dumps(check, indent=2), encoding='utf-8')

    fig, ax = plt.subplots(figsize=(8, 7))
    ax.pcolormesh(lon, lat, ocean.astype(int), cmap=matplotlib.colors.ListedColormap(['#e8dcc0', '#cfe3f3']), shading='nearest')
    ax.contour(lon, lat, ocean.astype(float), levels=[0.5], colors='#555555', linewidths=1)
    prov = json.loads((ROOT / 'data/spatial/boundaries/tien_giang_province_63.geojson').read_text(encoding='utf-8'))
    for poly in prov['features'][0]['geometry']['coordinates']:
        ring = np.array(poly[0])
        ax.plot(ring[:, 0], ring[:, 1], color='#8a6d3b', lw=.8)
    ax.plot(mouth['lon'], mouth['lat'], 'k*', ms=14, label='Cửa Hàm Luông (GRIT, tạm)')
    ax.plot(fes['lon'], fes['lat'], 's', color='#7b3294', ms=8, label='Điểm triều FES (mô hình)')
    ax.plot(PRIMARY[1], PRIMARY[0], 'o', color='#d7191c', ms=9, label='Ô ERA5 chính (tái phân tích)')
    ax.plot([p[1] for p in SENSITIVITY], [p[0] for p in SENSITIVITY], 'o', mfc='none', color='#d7191c', ms=9, label='Ô ERA5 độ nhạy')
    for angle, color, name in ((SEAWARD_AZIMUTH, '#2c7bb6', f'pháp tuyến ra biển {SEAWARD_AZIMUTH:.0f}°'),
                               (SEAWARD_AZIMUTH + 180, '#1a9641', f'hướng VÀO BỜ {(SEAWARD_AZIMUTH + 180) % 360:.0f}°')):
        a = np.radians(angle)
        end = (mouth['lon'] + .25 * np.sin(a) / np.cos(np.radians(mouth['lat'])), mouth['lat'] + .25 * np.cos(a))
        ax.annotate('', xy=end, xytext=(mouth['lon'], mouth['lat']), arrowprops=dict(arrowstyle='->', color=color, lw=2.5))
        ax.text(end[0], end[1] + .015, name, color=color, ha='center', fontsize=9, fontweight='bold')
    ax.plot(106.45747, 10.06425, '^', color='black', ms=8, label='Trạm Sơn Đốc (tọa độ GFZ)')
    ax.set(xlim=(106.2, 107.2), ylim=(9.55, 10.45), xlabel='Kinh độ', ylabel='Vĩ độ',
           title='Hướng bờ tại cửa Hàm Luông\nNền: mặt nạ biển/đất FES (khoảng 3,7 km); không phải đường bờ khảo sát')
    ax.set_aspect(1 / np.cos(np.radians(10)))
    ax.legend(loc='lower right', fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / 'sondoc_coast_map.png', dpi=140)
    fig.savefig(ROOT / 'PROJECT_MASTERY_HANDBOOK/sondoc_coast_map.png', dpi=110)
    print(json.dumps(check))


if __name__ == '__main__':
    main()
