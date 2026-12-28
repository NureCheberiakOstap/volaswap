import { configVariable, defineConfig } from "hardhat/config";
import hardhatEthers from "@nomicfoundation/hardhat-ethers";
import hardhatKeystore from "@nomicfoundation/hardhat-keystore";
import hardhatVerify from "@nomicfoundation/hardhat-verify";
import dotenv from "dotenv";
import steadyRpc from "./network/steady-rpc.js";

dotenv.config({ path: "../.env", quiet: true });

// SOLC_PATH потрібен лише там, де завантаження компілятора заборонено.
const local = process.env.SOLC_PATH ? { path: process.env.SOLC_PATH } : {};

export default defineConfig({
  plugins: [hardhatEthers, hardhatKeystore, hardhatVerify, steadyRpc],
  solidity: {
    version: "0.8.28",
    ...local,
    settings: { evmVersion: "cancun", optimizer: { enabled: true, runs: 200 } },
  },
  networks: {
    localhost: { type: "http", chainType: "l1", url: process.env.LOCALHOST_RPC_URL ?? "http://127.0.0.1:8545" },
    sepolia: {
      type: "http",
      chainType: "l1",
      url: configVariable("SEPOLIA_RPC_URL"),
      accounts: [configVariable("SEPOLIA_PRIVATE_KEY"), configVariable("ORACLE_PRIVATE_KEY")],
    },
  },
  verify: { etherscan: { apiKey: configVariable("ETHERSCAN_API_KEY") } },
  test: { solidity: { fuzz: { runs: 256 }, invariant: { runs: 64, depth: 64 } } },
});
