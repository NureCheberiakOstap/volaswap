"""Навантаження на API та централізовану версію: python experiments/load.py api|central

Кожен віртуальний користувач надсилає запити один за одним без пауз. Клієнти працюють в окремих процесах,
щоб вимірювався сервер, а не сам генератор навантаження.
"""
import asyncio
import csv
import json
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import aiohttp
import numpy as np

OUT = Path(__file__).parent / "results"
LEVELS, REPEATS, SECONDS, PROCESSES = [1, 10, 50, 100, 200], 5, 2.0, 2


def api_requests() -> list[tuple]:
    from urllib.request import urlopen
    base = "http://127.0.0.1:8000/api"
    events = json.load(urlopen(f"{base}/events?name=ForecastSubmitted"))
    digest = events[0]["args"]["inputHash"]
    # Приблизна частка запитів відкритої сторінки: стан оновлюється часто, звіт відкривають зрідка.
    return [("GET", f"{base}/status", None)] * 4 + [("GET", f"{base}/events?limit=50", None)] * 3 + \
           [("GET", f"{base}/journal?limit=50", None)] * 2 + [("GET", f"{base}/reports/{digest}", None)]


def central_requests() -> list[tuple]:
    base = "http://127.0.0.1:8100"
    return [("POST", f"{base}/swap", {"owner": f"user{i}", "token": i % 2, "amount": 0.001 if i % 2 == 0 else 1.6}) for i in range(100)]


async def users(requests: list, count: int, seed: int) -> list[tuple[float, bool]]:
    results, stop = [], time.perf_counter() + SECONDS

    async def one(session, number):
        choice = random.Random(seed * 1000 + number).choice
        while time.perf_counter() < stop:
            method, url, body = choice(requests)
            started = time.perf_counter()
            try:
                async with session.request(method, url, json=body) as response:
                    await response.read()
                    good = response.status == 200
            except aiohttp.ClientError:
                good = False
            results.append((time.perf_counter() - started, good))

    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as session:
        await asyncio.gather(*(one(session, i) for i in range(count)))
    return results


def worker(args) -> list:
    return asyncio.run(users(*args))


def main(kind: str, name: str) -> None:
    requests = {"api": api_requests, "central": central_requests}[kind]()
    if kind == "central":
        from urllib.request import Request, urlopen
        for i in range(100):
            urlopen(Request(f"http://127.0.0.1:8100/mint/user{i}", method="POST")).read()
    rows = []
    with ProcessPoolExecutor(PROCESSES) as pool:
        for level in LEVELS:
            for repeat in range(REPEATS):
                shares = [level // PROCESSES + (i < level % PROCESSES) for i in range(PROCESSES)]
                started = time.perf_counter()
                results = sum(pool.map(worker, [(requests, n, repeat * 10 + i) for i, n in enumerate(shares) if n]), [])
                elapsed = time.perf_counter() - started
                times = 1000 * np.array([seconds for seconds, _ in results])
                rows.append({"users": level, "repeat": repeat, "requests": len(results), "errors": sum(not good for _, good in results),
                             "perSecond": round(len(results) / elapsed, 1), "median": round(np.median(times), 2), "p95": round(np.quantile(times, 0.95), 2)})
            print(rows[-1], flush=True)
    with (OUT / f"load_{name}.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, rows[0])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[-1])
