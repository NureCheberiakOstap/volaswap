"""Переносить події контрактів у базу, щоб API відповідав без звернень до мережі."""
import json
import threading

from .chain import Chain
from .store import Store

CHUNK = 2000
REORG_DEPTH = 5  # стільки останніх блоків перечитується: мережа може замінити їх іншими


class Indexer:
    def __init__(self, chain: Chain, store: Store, confirmations: int = 0):
        self.chain, self.store, self.confirmations = chain, store, confirmations

    def update(self) -> int:
        """Дочитує нові блоки й повертає номер останнього прочитаного."""
        head = self.chain.web3.eth.block_number - self.confirmations
        start = self.chain.deployment["block"]
        done = int(self.store.get_state("indexed") or start - 1)
        first = max(start, min(done, head) - REORG_DEPTH + 1)
        while first <= head:
            last = min(first + CHUNK - 1, head)
            events = self.chain.events(first, last)
            with self.store.lock, self.store.db:
                self.store.db.execute("DELETE FROM events WHERE block >= ?", (first,))
                self.store.db.executemany(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(e["block"], e["position"], e["tx"], e["time"], e["contract"], e["name"], json.dumps(e["args"])) for e in events])
                self.store.db.execute("INSERT OR REPLACE INTO state VALUES ('indexed', ?)", (str(last),))
            first = last + 1
        return head

    def run(self, stop: threading.Event, pause: float) -> None:
        while not stop.is_set():
            try:
                self.update()
                self.store.set_state("indexer_error", "")
            except Exception as error:  # мережа може тимчасово зникнути, API має працювати далі
                self.store.set_state("indexer_error", f"{type(error).__name__}: {error}"[:200])
            stop.wait(pause)
