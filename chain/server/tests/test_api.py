import json

import pytest
from fastapi.testclient import TestClient

from conftest import FakeChain
from volaswap import settings
from volaswap.api import create_app
from volaswap.store import Store, hash_of

EVENTS = [
    (5, 0, "ForecastSubmitted", {"id": 0, "volatility": 9000}),
    (6, 0, "ForecastApplied", {"id": 0, "previousFee": 3000, "newFee": 4000}),
    (7, 1, "Swapped", {"amountIn": "1000000000000000000", "fee": 4000}),
]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MODEL_ROOT", tmp_path)
    monkeypatch.setattr(settings, "RESULTS_DIR", tmp_path)
    (tmp_path / "model-1").mkdir()
    (tmp_path / "model-1/card.md").write_text("# Картка", encoding="utf-8")
    (tmp_path / "test.csv").write_text("model,qlike\nhar,0.3\n")
    store = Store(":memory:")
    store.bind(FakeChain("0x").identity)
    for block, position, name, args in EVENTS:
        store.run("INSERT INTO events VALUES (?, ?, ?, ?, 'controller', ?, ?)", block, position, f"0x{block}", 1000 + block, name, json.dumps(args))
    with TestClient(create_app(store, FakeChain("0x"), index=False)) as client:
        yield client, store


def test_config_describes_contracts_without_secrets(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setenv("ORACLE_PRIVATE_KEY", "0xsecret")
    response = client.get("/api/config")
    assert response.json()["chainId"] == 31337
    assert response.json()["contracts"]["controller"]["address"] == "0xController"
    assert "secret" not in response.text


def test_status_counts_records(setup):
    client, store = setup
    assert client.get("/api/status").json()["oracleSeconds"] is None
    store.set_state("heartbeat", 1)
    store.set_state("indexed", 7)
    status = client.get("/api/status").json()
    assert (status["events"], status["indexedBlock"]) == (3, 7)
    assert status["oracleSeconds"] > 1000


def test_report_is_returned_byte_for_byte(setup):
    client, store = setup
    digest = store.put_report({"text": "звіт", "value": 0.1})
    response = client.get(f"/api/reports/{digest}")
    assert response.status_code == 200
    assert hash_of(response.text) == digest


def test_tampered_report_no_longer_matches_its_hash(setup):
    client, store = setup
    digest = store.put_report({"value": 9000})
    store.run("UPDATE reports SET body = replace(body, '9000', '1000')")
    assert hash_of(client.get(f"/api/reports/{digest}").text) != digest


def test_unknown_report_is_404(setup):
    assert setup[0].get(f"/api/reports/0x{'0' * 64}").status_code == 404


@pytest.mark.parametrize("digest", ["0x12", "x" * 66, "0x" + "G" * 64, "' OR 1=1 --"])
def test_malformed_hash_is_rejected(setup, digest):
    assert setup[0].get(f"/api/reports/{digest}").status_code == 422


def test_events_are_newest_first_and_filtered(setup):
    client, _ = setup
    assert [e["block"] for e in client.get("/api/events").json()] == [7, 6, 5]
    assert [e["name"] for e in client.get("/api/events?name=ForecastApplied").json()] == ["ForecastApplied"]
    assert len(client.get("/api/events?limit=1").json()) == 1


def test_event_filter_is_not_vulnerable_to_injection(setup):
    client, _ = setup
    assert client.get("/api/events", params={"name": "x' OR '1'='1"}).json() == []


@pytest.mark.parametrize("limit", [0, -1, 501, "abc"])
def test_limit_is_bounded(setup, limit):
    assert setup[0].get(f"/api/events?limit={limit}").status_code == 422


def test_journal_shows_latest_records(setup):
    client, store = setup
    store.log("перший")
    store.log("другий", "error")
    assert [r["message"] for r in client.get("/api/journal").json()] == ["другий", "перший"]


def test_model_card_is_served(setup):
    client, _ = setup
    assert client.get("/api/models/model-1/card").text == "# Картка"
    assert client.get("/api/models/model-2/card").status_code == 404


@pytest.mark.parametrize("version", ["..%2F..%2F.env", "..", "a/b", "A"])
def test_card_path_cannot_leave_the_folder(setup, version):
    assert setup[0].get(f"/api/models/{version}/card").status_code in (404, 422)


def test_results_are_limited_to_known_tables(setup):
    client, _ = setup
    assert client.get("/api/results/test").json() == [{"model": "har", "qlike": "0.3"}]
    assert client.get("/api/results/simulation").status_code == 404
    assert client.get("/api/results/secret").status_code == 422


def test_api_is_read_only_and_documented(setup):
    paths = setup[0].get("/openapi.json").json()["paths"]
    assert len(paths) == 7
    for operations in paths.values():
        assert list(operations) == ["get"]
        assert operations["get"]["summary"]


def test_new_deployment_clears_old_history(setup):
    _, store = setup
    digest = store.put_report({"value": 1})
    store.bind("31337:0xOther")
    assert store.run("SELECT * FROM events") == []
    assert store.report(digest)  # звіти адресуються за вмістом, тому лишаються
