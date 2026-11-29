"""Approximate conductivity for the unified research table, in mS/m."""

import math

import pandas as pd

G_PER_L_PER_MS_M = 0.0064
CONVERTIBLE_UNITS = {"g/L", "PSU", "PSS", "‰", "ppt"}


def ec_from_salinity(s: float) -> float:
    return s / G_PER_L_PER_MS_M if math.isfinite(s) and s >= 0 else math.nan


def pss78_ec25(s: float) -> float:
    """Convert practical salinity at 25 °C and 0 dbar for sensitivity analysis."""
    if not 0 <= s <= 42:
        return math.nan
    import gsw

    return float(gsw.C_from_SP(s, 25, 0)) * 100


def convert_frame(
    df: pd.DataFrame, value_col: str = "value", unit_col: str = "unit"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Preserve source cells and return accepted and rejected rows in source order."""
    tokens = df[value_col].astype("string").str.strip().str.replace(",", ".", regex=False)
    values = pd.to_numeric(tokens, errors="coerce")
    missing = values.isna() | values.isin([math.inf, -math.inf])
    allowed = df[unit_col].astype("string").str.strip().isin(CONVERTIBLE_UNITS)
    reasons = pd.Series("", index=df.index, dtype="string")
    reasons[values.lt(0).fillna(False)] = "NEGATIVE"
    reasons[missing] = "MISSING_VALUE"
    reasons[~allowed] = "UNIT_NOT_CONVERTIBLE"
    accepted = reasons.eq("")
    return (
        df.loc[accepted].assign(ec_mS_m=values.loc[accepted] / G_PER_L_PER_MS_M),
        df.loc[~accepted].assign(reject_reason=reasons.loc[~accepted]),
    )
