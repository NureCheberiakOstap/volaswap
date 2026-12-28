"""Спрощена централізована версія VolaSwap: python -m uvicorn central:app --app-dir experiments --port 8100

Ті самі операції та формули, що й у контрактах, але все довіряється одному серверу й одній базі.
Потрібна лише для порівняння в ЛР 4: автентифікації тут немає, адреса учасника передається в запиті.
"""
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

PIPS = 1_000_000
CONFIG = {"minimum": 1000, "base": 3000, "maximum": 10_000, "step": 1000, "sensitivity": 400_000}
VALID = 2 * 3600  # година прогнозу й година запасу
SCHEMA = """
CREATE TABLE IF NOT EXISTS balances (owner TEXT, token INTEGER, amount REAL NOT NULL, PRIMARY KEY (owner, token));
CREATE TABLE IF NOT EXISTS pool (id INTEGER PRIMARY KEY, reserve0 REAL, reserve1 REAL, shares REAL, fee INTEGER, valid_until INTEGER);
CREATE TABLE IF NOT EXISTS forecasts (period INTEGER PRIMARY KEY, volatility INTEGER, fee INTEGER, hash TEXT);
CREATE TABLE IF NOT EXISTS swaps (id INTEGER PRIMARY KEY, time REAL, owner TEXT, token INTEGER, amount_in REAL, amount_out REAL, fee INTEGER);
"""


class Swap(BaseModel):
    owner: str = Field(max_length=42)
    token: int = Field(ge=0, le=1)
    amount: float = Field(gt=0)
    minimum: float = 0


class Forecast(BaseModel):
    period: int
    volatility: int = Field(gt=0)
    hash: str


app = FastAPI(title="Централізований обмінник")
lock = threading.Lock()
db = sqlite3.connect(os.environ.get("CENTRAL_DATABASE", "/tmp/central.db"), check_same_thread=False, isolation_level=None)
# FULL: після відповіді клієнту запис уже на диску, як того вимагає облік грошей.
db.executescript("PRAGMA journal_mode = WAL; PRAGMA synchronous = FULL;" + SCHEMA)
db.execute("INSERT OR IGNORE INTO pool VALUES (1, 200, 333000, 8160, ?, 0)", (CONFIG["base"],))


@contextmanager
def transaction():
    with lock:
        db.execute("BEGIN IMMEDIATE")
        try:
            yield
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


def current_fee(row) -> int:
    return row[3] if time.time() <= row[4] else CONFIG["base"]


def move(owner: str, token: int, amount: float) -> None:
    balance = db.execute("SELECT amount FROM balances WHERE owner = ? AND token = ?", (owner, token)).fetchone()
    left = (balance[0] if balance else 0) + amount
    if left < 0:
        raise HTTPException(409, "Недостатньо коштів")
    db.execute("INSERT OR REPLACE INTO balances VALUES (?, ?, ?)", (owner, token, left))


@app.post("/mint/{owner}")
def mint(owner: str) -> dict:
    with transaction():
        move(owner, 0, 1000)
        move(owner, 1, 1_700_000)
    return {"ok": True}


@app.post("/swap")
def swap(order: Swap) -> dict:
    with transaction():
        row = db.execute("SELECT reserve0, reserve1, shares, fee, valid_until FROM pool").fetchone()
        reserves, fee = list(row[:2]), current_fee(row)
        effective = order.amount * (1 - fee / PIPS)
        output = reserves[1 - order.token] * effective / (reserves[order.token] + effective)
        if output < order.minimum:
            raise HTTPException(409, "Ціна змінилася")
        move(order.owner, order.token, -order.amount)
        move(order.owner, 1 - order.token, output)
        reserves[order.token] += order.amount
        reserves[1 - order.token] -= output
        db.execute("UPDATE pool SET reserve0 = ?, reserve1 = ?", reserves)
        db.execute("INSERT INTO swaps (time, owner, token, amount_in, amount_out, fee) VALUES (?, ?, ?, ?, ?, ?)",
                   (time.time(), order.owner, order.token, order.amount, output, fee))
    return {"amountOut": output, "fee": fee}


@app.post("/forecasts")
def forecast(item: Forecast) -> dict:
    with transaction():
        row = db.execute("SELECT reserve0, reserve1, shares, fee, valid_until FROM pool").fetchone()
        target = min(CONFIG["minimum"] + item.volatility * CONFIG["sensitivity"] // PIPS, CONFIG["maximum"])
        previous = current_fee(row)
        fee = previous + max(-CONFIG["step"], min(CONFIG["step"], target - previous))
        if db.execute("INSERT OR IGNORE INTO forecasts VALUES (?, ?, ?, ?)", (item.period, item.volatility, fee, item.hash)).rowcount == 0:
            raise HTTPException(409, "Прогноз на цю годину вже є")
        db.execute("UPDATE pool SET fee = ?, valid_until = ?", (fee, item.period + VALID))
    return {"fee": fee}


@app.get("/state")
def state() -> dict:
    row = db.execute("SELECT reserve0, reserve1, shares, fee, valid_until FROM pool").fetchone()
    return {"reserve0": row[0], "reserve1": row[1], "fee": current_fee(row)}
