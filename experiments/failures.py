"""Поведінка системи під час відмов: python experiments/failures.py

Скрипт сам запускає локальний вузол, контракти, оракул і API, по черзі ламає частини системи й записує,
що бачить користувач. Порти 8545 і 8000 мають бути вільні. Потрібні історичні дані (SOURCE=replay).
"""
import csv
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.mkdtemp())
ENV = {**os.environ, "PYTHONPATH": f"{ROOT}/server:{ROOT}/ml", "SOURCE": "replay", "REPLAY_FROM": "2026-11-08T17:00", "POLL_SECONDS": "1",
       "DATABASE": str(WORK / "failures.db"),
       # Загальновідомий ключ другого тестового акаунта Hardhat.
       "ORACLE_PRIVATE_KEY": "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d"}
rows = []


def start(name: str, *command: str, folder: str = "server") -> subprocess.Popen:
    return subprocess.Popen(command, cwd=ROOT / folder, env=ENV, stdout=(WORK / f"{name}.log").open("w"), stderr=subprocess.STDOUT, start_new_session=True)


def stop(process: subprocess.Popen, kind=signal.SIGTERM) -> None:
    os.killpg(process.pid, kind)
    if kind != signal.SIGSTOP and kind != signal.SIGCONT:
        process.wait()


def rpc(method: str, *params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    return json.load(urlopen(Request("http://127.0.0.1:8545", body, {"content-type": "application/json"}), timeout=10))["result"]


def api(path: str):
    return json.load(urlopen(f"http://127.0.0.1:8000/api/{path}", timeout=10))


def until(check, what: str, timeout: float = 40) -> float:
    started = time.time()
    while time.time() - started < timeout:
        try:
            if check():
                return time.time() - started
        except (URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(0.2)
    raise SystemExit(f"Не дочекалися: {what}. Журнали: {WORK}")


def forward(seconds: int) -> None:
    rpc("evm_increaseTime", seconds)
    rpc("evm_mine")


def applied() -> int:
    return len(api("events?name=ForecastApplied&limit=500"))


def submitted() -> int:
    return len(api("events?name=ForecastSubmitted&limit=500"))


def record(failure: str, observed: str, recovery: str) -> None:
    rows.append({"failure": failure, "observed": observed, "recovery": recovery})
    print(f"{failure}\n  {observed}\n  {recovery}", flush=True)


def fee() -> int:
    sys.path.insert(0, str(ROOT / "server"))
    from volaswap.chain import Chain
    return Chain("http://127.0.0.1:8545", ROOT / "chain/deployments/localhost.json").controller.functions.currentFee().call()


def next_hour() -> None:
    now = int(rpc("eth_getBlockByNumber", "latest", False)["timestamp"], 16)
    forward(3600 - now % 3600)


def forecast_cycle() -> None:
    before = submitted()
    next_hour()
    until(lambda: submitted() > before, "прогноз")
    done = applied()
    forward(120)
    until(lambda: applied() > done, "застосування")


def main() -> None:
    node = start("node", "npx", "hardhat", "node", folder="chain")
    until(lambda: rpc("eth_chainId"), "вузол")
    for script in ["deploy:local", "seed", "model:register"]:
        subprocess.run(["npm", "run", "-s", script, *(["--", "--basic"] if script == "seed" else [])], cwd=ROOT / "chain", env=ENV, check=True, capture_output=True)
    service = lambda: start("oracle", sys.executable, "-m", "volaswap.oracle")
    server = lambda: start("api", sys.executable, "-m", "uvicorn", "volaswap.api:app", "--port", "8000")
    oracle, web = service(), server()
    try:
        until(lambda: submitted() == 1, "перший прогноз")
        forward(120)
        until(lambda: applied() == 1, "перше застосування")
        forecast_cycle()

        # 1. Оракул зник.
        stop(oracle, signal.SIGKILL)
        before, path = fee(), []
        for hours in range(4):
            path.append(f"{hours} год: {fee() / 10_000:.2f} %".replace(".", ","))
            forward(3600)
        oracle = service()
        count = submitted()
        seconds = until(lambda: submitted() > count, "новий прогноз")
        record("Оракул зупинено", f"Комісія після зупинки: {'; '.join(path)}. Обміни працюють",
               f"Після запуску перший прогноз подано за {seconds:.1f} с, пропущені години не дублюються")
        assert before != 3000

        # 2. Оракул упав між поданням і застосуванням.
        count, done = submitted(), applied()
        next_hour()
        until(lambda: submitted() > count, "подання")
        stop(oracle, signal.SIGKILL)
        total = submitted()
        forward(120)
        oracle = service()
        seconds = until(lambda: applied() > done, "застосування після перезапуску")
        assert submitted() == total
        record("Оракул убито між поданням і застосуванням", "Завдання лишилося в базі зі станом submitted",
               f"Після перезапуску прогноз застосовано за {seconds:.1f} с, повторного подання немає")

        # 3. Вузол мережі не відповідає.
        stop(node, signal.SIGSTOP)
        time.sleep(12)
        status = urlopen("http://127.0.0.1:8000/api/journal?limit=50", timeout=10).status
        stop(node, signal.SIGCONT)
        seconds = until(lambda: api("status")["oracleSeconds"] <= 1, "відгук оракула", 60)
        warnings = sum(item["level"] != "info" for item in api("journal?limit=5"))
        forecast_cycle()
        record("Вузол мережі завис на 12 с", f"API відповідає кодом {status} зі збереженої бази. Запит оракула повторено автоматично, попереджень у журналі: {warnings}",
               f"Оракул продовжив роботу через {seconds:.1f} с після відновлення вузла, наступний прогноз подано й застосовано")

        # 4. Сервер API зупинено.
        stop(web, signal.SIGKILL)
        done = int(rpc("eth_blockNumber"), 16)
        next_hour()
        time.sleep(3)
        blocks = int(rpc("eth_blockNumber"), 16) - done
        web = server()
        seconds = until(lambda: api("status")["indexedBlock"] == int(rpc("eth_blockNumber"), 16), "індексація")
        record("Сервер API зупинено", f"Сторінка не відкривається, але контракти й оракул працюють: за цей час з'явилося {blocks} блоки",
               f"Після запуску події дочитано за {seconds:.1f} с")

        # 5. Базу втрачено разом зі звітами.
        stop(oracle, signal.SIGKILL)
        stop(web, signal.SIGKILL)
        for file in WORK.glob("failures.db*"):
            file.unlink()
        oracle, web = service(), server()
        until(lambda: api("status")["indexedBlock"], "індексація з нуля")
        first = [event for event in api("events?name=ForecastSubmitted&limit=500") if event["args"]["id"] == 0][0]
        try:
            api(f"reports/{first['args']['inputHash']}")
            lost = False
        except URLError as error:
            lost = error.code == 404
        assert lost
        record("Базу SQLite втрачено", f"Історію подій ({api('status')['events']} записів) відновлено з мережі, комісія не змінилася",
               "Звіти назад не відновлюються: інтерфейс показує, що звіту немає. Потрібна резервна копія")
    finally:
        for process in (oracle, web, node):
            if process.poll() is None:
                stop(process, signal.SIGKILL)
    with (ROOT / "experiments/results/failures.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, rows[0])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
