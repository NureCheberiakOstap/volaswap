"""API та вебсторінка: uvicorn volaswap.api:app

Документація OpenAPI доступна за адресою /docs. API лише читає: транзакції користувачі
надсилають самі зі свого гаманця.
"""
import csv
import json
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Path as PathParam, Query
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import settings
from .chain import Chain
from .indexer import Indexer
from .store import Store

Hash = Annotated[str, PathParam(pattern="^0x[0-9a-f]{64}$", description="Хеш із 32 байтів")]
Limit = Annotated[int, Query(ge=1, le=500)]


class Contract(BaseModel):
    address: str
    abi: list[dict[str, Any]]


class Config(BaseModel):
    network: str
    chainId: int
    contracts: dict[str, Contract]
    explorer: str | None
    rpc: str  # для читання без гаманця
    oracle: str


class Status(BaseModel):
    indexedBlock: int | None
    indexerError: str | None
    oracleSeconds: int | None  # скільки секунд тому оракул озвався
    reports: int
    events: int


class Event(BaseModel):
    block: int
    position: int
    tx: str
    time: int
    contract: str
    name: str
    args: dict[str, Any]


class Record(BaseModel):
    time: float
    level: str
    message: str


def create_app(store: Store, chain: Chain, index: bool = True) -> FastAPI:
    stop = threading.Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        store.bind(chain.identity)
        if index:
            threading.Thread(target=Indexer(chain, store, settings.CONFIRMATIONS).run, args=(stop, 2), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="VolaSwap API", version="1.0.0", lifespan=lifespan,
                  description="Дані поза ланцюгом: звіти прогнозів, події, журнал оракула, результати моделей.")
    deployment = chain.deployment

    @app.get("/api/config", tags=["Система"], summary="Мережа, адреси та ABI контрактів")
    def config() -> Config:
        explorer = "https://sepolia.etherscan.io" if deployment["chainId"] == 11155111 else None
        return Config(network=deployment["network"], chainId=deployment["chainId"], contracts=deployment["contracts"],
                      explorer=explorer, rpc=settings.PUBLIC_RPC_URL, oracle=deployment["roles"]["oracle"])

    @app.get("/api/status", tags=["Система"], summary="Стан оракула та індексатора")
    def status() -> Status:
        heartbeat, block = store.get_state("heartbeat"), store.get_state("indexed")
        count = lambda table: store.run(f"SELECT count(*) AS n FROM {table}")[0]["n"]
        return Status(indexedBlock=int(block) if block else None, indexerError=store.get_state("indexer_error") or None,
                      oracleSeconds=int(time.time()) - int(heartbeat) if heartbeat else None, reports=count("reports"), events=count("events"))

    @app.get("/api/reports/{digest}", tags=["Прогнози"], summary="Звіт прогнозу точно в тому вигляді, з якого взято хеш",
             response_class=PlainTextResponse, responses={404: {"description": "Звіту немає"}})
    def report(digest: Hash):
        body = store.report(digest)
        if body is None:
            raise HTTPException(404, "Звіту з таким хешем немає")
        return PlainTextResponse(body, media_type="application/json")

    @app.get("/api/events", tags=["Історія"], summary="Події контрактів, найновіші першими")
    def events(name: Annotated[str | None, Query(max_length=40)] = None, limit: Limit = 50) -> list[Event]:
        where, args = ("WHERE name = ?", [name]) if name else ("", [])
        rows = store.run(f"SELECT * FROM events {where} ORDER BY block DESC, position DESC LIMIT ?", *args, limit)
        return [Event(**{**row, "args": json.loads(row["args"])}) for row in rows]

    @app.get("/api/journal", tags=["Прогнози"], summary="Журнал оракула, найновіші записи першими")
    def journal(limit: Limit = 50) -> list[Record]:
        return [Record(**row) for row in store.journal(limit)]

    @app.get("/api/models/{version}/card", tags=["Моделі"], summary="Картка моделі у форматі Markdown",
             response_class=PlainTextResponse, responses={404: {"description": "Версії немає"}})
    def card(version: Annotated[str, PathParam(pattern=r"^[a-z0-9][a-z0-9.\-]{0,40}$")]):
        path = settings.MODEL_ROOT / version / "card.md"
        if not path.is_file():
            raise HTTPException(404, "Такої версії моделі немає")
        return PlainTextResponse(path.read_bytes().decode(), media_type="text/markdown")

    @app.get("/api/results/{name}", tags=["Моделі"], summary="Результати моделей на тестових даних та імітації доходу")
    def results(name: Annotated[str, PathParam(pattern="^(test|simulation)$")]) -> list[dict[str, str]]:
        path: Path = settings.RESULTS_DIR / f"{name}.csv"
        if not path.is_file():
            raise HTTPException(404, "Результатів ще немає")
        with path.open(encoding="utf-8") as file:
            return list(csv.DictReader(file))

    web = settings.ROOT / "web"
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True), name="web")
    return app


def __getattr__(name: str):
    """Застосунок створюється під час звернення uvicorn, а не під час імпорту в тестах."""
    if name == "app":
        return create_app(Store(settings.DATABASE), Chain(settings.RPC_URL, settings.DEPLOYMENT))
    raise AttributeError(name)
