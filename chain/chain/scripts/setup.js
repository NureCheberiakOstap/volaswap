// Спільне розгортання для скриптів і тестів. Повертає контракти, під'єднані до розгортача.
export const PIPS = 1_000_000; // 100 %
export const CONFIG = {
  minFee: Number(process.env.MIN_FEE ?? 1000), // 0,10 %
  baseFee: Number(process.env.BASE_FEE ?? 3000), // 0,30 %
  maxFee: Number(process.env.MAX_FEE ?? 10_000), // 1,00 %
  maxStep: Number(process.env.MAX_STEP ?? 1000), // 0,10 % за годину
  sensitivity: Number(process.env.SENSITIVITY ?? 400_000), // +0,40 % на 1 % волатильності
};
export const FAR = 2n ** 48n; // дедлайн для локальних скриптів

export async function deployAll(ethers, { admin, oracle, guardian }, { log = () => {}, names = {} } = {}) {
  const deploy = async (name, ...args) => {
    const contract = await ethers.deployContract(names[name] ?? name, args);
    await contract.waitForDeployment();
    log(name, await contract.getAddress());
    return { contract, args, name };
  };
  const token0 = await deploy("MarketToken", "Test Ether", "tETH", admin);
  const token1 = await deploy("MarketToken", "Test Dollar", "tUSD", admin);
  const controller = await deploy("FeeController", admin, oracle, guardian, Object.values(CONFIG));
  const pool = await deploy(
    "LiquidityPool",
    await token0.contract.getAddress(),
    await token1.contract.getAddress(),
    await controller.contract.getAddress(),
    admin,
    guardian,
  );
  return { token0, token1, controller, pool };
}
