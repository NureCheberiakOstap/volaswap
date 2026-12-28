// Позаланцюгове сховище й заглушка оракула разом із контрактами.
import assert from "node:assert/strict";
import { test } from "node:test";
import { network } from "hardhat";
import { ReportStore, hashOf } from "../../offchain/store.js";
import { applyForecast, freePeriod, submitForecast } from "../../scripts/oracle.js";
import { HOUR } from "../../scripts/context.js";
import { deployAll } from "../../scripts/setup.js";

async function prepare() {
  const { ethers } = await network.create();
  const [admin, oracle, guardian] = await ethers.getSigners();
  const parts = await deployAll(ethers, { admin: admin.address, oracle: oracle.address, guardian: guardian.address });
  const controller = parts.controller.contract;
  await controller.registerModel("stub", ethers.id("model"), ethers.id("card"));
  const now = async () => (await ethers.provider.getBlock("latest")).timestamp;
  const clock = {
    local: true,
    now,
    hour: async () => Math.floor((await now()) / HOUR) * HOUR,
    waitUntil: async (time) => {
      if ((await now()) >= time) return;
      await ethers.provider.send("evm_setNextBlockTimestamp", [time]);
      await ethers.provider.send("evm_mine", []);
    },
  };
  await clock.waitUntil((await clock.hour()) + HOUR);
  return { controller, oracle, clock, store: new ReportStore(":memory:") };
}

test("звіт знаходиться за хешем із контракту й проходить перевірку", async () => {
  const context = await prepare();
  const { id } = await submitForecast(context, context.store, 9000);
  const [{ inputHash, volatility, modelId }] = await context.controller.getForecasts(id, 1);
  const { status, body } = context.store.verify(inputHash);
  assert.equal(status, "ok");
  assert.equal(JSON.parse(body).volatility, Number(volatility));
  assert.equal(modelId, 1n);
});

test("зміна одного символу у звіті виявляється", async () => {
  const context = await prepare();
  const { inputHash } = await submitForecast(context, context.store, 9000);
  context.store.db.prepare("UPDATE reports SET body = replace(body, '9000', '9001')").run();
  const { status, actual } = context.store.verify(inputHash);
  assert.equal(status, "tampered");
  assert.notEqual(actual, inputHash);
});

test("видалений звіт позначається як відсутній", () => {
  assert.equal(new ReportStore(":memory:").verify(hashOf("немає")).status, "missing");
});

test("повторне збереження не створює другого запису", () => {
  const store = new ReportStore(":memory:");
  assert.equal(store.put({ a: 1 }), store.put({ a: 1 }));
  assert.equal(store.db.prepare("SELECT count(*) AS n FROM reports").get().n, 1);
});

test("заглушка подає та застосовує прогноз", async () => {
  const context = await prepare();
  const { id } = await submitForecast(context, context.store, 30_000);
  await applyForecast(context, id);
  assert.equal(await context.controller.currentFee(), 4000n);
});

test("заглушка бере наступну годину, якщо на поточну прогноз уже є", async () => {
  const context = await prepare();
  const hour = await context.clock.hour();
  for (const expected of [hour, hour + HOUR, hour + 2 * HOUR]) {
    // Третій виклик перемотує час: обидві доступні години вже зайняті.
    assert.equal(await freePeriod(context), expected);
    await submitForecast(context, context.store, 9000);
  }
});
