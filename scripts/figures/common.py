"""Shared style, data access and registry for the thesis figure library (PRIVATE by default).

Every figure function returns (fig, meta). ``save`` writes PNG (300 dpi), PDF and SVG for the A4 version and, for figures flagged
DEFENSE, a 16:9 PNG. Inputs are read from the private stores only after a sha256 check against the folder manifest. Nothing here retrains
a model, shifts a time series, fills a gap or edits a frozen asset. Run with the system Python (geopandas, shapely, matplotlib).
"""
import csv
import hashlib
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/thesis/figures'
RAW = ROOT / 'data/raw'
RESULTS = RAW / 'hydrology/hydro_explorer_results_20261202'
A4_W = 6.3        # inches, text width on A4 with 2.5 cm margins
GROUPS = {
    '01_study_area': 'AREA', '02_data_inventory': 'DATA', '03_data_quality': 'QUAL', '04_coastal_water_level': 'TIDE', '05_tidal_propagation': 'PROP',
    '06_bathymetry': 'BATHY', '07_temporal_forecasting': 'FORECAST', '08_spatial_interpolation': 'SPATIAL', '09_system_architecture': 'ARCH',
    '10_webgis_interface': 'WEBGIS', '11_limitations': 'LIMIT',
}
# one meaning per colour, colour-blind safe (Okabe-Ito); line style carries the data kind as well
C = {'observed': '#009E73', 'model': '#0072B2', 'derived': '#56B4E9', 'surge': '#D55E00', 'fes': '#CC79A7', 'converted': '#E69F00', 'grey': '#6b7785',
     'hyp': '#8B5CF6', 'year16': '#0072B2', 'year18': '#D55E00', 'dry': '#D55E00', 'flood': '#0072B2', 'ink': '#14333d'}
KIND_STYLE = {'observed': dict(color=C['observed'], lw=1.6, ls='-'), 'model': dict(color=C['model'], lw=1.3, ls='-'), 'derived': dict(color=C['derived'], lw=1.3, ls='--'),
              'converted': dict(color=C['converted'], lw=1.3, ls=':'), 'fes': dict(color=C['fes'], lw=1.2, ls='-.')}
REGISTRY = []


def style():
    plt.rcParams.update({
        'figure.dpi': 110, 'savefig.dpi': 300, 'font.family': 'DejaVu Sans', 'font.size': 8, 'axes.titlesize': 9, 'axes.labelsize': 8, 'xtick.labelsize': 7.5, 'ytick.labelsize': 7.5,
        'legend.fontsize': 7.2, 'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': True, 'grid.color': '#e3e8ea', 'grid.linewidth': 0.6, 'axes.edgecolor': '#6b7785',
        'figure.facecolor': 'white', 'axes.facecolor': 'white', 'svg.fonttype': 'none', 'pdf.fonttype': 42, 'axes.axisbelow': True,
    })


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def verified(folder, rel, base=RAW):
    """Path of folder/rel after checking its sha256 against folder/manifest.json (RuntimeError when absent or different)."""
    folder = Path(base) / folder
    manifest = json.loads((folder / 'manifest.json').read_bytes())
    entry = next((f for f in manifest['files'] if f['file'] == rel), None)
    path = folder / rel
    if entry is None or entry.get('sha256') != sha256(path):
        raise RuntimeError(f'checksum mismatch or missing manifest entry: {folder.name}/{rel}')
    return path


def results(rel):
    return pd.read_csv(verified('hydrology/hydro_explorer_results_20261202', rel))


def panel_labels(axes, x=-0.12, y=1.04):
    for i, ax in enumerate(np.ravel(axes)):
        ax.text(x, y, f'({chr(97 + i)})', transform=ax.transAxes, fontsize=9, fontweight='bold', va='bottom', ha='left')


def figure(width=A4_W, height=3.2, **kw):
    style()
    return plt.subplots(figsize=(width, height), **kw)


def register(fid, group, **meta):
    """Decorator: the function returns a (fig, extra) pair; meta carries the caption fields."""
    def wrap(fn):
        REGISTRY.append({'id': fid, 'group': group, 'fn': fn, **meta})
        return fn
    return wrap


def save(fid, group, fig, defense_fig=None):
    d = OUT / group
    d.mkdir(parents=True, exist_ok=True)
    files = {}
    for ext in ('png', 'pdf', 'svg'):
        p = d / f'{fid}_a4.{ext}'
        fig.savefig(p, dpi=300, bbox_inches='tight', facecolor='white', metadata={'Creator': 'WebGIS Dong Thap thesis figure library'} if ext == 'png' else None)
        files[ext] = str(p.relative_to(OUT)).replace('\\', '/')
    plt.close(fig)
    if defense_fig is not None:
        p = d / f'{fid}_slide.png'
        defense_fig.savefig(p, dpi=200, bbox_inches='tight', facecolor='white')
        plt.close(defense_fig)
        files['slide'] = str(p.relative_to(OUT)).replace('\\', '/')
    return files


def haversine_km(lon1, lat1, lon2, lat2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def scale_north(ax, lon0, lat0, km=20, lat_ref=10.3):
    """Scale bar (km) and north arrow for a geographic axes (EPSG:4326, plate carree; equirectangular scale at lat_ref)."""
    dlon = km / (111.32 * np.cos(np.radians(lat_ref)))
    ax.plot([lon0, lon0 + dlon], [lat0, lat0], color='k', lw=2, solid_capstyle='butt', zorder=9)
    ax.text(lon0 + dlon / 2, lat0 + 0.012, f'{km} km', ha='center', va='bottom', fontsize=7, zorder=9)
    x1, x2 = ax.get_xlim(); y1, y2 = ax.get_ylim()
    ax.annotate('N', xy=(x2 - 0.05 * (x2 - x1), y2 - 0.04 * (y2 - y1)), xytext=(x2 - 0.05 * (x2 - x1), y2 - 0.16 * (y2 - y1)), ha='center', fontsize=9, fontweight='bold',
                arrowprops=dict(arrowstyle='-|>', color='k', lw=1.5), zorder=9)
    ax.set_aspect(1 / np.cos(np.radians(lat_ref)))


def headroom(ax, frac=0.38):
    """Leave empty room above the data so a legend never covers a curve."""
    lo, hi = ax.get_ylim()
    ax.set_ylim(lo, hi + (hi - lo) * frac)
