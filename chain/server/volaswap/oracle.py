"""Сервіс-оракул: python -m volaswap.oracle

Щогодини збирає дані, робить прогноз, зберігає звіт і подає результат у контракт, а після паузи
на відхилення застосовує його. Стан кожної години лежить у базі, тому перезапуск не створює дублів.
"""
import json
import sys
import time
from collections.abc import Callable

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import TimeExhausted, TransactionNotFound, Web3RPCError

from . import settings
from .chain import Chain, Reverted
from .forecaster import Forecaster
from .market import DataUnavailable, create
from .store import Store

HOUR = 3600
RETRIES = 5
TEMPORARY = (RequestException, ConnectionError, TimeoutError, OSError, TimeExhausted)


class Oracle:
    def __init__(self, chain: Chain, store: Store, forecaster: Forecaster, market, pair: str = settings.PAIR,
                 sleep: Callable[[float], None] = time.sleep):
        self.chain, self.store, self.forecaster, self.market = chain, store, forecaster, market
        self.pair, self.sleep = pair, sleep
        self.veto_delay = chain.controller.functions.VETO_DELAY().call()

    def retry(self, action: Callable, what: str):
        """Повторює дію після тимчасових збоїв із паузами 1, 2, 4, 8 секунд."""
        for attempt in range(RETRIES):
            try:
                return action()
            except TEMPORARY as error:
                if attempt == RETRIES - 1:
                    raise
                self.store.log(f"{what}: {type(error).__name__}, спроба {attempt + 2} з {RETRIES}", "warn")
                self.sleep(2**attempt)

    def tick(self) -> None:
        """Один прохід: спершу завершує розпочате, потім береться за нову годину."""
        now = self.retry(self.chain.now, "Мережа")
        self.store.set_state("heartbeat", int(time.time()))
        if self.chain.controller.functions.paused().call():
            return self.report_once("pause", "Контролер на паузі, прогнози не подаються", "warn")
        self.store.set_state("pause", "")
        for job in self.store.open_jobs():
            self.advance(job, now)
        period = now // HOUR * HOUR
        if self.store.job(period) is None:
            self.start(period)

    def report_once(self, key: str, message: str, level: str = "info") -> None:
        """Той самий стан не засмічує журнал щокілька секунд."""
        if self.store.get_state(key) != message:
            self.store.log(message, level)
            self.store.set_state(key, message)

    def start(self, period: int) -> None:
        controller = self.chain.controller.functions
        if controller.forecastFor(period).call() != 0:
            return self.report_once("foreign", f"Прогноз на годину {clock(period)} уже подано іншим засобом")
        model_id = controller.activeModel().call()
        if model_id == 0 or self.chain.model(model_id)["artifactHash"] != self.forecaster.artifact_hash:
            return self.report_once("model", "Чинна модель у контракті не збігається з локальним файлом, прогноз не подано", "error")
        self.store.set_state("model", "")
        try:
            report = self.retry(lambda: self.forecaster.report(self.market, self.pair, period, model_id), "Дані біржі")
        except (DataUnavailable, ValueError) as error:
            return self.report_once("data", f"Прогноз на {clock(period)} пропущено: {error}", "error")
        digest = self.store.put_report(report)
        if self.store.create_job(period, digest):
            forecast = report["forecast"]
            self.store.log(f"Прогноз на {clock(period)}: волатильність {forecast['volatility']:.2%}, "
                           f"інтервал {forecast['low']:.2%}–{forecast['high']:.2%}, звіт {digest[:10]}…")
            if report["unusual"]:
                self.store.log(f"Незвичні вхідні дані: {', '.join(report['unusual'])}", "warn")
            self.submit(self.store.job(period), report)

    def advance(self, job: dict, now: int) -> None:
        """Продовжує розпочате завдання з того місця, де воно зупинилося."""
        index = self.chain.controller.functions.forecastFor(job["period"]).call()
        if index == 0:
            return self.resume_submission(job, now)
        forecast = self.chain.forecasts(index - 1, 1)[0]
        if job["forecast_id"] is None:
            if forecast["inputHash"] != job["input_hash"]:
                return self.finish(job, "foreign", f"Годину {clock(job['period'])} зайнято чужим прогнозом", "error")
            self.store.update_job(job["period"], forecast_id=index - 1, status="submitted")
        if forecast["status"] == "Applied":
            return self.finish(job, "applied", f"Прогноз {index - 1} застосовано")
        if forecast["status"] == "Rejected":
            return self.finish(job, "rejected", f"Прогноз {index - 1} відхилив охоронець", "warn")
        if forecast["status"] == "Expired":
            return self.finish(job, "expired", f"Прогноз {index - 1} прострочено", "warn")
        if now >= forecast["submittedAt"] + self.veto_delay:
            self.apply(job, index - 1)

    def resume_submission(self, job: dict, now: int) -> None:
        receipt = None
        if job["submit_tx"]:
            receipt = self.chain.receipt(job["submit_tx"])
            if receipt is None and self.pending(job["submit_tx"]):
                return  # транзакція ще чекає на включення в блок
        if now >= job["period"] + HOUR:
            return self.finish(job, "expired", f"Годину {clock(job['period'])} пропущено", "warn")
        if receipt and receipt["status"] == 1:
            return  # прогноз уже в контракті, але цей вузол ще не бачить нового блоку
        self.submit(job, json.loads(self.store.report(job["input_hash"])))

    def pending(self, tx: str) -> bool:
        try:
            self.chain.web3.eth.get_transaction(tx)
            return True
        except TransactionNotFound:
            return False

    def submit(self, job: dict, report: dict) -> None:
        call = self.chain.controller.functions.submitForecast(
            job["period"], report["forecast"]["ppm"], report["model"]["id"], Web3.to_bytes(hexstr=job["input_hash"]))
        remember = lambda tx: self.store.update_job(job["period"], submit_tx=tx)
        try:
            receipt = self.chain.send(call, remember)
        except Reverted as error:
            return self.finish(job, "failed", f"Контракт відхилив подання: {error}", "error")
        except (*TEMPORARY, Web3RPCError) as error:
            # Невідомо, чи дійшла транзакція. Наступний прохід перевірить це за контрактом.
            return self.store.log(f"Подання не підтверджено ({type(error).__name__}), перевірю пізніше", "warn")
        forecast_id = self.chain.controller.functions.forecastFor(job["period"]).call() - 1
        self.store.update_job(job["period"], forecast_id=forecast_id, status="submitted")
        self.store.log(f"Прогноз {forecast_id} подано, {receipt['gasUsed']} газу, {short(job, 'submit_tx', self.store)}")

    def apply(self, job: dict, forecast_id: int) -> None:
        remember = lambda tx: self.store.update_job(job["period"], apply_tx=tx)
        try:
            self.chain.send(self.chain.controller.functions.applyForecast(forecast_id), remember)
        except Reverted as error:
            if str(error) != "WrongStatus":  # хтось устиг застосувати раніше: стан з'ясується наступного проходу
                self.finish(job, "failed", f"Прогноз {forecast_id} не застосовано: {error}", "error")
            return
        except (*TEMPORARY, Web3RPCError) as error:
            return self.store.log(f"Застосування не підтверджено ({type(error).__name__}), перевірю пізніше", "warn")
        fee = self.chain.controller.functions.currentFee().call()
        self.finish(job, "applied", f"Прогноз {forecast_id} застосовано, комісія {fee / 10_000:.2f} %, {short(job, 'apply_tx', self.store)}")

    def finish(self, job: dict, status: str, message: str, level: str = "info") -> None:
        self.store.update_job(job["period"], status=status)
        self.store.log(message, level)

    def run(self) -> None:
        self.store.log(f"Оракул {self.chain.account.address} запущено, модель {self.forecaster.version}, дані: {self.market.name}")
        while True:
            try:
                self.tick()
            except TEMPORARY as error:
                self.store.log(f"Мережа недоступна: {type(error).__name__}. Наступна спроба за {settings.POLL_SECONDS * 4:.0f} с", "error")
                self.sleep(settings.POLL_SECONDS * 3)
            except Exception as error:  # сервіс не має зупинятися через одну помилку
                self.store.log(f"Помилка: {type(error).__name__}: {error}", "error")
            self.sleep(settings.POLL_SECONDS)


def clock(period: int) -> str:
    return time.strftime("%d.%m %H:%M UTC", time.gmtime(period))


def short(job: dict, column: str, store: Store) -> str:
    return f"{(store.job(job['period'])[column] or '')[:10]}…"


def build() -> Oracle:
    chain = Chain(settings.RPC_URL, settings.DEPLOYMENT, settings.oracle_key())
    store = Store(settings.DATABASE)
    store.bind(chain.identity)
    start = chain.web3.eth.get_block(chain.deployment["block"])["timestamp"]
    forecaster = Forecaster(settings.MODEL_ROOT / settings.MODEL_VERSION)
    return Oracle(chain, store, forecaster, create(settings.SOURCE, settings.REPLAY_FROM, start))


if __name__ == "__main__":
    try:
        build().run()
    except KeyboardInterrupt:
        sys.exit(0)
