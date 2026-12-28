// Дрібні помічники: елементи сторінки, формати чисел, пояснення помилок і подій.
import { formatEther } from "./vendor/ethers.min.js";

export const STATUSES = ["None", "Pending", "Applied", "Rejected", "Expired"];
export const STATUS_NAMES = { None: "немає", Pending: "очікує", Applied: "застосовано", Rejected: "відхилено", Expired: "прострочено" };

export const $ = (selector) => document.querySelector(selector);
export const short = (text) => `${text.slice(0, 8)}…${text.slice(-6)}`;
export const percent = (pips) => `${(Number(pips) / 10_000).toLocaleString("uk", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} %`;
export const units = (wei, digits = 4) => Number(formatEther(wei)).toLocaleString("uk", { maximumFractionDigits: digits });
export const time = (seconds) => new Date(Number(seconds) * 1000).toLocaleString("uk", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** Створює елемент. Текст завжди додається як текст, а не як HTML. */
export function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}
export const button = (text, action, className = "") => element("button", { type: "button", textContent: text, onclick: action, className });
export const cell = (content, tag = "td") => element(tag, {}, content instanceof Node ? content : String(content));
export const rows = (pairs, wrap = (pair) => pair) => pairs.flatMap(([name, value]) => wrap([element("dt", { textContent: name }), element("dd", { textContent: value })]));

const ERRORS = {
  FeeTooHigh: (fee) => `Комісія щойно зросла до ${percent(fee)}. Перевірте нові умови та спробуйте ще раз.`,
  SlippageExceeded: () => "Ціна змінилася більше, ніж дозволяє допуск. Оновіть суму або збільште допуск.",
  DeadlinePassed: () => "Транзакція чекала надто довго. Спробуйте ще раз.",
  InsufficientLiquidity: () => "Сума замала або в пулі бракує ліквідності.",
  ZeroAmount: () => "Введіть суму, більшу за нуль.",
  ERC20InsufficientBalance: () => "На рахунку недостатньо токенів.",
  ERC20InsufficientAllowance: () => "Пул не має дозволу на ці токени.",
  AccessControlUnauthorizedAccount: () => "Ваш акаунт не має потрібної ролі.",
  EnforcedPause: () => "Роботу контракту тимчасово зупинено.",
  WrongStatus: (_, status) => `Дія недоступна: прогноз ${STATUS_NAMES[STATUSES[Number(status)]]}.`,
  InvalidConfig: () => "Межі мають зростати, найбільша комісія – до 2 %, крок – більший за нуль.",
  NotOracle: () => "Ця адреса не є оракулом.",
  ZeroAddress: () => "Потрібна справжня адреса.",
};

export function explain(error, contracts) {
  if (error.code === "ACTION_REJECTED") return "Ви відхилили транзакцію в гаманці.";
  if (error.code === "INSUFFICIENT_FUNDS") return "На рахунку недостатньо ефіру для газу.";
  const data = error.data ?? error.info?.error?.data?.data ?? error.info?.error?.data;
  if (typeof data === "string") {
    for (const contract of Object.values(contracts ?? {})) {
      const parsed = contract.interface.parseError(data);
      if (parsed) return ERRORS[parsed.name]?.(...parsed.args) ?? `Контракт відхилив дію: ${parsed.name}.`;
    }
  }
  if (error.code === "INVALID_ARGUMENT") return "Перевірте введені значення.";
  return error.shortMessage ?? error.message;
}

const EVENTS = {
  Swapped: (a) => `Обмін ${units(a.amountIn)} → ${units(a.amountOut)}, комісія ${percent(a.fee)}`,
  LiquidityAdded: (a) => `Додано ${units(a.amount0)} tETH і ${units(a.amount1, 2)} tUSD`,
  LiquidityRemoved: (a) => `Виведено ${units(a.amount0)} tETH і ${units(a.amount1, 2)} tUSD`,
  ForecastSubmitted: (a) => `Прогноз №${a.id}: волатильність ${percent(a.volatility)}`,
  ForecastApplied: (a) => `Прогноз №${a.id} застосовано: ${percent(a.previousFee)} → ${percent(a.newFee)}`,
  ForecastRejected: (a) => `Прогноз №${a.id} відхилено: ${a.reason}`,
  ModelRegistered: (a) => `Зареєстровано модель ${a.version}`,
  ModelActivated: (a) => `Увімкнено модель №${a.modelId}`,
  OracleReplaced: (a) => `Оракула замінено на ${short(a.current)}`,
  ConfigChanged: () => "Змінено параметри комісії",
  Paused: (_, contract) => `Зупинено: ${contract === "pool" ? "обміни" : "прогнози"}`,
  Unpaused: (_, contract) => `Відновлено: ${contract === "pool" ? "обміни" : "прогнози"}`,
};
/** Опис події або порожній рядок для службових подій токенів. */
export const eventText = ({ name, args, contract }) => EVENTS[name]?.(args, contract) ?? "";
