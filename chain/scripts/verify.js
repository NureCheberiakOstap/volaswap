// Верифікація в Etherscan: npx hardhat run scripts/verify.js --network sepolia
import { readFile } from "node:fs/promises";
import hre from "hardhat";
import { verifyContract } from "@nomicfoundation/hardhat-verify/verify";
import { deploymentFile } from "./context.js";

const LIMIT = 3 * 60_000; // Hardhat сам чекає на чергу Etherscan без обмеження часу
const timeout = () => new Promise((_, reject) => setTimeout(() => reject(new Error(
  "Etherscan не відповів за 3 хвилини. Перевірте сторінку контракту або запустіть команду пізніше")), LIMIT));

const { networkName } = await hre.network.create();
const { contracts } = JSON.parse(await readFile(deploymentFile(networkName), "utf8"));
for (const { name, address, constructorArgs } of Object.values(contracts)) {
  console.log(`${name} ${address}`);
  try {
    await Promise.race([verifyContract({ address, constructorArgs, provider: "etherscan" }, hre), timeout()]);
  } catch (error) { // наприклад, код уже верифіковано або Etherscan ще не бачить контракту
    console.log(`  не вийшло: ${error.message}`);
    process.exitCode = 1;
  }
}
process.exit(); // не чекає на запити, які не вклалися в обмеження
