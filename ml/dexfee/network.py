"""Рекурентна мережа GRU, що читає останні години й навчається на втраті QLIKE."""
import copy
from dataclasses import dataclass

import numpy as np
import pandas as pd
import torch
from torch import nn

from .config import PAIRS, SEED
from .features import TARGET, build_features, load_hours

SEQUENCE = ["vol_1", "vol_15m", "vol_btc", "return_1", "range_1", "downside", "volume", "trades", "taker"]
STATIC = ["hour_sin", "hour_cos", "weekend", "vol_168"]


@dataclass(frozen=True)
class GruConfig:
    window: int = 48
    hidden: int = 64
    learning_rate: float = 2e-3
    epochs: int = 6
    batch: int = 512
    dropout: float = 0.1


class GruNet(nn.Module):
    """GRU читає останні години, а повнозв'язна частина додає календар і пару."""

    def __init__(self, config: GruConfig):
        super().__init__()
        self.gru = nn.GRU(len(SEQUENCE), config.hidden, batch_first=True)
        self.head = nn.Sequential(
            nn.Dropout(config.dropout),
            nn.Linear(config.hidden + len(STATIC) + len(PAIRS), config.hidden),
            nn.ReLU(),
            nn.Linear(config.hidden, 1),
        )

    def forward(self, sequence, static):
        _, state = self.gru(sequence)
        return self.head(torch.cat([state[-1], static], dim=1)).squeeze(1)


class HourTables:
    """Безперервні погодинні ознаки всіх пар, з яких вирізаються вікна."""

    def __init__(self):
        btc = 0.5 * np.log(load_hours("BTCUSDT")["rv"])
        self.frames = {pair: build_features(load_hours(pair), btc, i).ffill() for i, pair in enumerate(PAIRS)}
        self.offsets, start = {}, 0
        for pair, frame in self.frames.items():
            self.offsets[pair] = start
            start += len(frame)
        joined = pd.concat(self.frames.values())
        self.sequence = joined[SEQUENCE].to_numpy("float32")
        self.static = np.hstack([joined[STATIC].to_numpy("float32"), np.eye(len(PAIRS), dtype="float32")[joined["pair"].astype(int)]])

    def rows(self, data: pd.DataFrame) -> np.ndarray:
        """Номери рядків таблиці, які відповідають рядкам набору."""
        rows = np.empty(len(data), dtype=np.int64)
        for pair, frame in self.frames.items():
            mask = (data["symbol"] == pair).to_numpy()
            rows[mask] = self.offsets[pair] + frame.index.get_indexer(data.index[mask])
        return rows


def qlike_loss(predicted, actual):
    difference = 2 * (actual - predicted)
    return (torch.exp(difference.clamp(max=10)) - difference - 1).mean()


class Gru:
    """Навчена мережа разом зі шкалою ознак."""

    def __init__(self, config: GruConfig, tables: HourTables):
        self.config, self.tables, self.history = config, tables, []

    def _batch(self, rows: np.ndarray):
        index = rows[:, None] + np.arange(1 - self.config.window, 1)
        return (torch.from_numpy(self.sequence[index]), torch.from_numpy(self.static[rows]))

    def fit(self, train: pd.DataFrame, valid: pd.DataFrame | None = None) -> "Gru":
        torch.manual_seed(SEED)
        generator = np.random.default_rng(SEED)
        rows, target = self.tables.rows(train), train[TARGET].to_numpy("float32")
        keep = rows >= self.config.window
        rows, target = rows[keep], target[keep]
        # Середнє та розкид рахуються лише за навчальними годинами.
        mean, std = self.tables.sequence[rows].mean(0), self.tables.sequence[rows].std(0)
        self.sequence = np.clip(np.nan_to_num((self.tables.sequence - mean) / std), -8, 8)
        self.static = self.tables.static.copy()
        self.static[:, 3] = np.nan_to_num((self.static[:, 3] - mean[0]) / std[0])
        self.level = float(target.mean())

        self.net = GruNet(self.config)
        optimizer = torch.optim.AdamW(self.net.parameters(), lr=self.config.learning_rate, weight_decay=1e-4)
        steps = int(np.ceil(len(rows) / self.config.batch))
        schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, self.config.learning_rate, total_steps=steps * self.config.epochs)
        for epoch in range(self.config.epochs):
            self.net.train()
            order, total = generator.permutation(len(rows)), 0.0
            for start in range(0, len(rows), self.config.batch):
                chosen = order[start:start + self.config.batch]
                loss = qlike_loss(self.net(*self._batch(rows[chosen])) + self.level, torch.from_numpy(target[chosen]))
                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                optimizer.step()
                schedule.step()
                total += loss.item() * len(chosen)
            record = {"epoch": epoch + 1, "train": total / len(rows)}
            if valid is not None:
                record["valid"] = float(qlike_loss(torch.from_numpy(self.predict(valid)), torch.from_numpy(valid[TARGET].to_numpy("float32"))))
            self.history.append(record)
        return self

    def predict(self, data: pd.DataFrame) -> np.ndarray:
        self.net.eval()
        rows = self.tables.rows(data)
        with torch.no_grad():
            parts = [self.net(*self._batch(rows[i:i + 4096])).numpy() for i in range(0, len(rows), 4096)]
        return np.concatenate(parts) + self.level

    def size(self) -> int:
        return sum(parameter.numel() for parameter in self.net.parameters()) * 4


def snapshot(model: Gru) -> dict:
    """Ваги мережі та все, без чого вона не працює."""
    return {"config": model.config.__dict__, "level": model.level, "weights": copy.deepcopy(model.net.state_dict())}
