"""Year-swap permutation for the Son Doc lag protocol, with a calibration run on SYNTHETIC salinity.

Only the sampling TIMESTAMPS of Son Doc are used (which days exist); no salinity value is read. The response is simulated
and independent of the real Tan Chau discharge, so a well calibrated test should reject in about 5 % of simulations.

Null: after removing a training-years climatology and each season's own mean, the driver series of any year is
exchangeable with that of the target season. The salinity series (gaps, season position, autocorrelation) is never moved.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'
STAGING = ROOT / 'data/staging/sondoc_research_20261204'


def anomaly(series, train_years):
    """Remove a 31-day smoothed day-of-year climatology estimated on train_years only."""
    t = series[series.index.year.isin(train_years)]
    c = t.groupby(t.index.dayofyear).mean().reindex(range(1, 367)).interpolate(limit_direction='both')
    c = pd.concat([c, c, c]).rolling(31, center=True, min_periods=1).mean().iloc[366:732]
    return series - c.reindex(series.index.dayofyear).to_numpy()


def same_calendar_day(days, donor_year):
    """The same month and day in another year; 29 February maps to 28 February."""
    return pd.DatetimeIndex([pd.Timestamp(donor_year, d.month, 28 if (d.month == 2 and d.day == 29) else d.day) for d in days])


def lag_matrix(driver, days, max_lag):
    return np.column_stack([driver.reindex(days - pd.Timedelta(int(k), unit='D')).to_numpy() for k in range(max_lag + 1)])


def derangement(n, rng):
    while True:
        p = rng.permutation(n)
        if not np.any(p == np.arange(n)):
            return p


def standardise(x):
    x = x - x.mean(axis=0)
    return x / np.sqrt((x ** 2).sum(axis=0))


def donor_matrices(days_by_season, driver, years, max_lag):
    """Standardised lag matrices of every donor year placed on every target season (independent of the response)."""
    return [[standardise(lag_matrix(driver, days_by_season[i] if dy == years[i] else same_calendar_day(days_by_season[i], dy), max_lag))
             for dy in years] for i in range(len(years))]


def donor_correlations(y_by_season, x):
    """z[target season, donor year, lag]: Fisher z of the within-season correlation."""
    return np.array([[np.arctanh(np.clip(standardise(y_by_season[i]) @ m, -0.999999, 0.999999)) for m in row] for i, row in enumerate(x)])


def max_stat_p(z, weights, n_perm, rng):
    n = z.shape[0]
    w = weights / weights.sum()
    observed = np.abs(w @ z[np.arange(n), np.arange(n)]).max()
    null = np.array([np.abs(w @ z[np.arange(n), derangement(n, rng)]).max() for _ in range(n_perm)])
    return float((1 + (null >= observed).sum()) / (1 + n_perm))


def calibration(n_sim=400, n_perm=999, max_lag=30, phi=0.8, seed=42):
    rng = np.random.default_rng(seed)
    path = ROOT / 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv'
    stamps = pd.to_datetime([line.split(';')[0] for line in path.read_text(encoding='utf-8-sig').splitlines()[9:] if line.split(';')[-1].strip()])
    counts = pd.Series(1, index=stamps).groupby(stamps.normalize()).sum()
    days = pd.DatetimeIndex(counts[counts == 12].index)                      # timestamps only
    years = list(range(1996, 2010))
    days_by_season = [days[days.year == y] for y in years]
    q = pd.read_csv(STAGING / 'drivers_daily_1996_2016.csv', parse_dates=['date_local']).set_index('date_local').q_tanchau_daily_mean_m3s
    q = anomaly(q, years)
    weights = np.array([1 + int((np.diff(d.values).astype('timedelta64[D]').astype(int) > 1).sum()) for d in days_by_season], float)   # bursts
    rejected = 0
    ps = []
    x = donor_matrices(days_by_season, q, years, max_lag)
    for _ in range(n_sim):
        y = []
        for d in days_by_season:
            gap = np.r_[1, np.diff(d.values).astype('timedelta64[D]').astype(int)]
            v = np.empty(len(d))
            v[0] = rng.standard_normal()
            for k in range(1, len(d)):                                       # AR(1) in calendar days, respecting gaps
                r = phi ** gap[k]
                v[k] = r * v[k - 1] + np.sqrt(1 - r * r) * rng.standard_normal()
            y.append(v)
        z = donor_correlations(y, x)
        p = max_stat_p(z, weights, n_perm, rng)
        ps.append(p)
        rejected += p < 0.05
    return dict(simulations=n_sim, permutations=n_perm, lags=max_lag + 1, response='synthetic AR(1), phi=%.2f per day' % phi, driver='real Tan Chau daily discharge anomaly',
                seasons=len(years), false_positive_rate_at_0_05=rejected / n_sim, median_p=float(np.median(ps)))


if __name__ == '__main__':
    res = [calibration(phi=p) for p in (0.5, 0.8, 0.95)]
    (OUT / 'sondoc_year_swap_calibration.json').write_text(json.dumps(res, indent=2), encoding='utf-8')
    print(pd.DataFrame(res).to_string(index=False))
    sys.exit(0)
