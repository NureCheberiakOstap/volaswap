// Головний сценарій теми: ліквідність, обмін, стрибок прогнозу, дорожчий обмін, виведення.
// node scripts/scenario.js --network localhost|sepolia
import { mkdir, writeFile } from "node:fs/promises";
import { parseEther } from "ethers";
import { ReportStore } from "../offchain/store.js";
import { connect, readArgs } from "./context.js";
import { amount, percent } from "./format.js";
import { applyForecast, submitForecast } from "./oracle.js";
import { FAR, PIPS } from "./setup.js";

const { network } = readArgs();
const context = await connect(network);
const { token0, token1, controller, pool, provider, trader } = context;
const store = new ReportStore();
const steps = [];
const record = (name, receipt, note) => {
  steps.push({ name, hash: receipt.hash, gas: Number(receipt.gasUsed), note });
  console.log(`${String(steps.length).padStart(2)}. ${name.padEnd(16)} ${String(receipt.gasUsed).padStart(6)} газу  ${note}`);
  console.log(`    ${receipt.hash}`);
};
const swap = async (label) => {
  const quoted = await pool.quote(token0, parseEther("1"));
  const minimum = (quoted.amountOut * 995n) / 1000n; // допуск 0,5 %
  const tx = await pool.connect(trader).swap(token0, parseEther("1"), minimum, PIPS, FAR);
  record("swap", await tx.wait(), `${label}: 1 tETH = ${amount(quoted.amountOut, 2)} tUSD, комісія ${percent(quoted.fee)}`);
};
const forecast = async (volatility) => {
  const { id, receipt } = await submitForecast(context, store, volatility);
  record("submitForecast", receipt, `прогноз ${id}, волатильність ${percent(volatility)}, ціль ${percent(await controller.targetFee(volatility))}`);
  const before = await controller.currentFee();
  record("applyForecast", await applyForecast(context, id), `комісія ${percent(before)} -> ${percent(await controller.currentFee())}`);
};

const shares = await pool.balanceOf(provider);
const [reserve0, reserve1] = await pool.getReserves();
const add = await pool.connect(provider).addLiquidity(parseEther("10"), (parseEther("10") * reserve1) / reserve0 + 1n, 0, FAR);
record("addLiquidity", await add.wait(), "10 tETH і стільки ж за вартістю tUSD");
const added = (await pool.balanceOf(provider)) - shares;
await swap("спокійний ринок");
await forecast(30_000);
await swap("після першого прогнозу");
if (context.clock.local) { // у справжній мережі другий прогноз довелося б чекати до наступної години
  await forecast(30_000);
  await swap("після другого прогнозу");
}
const [balance0, balance1] = [await token0.balanceOf(provider), await token1.balanceOf(provider)];
const removed = await (await pool.connect(provider).removeLiquidity(added, 0, 0, FAR)).wait();
record(
  "removeLiquidity",
  removed,
  `повернуто ${amount((await token0.balanceOf(provider)) - balance0)} tETH і ${amount((await token1.balanceOf(provider)) - balance1, 2)} tUSD`,
);

const total = steps.reduce((sum, { gas }) => sum + gas, 0);
console.log(`Усього ${total} газу`);
await mkdir("results", { recursive: true });
await writeFile(`results/scenario-${network}.json`, JSON.stringify({ network, total, steps }, null, 2));
store.close();
