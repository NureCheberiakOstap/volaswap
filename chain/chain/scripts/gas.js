// Газ розгортання й функцій до і після оптимізації: npx hardhat run scripts/gas.js
import { mkdir, writeFile } from "node:fs/promises";
import { network } from "hardhat";
import { deployAll, FAR, PIPS } from "./setup.js";

const HASH = "0x" + "ab".repeat(32);

async function measure(names) {
  const { ethers } = await network.create();
  const [admin, oracle, guardian, provider, trader, spare] = await ethers.getSigners();
  const gas = {};
  const run = async (name, transaction) => {
    const { gasUsed } = await (await transaction).wait();
    if (name) gas[name] = Number(gasUsed);
  };
  const parts = await deployAll(ethers, { admin: admin.address, oracle: oracle.address, guardian: guardian.address }, { names });
  for (const [key, { contract, name }] of Object.entries(parts)) {
    if (key !== "token1") gas[`розгортання ${name}`] = Number((await contract.deploymentTransaction().wait()).gasUsed);
  }
  const { token0, token1, controller, pool } = Object.fromEntries(Object.entries(parts).map(([k, v]) => [k, v.contract]));
  const eth = ethers.parseEther;
  for (const user of [provider, trader]) {
    await run("mint", token0.mint(user, eth("1000")));
    await run(null, token1.mint(user, eth("3000000")));
    for (const token of [token0, token1]) await run("approve", token.connect(user).approve(pool, ethers.MaxUint256));
  }
  const lp = pool.connect(provider), buyer = pool.connect(trader), feed = controller.connect(oracle);
  await run("addLiquidity (перше)", lp.addLiquidity(eth("100"), eth("300000"), 0, FAR));
  await run("addLiquidity", lp.addLiquidity(eth("10"), eth("30000"), 0, FAR));
  await run(null, buyer.swap(token0, eth("1"), 0, PIPS, FAR));
  await run("swap", buyer.swap(token0, eth("1"), 0, PIPS, FAR));
  await run("registerModel", controller.registerModel("lightgbm-1.0.0", HASH, HASH));
  await run("activateModel", controller.activateModel(1));

  const hour = async () => Math.floor((await ethers.provider.getBlock("latest")).timestamp / 3600) * 3600;
  const nextHour = async () => {
    await ethers.provider.send("evm_setNextBlockTimestamp", [(await hour()) + 3600]);
    await ethers.provider.send("evm_mine", []);
  };
  const wait = async (seconds) => {
    await ethers.provider.send("evm_increaseTime", [seconds]);
    await ethers.provider.send("evm_mine", []);
  };
  await nextHour();
  for (let id = 0; id < 3; id++) {
    await run("submitForecast", feed.submitForecast(await hour(), 9000 + id, 1, HASH));
    await wait(121);
    if (id < 2) await run("applyForecast", controller.connect(trader).applyForecast(id));
    else await run("rejectForecast", controller.connect(guardian).rejectForecast(id, "сумнівні дані"));
    await nextHour();
  }
  await run("setConfig", controller.setConfig([1000, 3000, 9000, 1000, 400000]));
  await run("grantRole", controller.grantRole(await controller.GUARDIAN_ROLE(), spare));
  await run("replaceOracle", controller.replaceOracle(oracle, spare));
  await run("setFeeController", pool.setFeeController(controller));
  await run("pause", pool.connect(guardian).pause());
  await run("unpause", pool.connect(guardian).unpause());
  await run("removeLiquidity", lp.removeLiquidity(await pool.balanceOf(provider), 0, 0, FAR));
  return gas;
}

const after = await measure({});
const before = await measure({ FeeController: "FeeControllerBaseline", LiquidityPool: "LiquidityPoolBaseline" });
// Внесок кожної групи змін у вартість обміну.
const stateOnly = await measure({ LiquidityPool: "LiquidityPoolBaseline" });
const rows = Object.entries(after)
  .sort((a, b) => b[1] - a[1])
  .map(([name, value]) => ({
    name,
    before: before[name],
    after: value,
    saved: `${(((before[name] - value) / before[name]) * 100).toFixed(1)} %`,
  }));
console.table(rows);
console.log(`swap: ${before.swap} -> ${stateOnly.swap} (слот комісії) -> ${after.swap} (слот запасів, тимчасовий замок)`);
await mkdir("results", { recursive: true });
await writeFile("results/gas.json", JSON.stringify({ before, stateOnly, after }, null, 2));
