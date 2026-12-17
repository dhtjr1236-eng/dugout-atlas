from __future__ import annotations

from typing import Any, Iterable

import numpy as np
import pandas as pd


def clean_scalar(value: Any) -> Any:
    if value is None or isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        if not np.isfinite(float(value)):
            return None
        return float(value)
    if pd.isna(value):
        return None
    return value


def row_to_dict(row: pd.Series) -> dict[str, Any]:
    return {str(key): clean_scalar(value) for key, value in row.to_dict().items()}


def first_existing(mapping: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def numeric(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None or isinstance(value, (bool, np.bool_)) or pd.isna(value):
            return default
        number = float(value)
        return number if np.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default
