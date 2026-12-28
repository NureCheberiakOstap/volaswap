// Проходить головний і негативні сценарії в браузері: node e2e/scenario.mjs
// Замість MetaMask сторінка отримує тестовий провайдер EIP-1193, який передає запити
// локальному вузлу Hardhat. Перед запуском мають працювати вузол, оракул і API (див. README).
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "playwright";

const RPC = process.env.RPC_URL ?? "http://127.0.0.1:8545", APP = process.env.APP ?? "http://127.0.0.1:8000";
const OUT = process.env.OUT ?? "docs/img", HOUR = 3600, VETO = 120;
const HOURS = Number(process.env.HOURS ?? 8); // скільки годин історії відтворити
await mkdir(OUT, { recursive: true });

const rpc = async (method, params = []) => (await (await fetch(RPC, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method, params }),
})).json());
const api = async (path) => (await fetch(`${APP}/api/${path}`)).json();
const accounts = (await rpc("eth_accounts")).result;
const [ADMIN, , GUARDIAN, PROVIDER, TRADER, STRANGER] = [0, 1, 2, 3, 4, 5];
const now = async () => Number((await rpc("eth_getBlockByNumber", ["latest", false])).result.timestamp);
const forward = async (seconds) => { await rpc("evm_increaseTime", [seconds]); await rpc("evm_mine"); };
const log = [];

async function until(check, what, timeout = 30_000) {
  const limit = Date.now() + timeout;
  while (Date.now() < limit) {
    if (await check()) return;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  throw new Error(`Не дочекалися: ${what}`);
}
const count = async (name) => (await api(`events?name=${name}&limit=500`)).length;

const browser = await chromium.launch({ executablePath: process.env.CHROME, args: ["--no-sandbox"] });
async function open(index, chainId) {
  const page = await (await browser.newContext({ viewport: { width: 1180, height: 760 }, deviceScaleFactor: 1.5 })).newPage();
  page.on("pageerror", (error) => { throw error; });
  await page.exposeFunction("rpcCall", async (method, params) => {
    if (method === "eth_requestAccounts" || method === "eth_accounts") return { result: [accounts[index]] };
    if (method === "eth_chainId" && chainId) return { result: chainId };
    return rpc(method, params);
  });
  await page.addInitScript(() => {
    window.ethereum = { on() {}, async request({ method, params }) {
      const { result, error } = await window.rpcCall(method, params ?? []);
      if (error) throw Object.assign(new Error(error.message), { code: error.code, data: error.data?.data ?? error.data });
      return result;
    } };
  });
  await page.goto(APP);
  await page.click("#connect");
  if (!chainId) await page.waitForSelector("#account span");
  return page;
}
const shot = (page, name) => page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });
const tab = (page, name) => page.click(`[data-tab=${name}]`);
/** Чекає на результат останньої транзакції та записує її хеш. */
async function done(page, title, state = "ok") {
  const item = page.locator(`#transactions li.${state}`, { hasText: title }).first();
  await item.waitFor({ timeout: 20_000 });
  const text = await item.textContent();
  log.push({ title, hash: text.match(/0x[0-9a-f]{64}/)?.[0] ?? null, text });
  return text;
}

const wrong = await open(TRADER, "0x1");
await wrong.waitForSelector("text=іншої мережі");
await shot(wrong, "ui_00_network");
await wrong.close();

// 1. Постачальник додає ліквідність.
const provider = await open(PROVIDER);
await tab(provider, "liquidity");
await provider.fill("[name=amount0]", "10");
await provider.click("#add-form button");
await done(provider, "Додавання ліквідності");
await shot(provider, "ui_01_add");

// 2. Трейдер обмінює за базовою комісією.
const trader = await open(TRADER);
const swap = async (value) => {
  await tab(trader, "swap");
  await trader.fill("[name=amount]", value);
  await trader.waitForSelector("#quote dd");
  await trader.click("#swap-button:not([disabled])");
};
await swap("1");
await done(trader, "Обмін");
await shot(trader, "ui_02_swap");

// 3. Оракул подає прогнози, охоронець бачить кожен із них до застосування.
const guardian = await open(GUARDIAN);
await tab(guardian, "manage");
await until(async () => (await count("ForecastSubmitted")) > 0, "перший прогноз");
await guardian.waitForSelector("text=Відхилити прогноз");
await shot(guardian, "ui_03_guardian");
for (let hour = 0; hour < HOURS; hour++) {
  const [submitted, applied] = [await count("ForecastSubmitted"), await count("ForecastApplied")];
  await forward(VETO);
  await until(async () => (await count("ForecastApplied")) > applied, "застосування");
  await forward(HOUR - ((await now()) % HOUR));
  await until(async () => (await count("ForecastSubmitted")) > submitted, "новий прогноз");
}

// 4. Рішення моделі після стрибка волатильності.
await tab(trader, "decision");
await trader.locator("#decision-list button", { hasText: "застосовано" }).first().click();
await trader.waitForSelector(".factors");
await trader.waitForSelector("text=Звіт справжній");
await shot(trader, "ui_04_decision");

// 5. Обмін за новою комісією.
await swap("1");
await until(async () => (await count("Swapped")) >= 2, "другий обмін");
await done(trader, "Обмін");
await shot(trader, "ui_05_swap");

// 6. Охоронець відхиляє прогноз, що очікує.
await guardian.locator("#veto input").first().fill("Перевірка права вето");
await guardian.click("text=Відхилити прогноз");
await done(guardian, "Відхилення прогнозу");
await shot(guardian, "ui_06_rejected");

// 7. Негативні сценарії: чужа роль і підмінений звіт.
const stranger = await open(STRANGER);
assert.equal(await stranger.isVisible("[data-tab=manage]"), false);
// Кнопки приховано, тому форму адміністратора показуємо примусово, як це зробив би зловмисник.
await stranger.evaluate(() => {
  for (const node of document.querySelectorAll("[data-view]")) node.hidden = node.dataset.view !== "manage";
  document.querySelector("#admin").hidden = false;
});
for (const [name, value] of Object.entries({ minFee: "0", baseFee: "0", maxFee: "2", maxStep: "2", sensitivity: "1" })) {
  await stranger.fill(`#config-form [name=${name}]`, value);
}
await stranger.click("#config-form button");
assert.match(await done(stranger, "Зміна параметрів", "fail"), /не має потрібної ролі/);
await stranger.locator("main").screenshot({ path: `${OUT}/ui_07_role.png` });

execFileSync("node", ["offchain/tamper.js", "--id", "2"], { cwd: "chain", stdio: "inherit" });
await tab(trader, "audit");
await trader.click("#verify-all");
await trader.waitForSelector("text=Звіт підмінено");
await trader.click("#models button >> nth=-1");
await trader.waitForSelector("text=Хеш картки збігається");
await shot(trader, "ui_08_audit");
execFileSync("node", ["offchain/tamper.js", "--id", "2", "--restore"], { cwd: "chain", stdio: "inherit" });

// 8. Постачальник забирає ліквідність, охоронець зупиняє обміни.
await tab(provider, "liquidity");
await provider.fill("[name=part]", "50");
await provider.click("#remove-form button");
await done(provider, "Виведення ліквідності");
await shot(provider, "ui_09_remove");
await guardian.click("text=Зупинити обміни");
await done(guardian, "Зупинка: обміни");
await swap("1");
assert.match(await done(trader, "Обмін", "fail"), /зупинено/);
await trader.waitForSelector("#notice:not([hidden])");
await shot(trader, "ui_10_paused");
await guardian.click("text=Відновити обміни");
await done(guardian, "Відновлення: обміни");
await tab(guardian, "monitor");
await guardian.waitForSelector("#events td");
await until(async () => (await guardian.textContent("#events")).includes("Відновлено"), "подію в моніторі");
await shot(guardian, "ui_11_monitor");
const admin = await open(ADMIN);
await tab(admin, "manage");
await admin.waitForSelector("#admin:not([hidden])");
await shot(admin, "ui_12_admin");

const journal = await api("journal?limit=100");
assert.equal(new Set((await api("events?name=ForecastSubmitted&limit=500")).map((e) => e.args.periodStart)).size, await count("ForecastSubmitted"));
await writeFile("e2e/transactions.json", JSON.stringify(log, null, 2));
console.log(`Сценарій пройдено: ${log.length} дій, прогнозів ${await count("ForecastSubmitted")}, записів у журналі ${journal.length}`);
await browser.close();
