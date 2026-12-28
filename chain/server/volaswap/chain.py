"""Доступ до контрактів через web3.py."""
import json
from pathlib import Path

from web3 import Web3
from web3.exceptions import ContractCustomError, ContractLogicError, TransactionNotFound
from web3.logs import DISCARD

from .rpc import SteadyProvider

STATUSES = ["None", "Pending", "Applied", "Rejected", "Expired"]
FORECAST_FIELDS = ["periodStart", "submittedAt", "volatility", "fee", "modelId", "status", "inputHash"]


class Reverted(Exception):
    """Контракт відхилив транзакцію. Повторювати її немає сенсу."""


class Chain:
    def __init__(self, rpc_url: str, deployment_file: Path, private_key: str | None = None):
        self.deployment = json.loads(Path(deployment_file).read_text(encoding="utf-8"))
        provider = Web3.HTTPProvider if self.deployment["network"] == "localhost" else SteadyProvider
        self.web3 = Web3(provider(rpc_url, request_kwargs={"timeout": 10}))
        self.contracts = {
            key: self.web3.eth.contract(address=item["address"], abi=item["abi"])
            for key, item in self.deployment["contracts"].items()
        }
        self.controller = self.contracts["controller"]
        self.account = self.web3.eth.account.from_key(private_key) if private_key else None
        self.errors = {
            "0x" + Web3.keccak(text=f"{entry['name']}({','.join(arg['type'] for arg in entry['inputs'])})")[:4].hex(): entry["name"]
            for contract in self.deployment["contracts"].values() for entry in contract["abi"] if entry["type"] == "error"
        }

    @property
    def identity(self) -> str:
        """Хеш блоку розгортання відрізняє нову локальну мережу від старої, хоча адреси в них однакові."""
        block = self.web3.eth.get_block(self.deployment["block"])
        return f"{self.deployment['chainId']}:{self.controller.address}:{Web3.to_hex(block['hash'])}"

    def now(self) -> int:
        return self.web3.eth.get_block("latest")["timestamp"]

    def forecasts(self, offset: int, limit: int) -> list[dict]:
        rows = self.controller.functions.getForecasts(offset, limit).call()
        result = []
        for i, row in enumerate(rows):
            item = dict(zip(FORECAST_FIELDS, row))
            item |= {"id": offset + i, "status": STATUSES[item["status"]], "inputHash": Web3.to_hex(item["inputHash"])}
            result.append(item)
        return result

    def model(self, model_id: int) -> dict:
        artifact, card, version = self.controller.functions.getModel(model_id).call()
        return {"id": model_id, "version": version, "artifactHash": Web3.to_hex(artifact), "cardHash": Web3.to_hex(card)}

    def explain(self, error: Exception) -> str:
        data = getattr(error, "data", None)
        if isinstance(data, str) and data[:10] in self.errors:
            return self.errors[data[:10]]
        return str(error)

    def send(self, call, on_hash=lambda tx: None) -> dict:
        """Спершу пробний виклик, потім транзакція. on_hash отримує хеш до підтвердження."""
        sender = self.account.address
        try:
            transaction = call.build_transaction({
                "from": sender, "nonce": self.web3.eth.get_transaction_count(sender, "pending")})
        except (ContractCustomError, ContractLogicError) as error:
            raise Reverted(self.explain(error)) from error
        signed = self.account.sign_transaction(transaction)
        on_hash(Web3.to_hex(signed.hash))  # записується раніше за відправку, щоб збій не загубив транзакцію
        self.web3.eth.send_raw_transaction(signed.raw_transaction)
        return self.wait(Web3.to_hex(signed.hash))

    def wait(self, tx: str, timeout: float = 180) -> dict:
        receipt = self.web3.eth.wait_for_transaction_receipt(tx, timeout=timeout, poll_latency=0.5)
        if receipt["status"] != 1:
            raise Reverted(f"транзакцію {tx} відхилено")
        return receipt

    def receipt(self, tx: str) -> dict | None:
        try:
            return self.web3.eth.get_transaction_receipt(tx)
        except TransactionNotFound:
            return None

    def events(self, first: int, last: int) -> list[dict]:
        """Події всіх контрактів у проміжку блоків."""
        addresses = {contract.address: (key, contract) for key, contract in self.contracts.items()}
        logs = self.web3.eth.get_logs({"fromBlock": first, "toBlock": last, "address": list(addresses)})
        times, result = {}, []
        for log in logs:
            key, contract = addresses[log["address"]]
            decoded = self._decode(contract, log)
            if decoded is None:
                continue
            block = log["blockNumber"]
            times.setdefault(block, None)
            if times[block] is None:
                times[block] = self.web3.eth.get_block(block)["timestamp"]
            result.append({
                "block": block, "position": log["logIndex"], "tx": Web3.to_hex(log["transactionHash"]),
                "time": times[block], "contract": key, "name": decoded["event"],
                "args": {name: Web3.to_hex(v) if isinstance(v, bytes) else str(v) if isinstance(v, int) and v > 2**53 else v
                         for name, v in decoded["args"].items()},
            })
        return result

    @staticmethod
    def _decode(contract, log):
        for event in contract.events:
            decoded = event().process_receipt({"logs": [log]}, errors=DISCARD)
            if decoded:
                return decoded[0]
        return None
