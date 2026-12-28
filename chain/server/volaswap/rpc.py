"""З'єднання з публічним вузлом, сервери якого відстають один від одного.

За однією адресою стоїть кілька серверів. Відсталий сервер віддає старий nonce або ще не бачить
щойно поданого прогнозу. Тому запам'ятовуємо найновіший побачений блок і просимо стан саме на ньому.
"""
import time

from web3 import HTTPProvider

ATTEMPTS = 15
PAUSE = 2  # секунди, разом до пів хвилини – більше за два блоки Ethereum
FRESH = 120  # секунди, після цього відсталі сервери вже наздогнали мережу
# У цих методів номер блоку – другий параметр.
STATE_METHODS = {"eth_call", "eth_estimateGas", "eth_getCode", "eth_getBalance"}


class SteadyProvider(HTTPProvider):
    head, seen_at = 0, 0.0

    def make_request(self, method, params):
        params = list(params)
        block = params[1] if len(params) > 1 else "latest"
        fresh = time.monotonic() - self.seen_at < FRESH
        if method in STATE_METHODS and block in ("latest", "pending") and self.head and fresh:
            return self.at_head(method, params)
        if method == "eth_getTransactionCount" and block == "pending" and self.head and fresh:
            return self.transaction_count(params)
        if method == "eth_getBlockByNumber" and params[0] == "latest":
            return self.latest_block(params)
        response = super().make_request(method, params)
        if method == "eth_blockNumber" and response.get("result"):
            self.see(response["result"])
            return {**response, "result": hex(self.head)}
        if method == "eth_getTransactionReceipt" and response.get("result"):
            self.see(response["result"]["blockNumber"])
        return response

    def see(self, block: str) -> None:
        if int(block, 16) > self.head:
            self.head, self.seen_at = int(block, 16), time.monotonic()

    def at_head(self, method, params):
        """Відсталий сервер потрібного блоку не знає, тоді запит повторюється."""
        pinned = [params[0], hex(self.head), *params[2:]]
        for attempt in range(ATTEMPTS):
            response = super().make_request(method, pinned)
            error = response.get("error")
            if not error or error.get("code") == 3 or "revert" in error.get("message", "").lower():
                break
            time.sleep(PAUSE)
        return response

    def transaction_count(self, params):
        """Очікувані транзакції знає не кожен сервер, підтверджені видно в останньому блоці."""
        pending = super().make_request("eth_getTransactionCount", params)
        mined = self.at_head("eth_getTransactionCount", params)
        counts = [int(response["result"], 16) for response in (pending, mined) if response.get("result")]
        return {**pending, "result": hex(max(counts))} if counts else pending

    def latest_block(self, params):
        for attempt in range(ATTEMPTS):
            response = super().make_request("eth_getBlockByNumber", params)
            block = response.get("result")
            if block:
                self.see(block["number"])
                if int(block["number"], 16) >= self.head:
                    break
            time.sleep(PAUSE)
        return response
