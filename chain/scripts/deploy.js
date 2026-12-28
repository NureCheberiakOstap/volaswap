// Розгортання: npx hardhat run scripts/deploy.js --network localhost|sepolia
import { mkdir, writeFile } from "node:fs/promises";
import { artifacts, network } from "hardhat";
import { deploymentFile } from "./context.js";
import { deployAll } from "./setup.js";

const { ethers, networkName } = await network.create();
const [admin, oracle, guardian = admin] = await ethers.getSigners();
if (!oracle) throw new Error("Потрібен окремий ключ оракула ORACLE_PRIVATE_KEY");
const roles = {
  admin: process.env.ADMIN || admin.address,
  oracle: oracle.address,
  guardian: process.env.GUARDIAN || guardian.address,
};

console.log(`Мережа ${networkName}, розгортає ${admin.address}`);
const parts = await deployAll(ethers, roles, { log: (name, address) => console.log(`${name}: ${address}`) });

const contracts = {};
for (const [key, { contract, name, args }] of Object.entries(parts)) {
  const { abi } = await artifacts.readArtifact(name);
  contracts[key] = { name, address: await contract.getAddress(), constructorArgs: args, abi };
}
const { chainId } = await ethers.provider.getNetwork();
const { blockNumber } = await parts.token0.contract.deploymentTransaction().wait();
await mkdir("deployments", { recursive: true });
await writeFile(
  deploymentFile(networkName),
  JSON.stringify({ network: networkName, chainId: Number(chainId), block: blockNumber, roles, contracts }, null, 2),
);
console.log(`Адреси збережено в ${deploymentFile(networkName)}`);
