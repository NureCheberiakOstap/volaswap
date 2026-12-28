"""Поділ за часом: майбутнє ніколи не потрапляє в навчання."""
from collections.abc import Iterator

import pandas as pd

from .config import FOLD_MONTHS, FOLDS, TEST_START

GAP = pd.Timedelta(hours=1)  # ціль останнього навчального рядка вже належить наступній годині


def walk_forward(data: pd.DataFrame) -> Iterator[tuple[pd.DataFrame, pd.DataFrame]]:
    for start in FOLDS:
        begin = pd.Timestamp(start, tz="UTC")
        end = begin + pd.DateOffset(months=FOLD_MONTHS)
        yield data[data.index < begin - GAP], data[(data.index >= begin) & (data.index < end - GAP)]


def final_split(data: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    begin = pd.Timestamp(TEST_START, tz="UTC")
    return data[data.index < begin - GAP], data[data.index >= begin]
