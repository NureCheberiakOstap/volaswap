"""Налаштування зі змінних середовища. Приватний ключ потрібен лише оракулу."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

NETWORK = os.environ.get("NETWORK", "localhost")
RPC_URL = os.environ.get("RPC_URL", "http://127.0.0.1:8545") if NETWORK == "localhost" else os.environ.get("SEPOLIA_RPC_URL", "")
# Адреса вузла для браузера. SEPOLIA_RPC_URL може містити особистий ключ, тому назовні не передається.
PUBLIC_RPC_URL = os.environ.get("PUBLIC_RPC_URL") or ("http://127.0.0.1:8545" if NETWORK == "localhost" else "https://ethereum-sepolia-rpc.publicnode.com")
DEPLOYMENT = Path(os.environ.get("DEPLOYMENT", ROOT / f"chain/deployments/{NETWORK}.json"))
DATABASE = Path(os.environ.get("DATABASE", ROOT / "data/volaswap.db"))
MODEL_VERSION = os.environ.get("MODEL_VERSION", "lightgbm-1.0.0")
MODEL_ROOT = ROOT / "ml/models"
RESULTS_DIR = ROOT / "ml/results"

PAIR = "ETHUSDT"
SOURCE = os.environ.get("SOURCE", "binance")  # binance або replay
# Година історії, яка в режимі відтворення відповідає годині розгортання контрактів.
REPLAY_FROM = os.environ.get("REPLAY_FROM", "2026-10-10T12:00")
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", 5))
CONFIRMATIONS = int(os.environ.get("CONFIRMATIONS", 0 if NETWORK == "localhost" else 2))


def oracle_key() -> str:
    key = os.environ.get("ORACLE_PRIVATE_KEY")
    if not key:
        raise SystemExit("Не задано ORACLE_PRIVATE_KEY")
    return key
