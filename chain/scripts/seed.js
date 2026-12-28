// Демонстраційні дані: токени, початкова ліквідність, версія моделі та кілька прогнозів.
// node scripts/seed.js --network localhost|sepolia [--basic]
// --basic готує лише токени й ліквідність: модель і прогнози додасть справжній оракул.
import { MaxUint256, id, parseEther } from "ethers";
import { ReportStore } from "../offchain/store.js";
import { connect, HOUR, readArgs } from "./context.js";
import { percent } from "./format.js";
import { applyForecast, STUB_MODEL, submitForecast } from "./oracle.js";
import { FAR } from "./setup.js";

const HISTORY = [5200, 6100, 9800, 14500, 11200, 7400]; // волатильність за годину, мільйонні частки

const args = readArgs({ basic: { type: "boolean" } });
const context = await connect(args.network);
const { token0, token1, controller, pool, admin, guardian, provider, trader, clock } = context;
const send = async (transaction) => (await transaction).wait();
const store = new ReportStore();

for (const user of new Set([provider, trader])) {
  await send(token0.mint(user, parseEther("1000")));
  await send(token1.mint(user, parseEther("1700000")));
  for (const token of [token0, token1]) await send(token.connect(user).approve(pool, MaxUint256));
}
if ((await pool.totalSupply()) === 0n) {
  await send(pool.connect(provider).addLiquidity(parseEther("200"), parseEther("333000"), 0, FAR));
}
console.log("Токени видано, ліквідність додано");
if (args.basic) process.exit();

if ((await controller.activeModel()) === 0n) {
  // Справжній файл моделі з'явиться в ЛР 3, заглушка реєструється під власною назвою.
  await send(controller.connect(admin).registerModel(STUB_MODEL, id("stub model"), id("stub card")));
}

// У справжній мережі час не перемотується, тому там подається лише один прогноз.
for (const volatility of clock.local ? HISTORY : HISTORY.slice(0, 1)) {
  if (clock.local) await clock.waitUntil((await clock.hour()) + HOUR);
  const forecast = await submitForecast(context, store, volatility);
  await applyForecast(context, forecast.id);
  console.log(`Прогноз ${forecast.id}: волатильність ${percent(volatility)}, комісія ${percent(await controller.currentFee())}`);
}
if (clock.local) {
  await clock.waitUntil((await clock.hour()) + HOUR);
  const { id: rejected } = await submitForecast(context, store, 990_000);
  await send(controller.connect(guardian).rejectForecast(rejected, "неможливе значення"));
  console.log(`Прогноз ${rejected}: волатильність ${percent(990_000)}, відхилив охоронець`);
  await clock.waitUntil((await clock.hour()) + HOUR);
}
store.close();
