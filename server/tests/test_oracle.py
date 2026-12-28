import json

from conftest import START, VETO

from volaswap.oracle import HOUR, Oracle
from volaswap.store import hash_of


def messages(world):
    return " | ".join(row["message"] for row in world.store.journal(50))


def test_forecast_is_submitted_then_applied_after_veto_delay(world):
    world.oracle.tick()
    assert world.controller.items[0]["status"] == "Pending"
    world.controller.time += VETO - 1
    world.oracle.tick()
    assert world.controller.items[0]["status"] == "Pending"
    world.controller.time += 1
    world.oracle.tick()
    assert world.controller.items[0]["status"] == "Applied"
    assert world.store.job(START)["status"] == "applied"


def test_same_hour_is_never_processed_twice(world):
    for _ in range(10):
        world.oracle.tick()
        world.controller.time += 60
    assert len(world.controller.items) == 1
    assert len(world.chain.transactions) == 2  # одне подання й одне застосування


def test_every_new_hour_gets_its_own_forecast(world):
    world.oracle.tick()
    world.controller.time += HOUR
    world.oracle.tick()
    assert [item["periodStart"] for item in world.controller.items] == [START, START + HOUR]


def test_restart_continues_unfinished_work(world):
    world.oracle.tick()
    world.controller.time += VETO
    restarted = Oracle(world.chain, world.store, world.forecaster, world.market, "ETHUSDT", world.pauses.append)
    restarted.tick()
    assert [item["status"] for item in world.controller.items] == ["Applied"]


def test_lost_confirmation_does_not_cause_second_submission(world):
    world.chain.lose_confirmation = True
    world.oracle.tick()
    assert "не підтверджено" in messages(world)
    world.oracle.tick()
    assert len(world.controller.items) == 1
    assert world.store.job(START)["status"] == "submitted"
    assert world.store.job(START)["forecast_id"] == 0


def test_temporary_failures_are_retried_with_growing_pauses(world):
    world.chain.network_failures = 2
    world.market.failures = 1
    world.oracle.tick()
    assert world.pauses == [1, 2, 1]
    assert len(world.controller.items) == 1


def test_stored_report_matches_hash_in_contract(world):
    world.oracle.tick()
    item = world.controller.items[0]
    body = world.store.report(item["inputHash"])
    assert hash_of(body) == item["inputHash"]
    assert json.loads(body)["forecast"]["ppm"] == item["volatility"]


def test_unregistered_model_is_not_used(world):
    world.controller.artifact_hash = "0x" + "00" * 32
    world.oracle.tick()
    world.oracle.tick()
    assert not world.controller.items
    assert messages(world).count("не збігається") == 1  # повідомлення не повторюється


def test_incomplete_hour_gives_no_forecast(world):
    world.market.incomplete = True
    world.oracle.tick()
    assert not world.controller.items
    assert "неповна" in messages(world)


def test_rejected_forecast_is_left_alone(world):
    world.oracle.tick()
    world.controller.items[0]["status"] = "Rejected"
    world.controller.time += VETO
    world.oracle.tick()
    assert world.store.job(START)["status"] == "rejected"
    assert len(world.chain.transactions) == 1


def test_forecast_applied_by_someone_else_is_accepted(world):
    world.oracle.tick()
    world.controller.items[0]["status"] = "Applied"
    world.oracle.tick()
    assert world.store.job(START)["status"] == "applied"


def test_paused_contract_receives_nothing(world):
    world.controller.is_paused = True
    world.oracle.tick()
    assert not world.controller.items
    world.controller.is_paused = False
    world.oracle.tick()
    assert len(world.controller.items) == 1


def test_missed_hour_is_closed(world):
    world.oracle.tick()
    world.controller.time += 2 * HOUR
    world.oracle.tick()
    assert world.store.job(START)["status"] == "expired"
