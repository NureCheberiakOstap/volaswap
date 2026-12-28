// Підключення скриптів до вже розгорнутих контрактів.
import { readFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import { network } from "hardhat";

export const HOUR = 3600;
export const deploymentFile = (name) => `deployments/${name}.json`;

export function readArgs(options = {}) {
  return parseArgs({ options: { network: { type: "string", default: "localhost" }, ...options } }).values;
}

export async function connect(name) {
  const connection = await network.create(name);
  const { ethers } = connection;
  const deployment = JSON.parse(await readFile(deploymentFile(name), "utf8"));
  const signers = await ethers.getSigners();
  // У Sepolia доступні два акаунти: розгортач і оракул. Розгортач виконує решту ролей.
  const [admin, oracle, guardian = admin, provider = admin, trader = admin] = signers;
  const contracts = Object.fromEntries(
    Object.entries(deployment.contracts).map(([key, { address, abi }]) => [key, new ethers.Contract(address, abi, admin)]),
  );
  return { ...contracts, admin, oracle, guardian, provider, trader, ethers, clock: clock(ethers, name), deployment };
}

function clock(ethers, name) {
  const local = name === "localhost" || name === "default";
  const now = async () => (await ethers.provider.getBlock("latest")).timestamp;
  return {
    local,
    now,
    hour: async () => Math.floor((await now()) / HOUR) * HOUR,
    /** Локально час перемотується, у справжній мережі скрипт чекає. */
    async waitUntil(timestamp) {
      if (local) {
        if ((await now()) >= timestamp) return;
        await ethers.provider.send("evm_setNextBlockTimestamp", [timestamp]);
        await ethers.provider.send("evm_mine", []);
        return;
      }
      while ((await now()) < timestamp) await new Promise((resolve) => setTimeout(resolve, 5000));
    },
  };
}
