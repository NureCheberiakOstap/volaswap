// Досліди з контрактами: node scripts/experiments.js growth|latency|throughput [--network localhost] [--count 30]
import { mkdir, writeFile } from "node:fs/promises";
import { performance } from "node:perf_hooks";
import { parseArgs } from "node:util";
import { NonceManager, parseEther } from "ethers";
import { network } from "hardhat";
import { connect, HOUR } from "./context.js";
import { deployAll, FAR, PIPS } from "./setup.js";

const { values: args, positionals: [experiment] } = parseArgs({
  allowPositionals: true,
  options: { network: { type: "string", default: "localhost" }, count: { type: "string", default: "30" } },
});
const REPEATS = 5;
const save = async (name, rows) => {
  await mkdir("../experiments/results", { recursive: true });
  const columns = Object.keys(rows[0]);
  await writeFile(`../experiments/results/${name}.csv`, [columns, ...rows.map((row) => columns.map((c) => row[c]))].map((line) => line.join(",")).join("\n") + "\n");
  console.log(`${name}: ${rows.length} рядків`);
};
const gasOf = async (transaction) => Number((await (await transaction).wait()).gasUsed);

/** Чи дорожчають операції, коли записів більше або вхідні дані довші. */
async function growth() {
  const { ethers } = await network.create();
  const [admin, oracle, guardian, trader] = await ethers.getSigners();
  const parts = await deployAll(ethers, { admin: admin.address, oracle: oracle.address, guardian: guardian.address });
  const { token0, token1, controller, pool } = Object.fromEntries(Object.entries(parts).map(([key, { contract }]) => [key, contract]));
  for (const token of [token0, token1]) {
    await token.mint(trader, parseEther("1000000"));
    await token.connect(trader).approve(pool, 2n ** 256n - 1n);
  }
  await pool.connect(trader).addLiquidity(parseEther("1000"), parseEther("1000"), 0, FAR);
  await pool.connect(trader).swap(token0, 1000, 0, PIPS, FAR);
  await controller.registerModel("m", ethers.id("m"), ethers.id("m"));
  const rows = [];
  const marks = [1, 10, 50, 100, 250, 500, 1000];
  const jump = async (time) => {
    await ethers.provider.send("evm_setNextBlockTimestamp", [time]);
    await ethers.provider.send("evm_mine", []);
  };
  let hour = Math.ceil(((await ethers.provider.getBlock("latest")).timestamp + 1) / HOUR) * HOUR;
  for (let i = 0; i < marks.at(-1) + REPEATS; i++, hour += HOUR) {
    await jump(hour);
    const submit = await gasOf(controller.connect(oracle).submitForecast(hour, 9000 + (i % 7), 1, ethers.id(String(i))));
    await jump(hour + 125);
    const apply = await gasOf(controller.applyForecast(i));
    const mark = marks.find((m) => i >= m && i < m + REPEATS);
    if (!mark) continue;
    const swap = await gasOf(pool.connect(trader).swap(token0, parseEther("1"), 0, PIPS, FAR));
    for (const [operation, gas] of Object.entries({ submitForecast: submit, applyForecast: apply, swap })) rows.push({ operation, records: mark, repeat: i - mark, gas });
  }
  await save("gas_records", rows);

  const sizes = [];
  for (const length of [0, 32, 64, 128, 256, 512, 1024]) {
    for (let repeat = 0; repeat < REPEATS; repeat++, hour += HOUR) {
      await jump(hour);
      await controller.connect(oracle).submitForecast(hour, 9000, await controller.activeModel(), ethers.id("x"));
      const id = (await controller.forecastCount()) - 1n;
      sizes.push({ operation: "rejectForecast", bytes: length, repeat, gas: await gasOf(controller.connect(guardian).rejectForecast(id, "r".repeat(length))) });
      sizes.push({ operation: "registerModel", bytes: length, repeat, gas: await gasOf(controller.registerModel("v".repeat(length), ethers.id("m"), ethers.id("m"))) });
    }
  }
  await save("gas_input", sizes);
  const reads = [];
  for (const limit of [1, 10, 50, 100, 250, 500, 1000]) reads.push({ limit, gas: Number(await controller.getForecasts.estimateGas(0, limit)) - 21000 });
  await save("gas_read", reads);
}

/** Час від відправки до підтвердження. Локально ще й з блоками раз на 12 секунд, як в Ethereum. */
async function latency() {
  const context = await connect(args.network);
  const { pool, token0, token1, trader, ethers } = context;
  const count = Number(args.count);
  const rows = [];
  const measure = async (mode, action) => {
    const started = performance.now();
    const receipt = await (await action()).wait();
    rows.push({ mode, repeat: rows.filter((row) => row.mode === mode).length, seconds: ((performance.now() - started) / 1000).toFixed(4), gas: receipt.gasUsed });
  };
  const signer = new NonceManager(trader);
  const swap = (i) => pool.connect(signer).swap(i % 2 ? token1 : token0, parseEther(i % 2 ? "1.6" : "0.001"), 0, PIPS, FAR, { gasLimit: 200_000 });
  if (args.network !== "localhost") {
    for (let i = 0; i < count; i++) await measure(args.network, () => swap(i));
    const sorted = rows.map((row) => Number(row.seconds)).sort((a, b) => a - b);
    const quantile = (q) => sorted[Math.ceil(q * sorted.length) - 1].toFixed(2);
    console.log(`Транзакцій: ${count}, медіана ${quantile(0.5)} с, 95-й перцентиль ${quantile(0.95)} с, максимум ${quantile(1)} с`);
    return save(`latency_${args.network}`, rows);
  }
  for (let i = 0; i < count; i++) await measure("миттєві блоки", () => swap(i));
  await ethers.provider.send("evm_setAutomine", [false]);
  await ethers.provider.send("evm_setIntervalMining", [12_000]);
  try {
    // Обміни надходять у випадкові моменти впродовж хвилини, як від незалежних користувачів.
    await Promise.all(Array.from({ length: count }, async (_, i) => {
      await new Promise((resolve) => setTimeout(resolve, Math.random() * 60_000));
      await measure("блоки раз на 12 с", () => swap(i));
    }));
  } finally {
    await ethers.provider.send("evm_setIntervalMining", [0]);
    await ethers.provider.send("evm_setAutomine", [true]);
  }
  await save("latency_local", rows);
}

/** Скільки обмінів за секунду обробляє локальний вузол: усі надходять одночасно й потрапляють в один блок. */
async function throughput() {
  const { pool, token0, trader, ethers } = await connect(args.network);
  const rows = [];
  await ethers.provider.send("evm_setAutomine", [false]);
  try {
    for (const users of [10, 50, 100, 200]) {
      for (let repeat = 0; repeat < REPEATS; repeat++) {
        const base = await ethers.provider.getTransactionCount(trader);
        const started = performance.now();
        const sent = await Promise.all(Array.from({ length: users }, async (_, i) => {
          const time = performance.now();
          const transaction = await pool.connect(trader).swap(token0, 1_000_000, 0, PIPS, FAR, { nonce: base + i, gasLimit: 200_000 });
          return { time, hash: transaction.hash };
        }));
        await ethers.provider.send("evm_mine", []);
        const times = await Promise.all(sent.map(async ({ time, hash }) => {
          const receipt = await ethers.provider.getTransactionReceipt(hash);
          if (receipt?.status !== 1) throw new Error("Обмін не виконано");
          return performance.now() - time;
        }));
        times.sort((x, y) => x - y);
        rows.push({ users, repeat, perSecond: (users / ((performance.now() - started) / 1000)).toFixed(1), median: times[users >> 1].toFixed(1), p95: times[Math.ceil(users * 0.95) - 1].toFixed(1) });
      }
    }
  } finally {
    await ethers.provider.send("evm_setAutomine", [true]);
  }
  await save("throughput", rows);
}

await { growth, latency, throughput }[experiment]();
process.exit();
