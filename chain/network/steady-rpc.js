// Плагін Hardhat для публічних вузлів. За однією адресою там стоїть кілька серверів, і деякі
// відстають на блок-два: віддають старий nonce або ще не бачать щойно розгорнутого контракту.
// Плагін пам'ятає найновіший побачений блок і просить стан саме на ньому, а nonce рахує сам.
const ATTEMPTS = 15;
const PAUSE = 2000; // мс, разом до пів хвилини – більше за два блоки Ethereum
const FRESH = 120_000; // мс, після цього відсталі сервери вже наздогнали мережу
// У цих методів номер блоку – другий параметр.
const STATE_METHODS = ["eth_call", "eth_estimateGas", "eth_getCode", "eth_getBalance"];

const sleep = () => new Promise((resolve) => setTimeout(resolve, PAUSE));
const hex = (number) => `0x${number.toString(16)}`;
const isRevert = (error) => error.code === 3 || /revert|insufficient funds/i.test(error.message);

/** Обгортає функцію send, яка надсилає вузлу один запит. */
export function steady(send) {
  let head = 0, seenAt = 0;
  const nonces = new Map();
  const see = (block) => {
    if (Number(block) > head) [head, seenAt] = [Number(block), Date.now()];
  };

  /** Читає стан на найновішому відомому блоці. Відсталий сервер його не знає, тоді запит повторюється. */
  async function readState(method, params) {
    if (Date.now() - seenAt > FRESH || !["latest", "pending", undefined].includes(params[1])) return send(method, params);
    const pinned = [params[0], hex(head), ...params.slice(2)];
    for (let attempt = 1; ; attempt++) {
      try {
        return await send(method, pinned);
      } catch (error) {
        if (isRevert(error) || attempt === ATTEMPTS) throw error;
      }
      await sleep();
    }
  }

  async function readLatestBlock(params) {
    for (let attempt = 1; ; attempt++) {
      const block = await send("eth_getBlockByNumber", params);
      if (block) see(block.number);
      if (Number(block?.number ?? 0) >= head || attempt === ATTEMPTS) return block;
      await sleep();
    }
  }

  async function sendTransaction([transaction]) {
    if (transaction.nonce !== undefined) return send("eth_sendTransaction", [transaction]);
    const from = transaction.from.toLowerCase();
    const count = Number(await send("eth_getTransactionCount", [from, "pending"]));
    let nonce = Math.max(count, nonces.get(from) ?? 0);
    for (let attempt = 1; ; attempt++, nonce++) {
      try {
        const hash = await send("eth_sendTransaction", [{ ...transaction, nonce: hex(nonce) }]);
        nonces.set(from, nonce + 1);
        return hash;
      } catch (error) {
        // Такий nonce уже використано, тобто транзакцію відхилено і можна пробувати наступний.
        if (!/nonce too low/i.test(error.message) || attempt === ATTEMPTS) throw error;
      }
    }
  }

  return async (method, params = []) => {
    if (method === "eth_sendTransaction") return sendTransaction(params);
    if (STATE_METHODS.includes(method)) return readState(method, params);
    if (method === "eth_getBlockByNumber" && params[0] === "latest") return readLatestBlock(params);
    const result = await send(method, params);
    if (method === "eth_blockNumber") {
      see(result);
      return hex(head);
    }
    if (method === "eth_getTransactionReceipt" && result) see(result.blockNumber);
    return result;
  };
}

export default {
  id: "steady-rpc",
  hookHandlers: {
    network: async () => ({
      default: async () => ({
        async newConnection(context, next) {
          const connection = await next(context);
          const { networkName, networkConfig, provider } = connection;
          if (networkConfig.type === "http" && networkName !== "localhost") {
            const request = provider.request.bind(provider);
            const send = steady((method, params) => request({ method, params }));
            provider.request = ({ method, params }) => send(method, params);
          }
          return connection;
        },
      }),
    }),
  },
};
