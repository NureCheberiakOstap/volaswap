import { BrowserProvider, Contract, JsonRpcProvider, MaxUint256, formatEther, id as hashText, parseEther } from "./vendor/ethers.min.js";
import { stepChart } from "./chart.js";
import { button, cell, element, eventText, explain, percent, rows, short, STATUS_NAMES, STATUSES, time, units, $ } from "./ui.js";

const PAGE = 10;
const HOUR = 3600;
const NETWORKS = { 31337: "локальна мережа", 11155111: "Sepolia" };

let config, contracts, signer, account, roles = {};
let selected = null, auditPage = 0, forecastTotal = 0;
const models = new Map();

const api = async (path) => {
  const response = await fetch(`/api/${path}`);
  if (!response.ok) throw new Error(`Сервер відповів ${response.status}`);
  return response.json();
};
const amountOf = (input) => parseEther(input.value.trim().replace(/\s/g, "").replace(",", ".") || "0");
const deadline = async () => (await contracts.pool.runner.provider.getBlock("latest")).timestamp + 1200;
const link = (hash) => config.explorer
  ? element("a", { href: `${config.explorer}/tx/${hash}`, target: "_blank", rel: "noopener", textContent: short(hash) })
  : element("code", { title: hash, textContent: short(hash) });

function notice(text) {
  $("#notice").textContent = text;
  $("#notice").hidden = !text;
}

/** Надсилає транзакцію та показує її шлях: підпис, підтвердження, результат. */
async function send(title, start) {
  const item = element("li", { className: "wait", textContent: `${title}: підтвердьте в гаманці` });
  $("#transactions").prepend(item);
  while ($("#transactions").children.length > 4) $("#transactions").lastChild.remove();
  try {
    const transaction = await start();
    item.textContent = `${title}: очікує підтвердження мережі, ${transaction.hash}`;
    const receipt = await transaction.wait();
    item.className = "ok";
    item.replaceChildren(`${title}: виконано в блоці ${receipt.blockNumber}, транзакція `, config.explorer ? link(receipt.hash) : element("code", { textContent: receipt.hash }));
    await refresh();
    return true;
  } catch (error) {
    item.className = "fail";
    item.textContent = `${title}: не виконано. ${explain(error, contracts)}`;
    return false;
  }
}

async function ensureAllowance(token, name, amount) {
  if ((await token.allowance(account, contracts.pool)) >= amount) return true;
  return send(`Дозвіл на ${name}`, () => token.approve(contracts.pool, MaxUint256));
}

// --- Верхній рядок ---

async function renderFacts() {
  const [fee, validUntil, reserves, block, status] = await Promise.all([
    contracts.controller.currentFee(), contracts.controller.feeValidUntil(), contracts.pool.getReserves(),
    contracts.pool.runner.provider.getBlock("latest"), api("status"),
  ]);
  const price = reserves[0] ? Number(reserves[1]) / Number(reserves[0]) : 0;
  const fresh = Number(validUntil) > block.timestamp;
  const oracle = status.oracleSeconds === null ? "не запущено" : status.oracleSeconds < 60 ? "працює" : `мовчить ${Math.round(status.oracleSeconds / 60)} хв`;
  $("#facts").replaceChildren(...rows([
    ["Комісія", percent(fee)], ["Джерело комісії", fresh ? "прогноз моделі" : "базова"],
    ["Ціна tETH", `${price.toLocaleString("uk", { maximumFractionDigits: 2 })} tUSD`],
    ["У пулі", `${units(reserves[0], 2)} tETH · ${units(reserves[1], 0)} tUSD`], ["Оракул", oracle],
  ], (pair) => element("div", {}, ...pair)));
}

async function renderCharts() {
  const [applied, submitted] = await Promise.all([api("events?name=ForecastApplied&limit=48"), api("events?name=ForecastSubmitted&limit=48")]);
  stepChart($("#fee-chart"), applied.reverse().map((e) => ({ x: e.time, y: e.args.newFee / 10_000 })), "%", "Комісія");
  stepChart($("#volatility-chart"), submitted.reverse().map((e) => ({ x: Number(e.args.periodStart), y: e.args.volatility / 10_000 })), "%", "Прогноз");
}

// --- Обмін ---

const swapForm = $("#swap-form");
let quoted = null;

async function renderQuote() {
  const { amount, token, slippage } = swapForm.elements;
  const [name, other] = token.value === "token0" ? ["tETH", "tUSD"] : ["tUSD", "tETH"];
  quoted = null;
  if (account) $("#swap-balance").textContent = `Доступно ${units(await contracts[token.value].balanceOf(account))} ${name}`;
  let input;
  try { input = amountOf(amount); } catch { $("#quote").replaceChildren("Введіть число"); return; }
  $("#swap-button").disabled = !account || input === 0n;
  if (input === 0n) return $("#quote").replaceChildren();
  const [output, fee] = await contracts.pool.quote(contracts[token.value], input);
  const reserves = await contracts.pool.getReserves();
  const [from, to] = token.value === "token0" ? reserves : [reserves[1], reserves[0]];
  const impact = 100 * (1 - (Number(output) / Number(input)) / (Number(to) / Number(from))) - Number(fee) / 10_000;
  const tolerance = Math.min(Math.max(Number(slippage.value.replace(",", ".")) || 0, 0), 50);
  const minimum = (output * BigInt(Math.round((100 - tolerance) * 1000))) / 100_000n;
  quoted = { token: token.value, name, input, minimum, maxFee: fee };
  $("#quote").replaceChildren(...rows([
    ["Отримаю", `${units(output, 6)} ${other}`], ["Не менше ніж", `${units(minimum, 6)} ${other}`],
    ["Комісія", `${percent(fee)} = ${units((input * fee) / 1_000_000n, 6)} ${name}`], ["Вплив на ціну", `${Math.max(impact, 0).toFixed(2)} %`],
  ]));
}
swapForm.oninput = () => renderQuote().catch((error) => $("#quote").replaceChildren(explain(error, contracts)));
swapForm.onsubmit = async (event) => {
  event.preventDefault();
  if (!quoted) return;
  const { token, name, input, minimum, maxFee } = quoted;
  if (!(await ensureAllowance(contracts[token], name, input))) return;
  // maxFee – та комісія, яку щойно показано: якщо вона зросте до обміну, контракт його відхилить.
  await send("Обмін", async () => contracts.pool.swap(contracts[token], input, minimum, maxFee, await deadline()));
  await renderQuote();
};

// --- Ліквідність ---

async function renderPosition() {
  if (!account) return;
  const [shares, supply, reserves] = await Promise.all([contracts.pool.balanceOf(account), contracts.pool.totalSupply(), contracts.pool.getReserves()]);
  const part = (reserve) => (supply ? (reserve * shares) / supply : 0n);
  $("#position").replaceChildren(...rows([
    ["Частка пулу", `${supply ? (Number((shares * 1_000_000n) / supply) / 10_000).toFixed(2) : 0} %`],
    ["Можна вивести", `${units(part(reserves[0]))} tETH`], ["", `${units(part(reserves[1]), 2)} tUSD`],
  ]));
  $("#remove-form button").disabled = shares === 0n;
}
const addForm = $("#add-form");
async function pairedAmount() {
  const [reserve0, reserve1] = await contracts.pool.getReserves();
  const amount0 = amountOf(addForm.elements.amount0);
  return [amount0, reserve0 ? (amount0 * reserve1) / reserve0 + 1n : 0n];
}
addForm.oninput = async () => {
  try { addForm.elements.amount1.value = units((await pairedAmount())[1], 2); } catch { addForm.elements.amount1.value = ""; }
};
addForm.onsubmit = async (event) => {
  event.preventDefault();
  const [amount0, amount1] = await pairedAmount();
  const most1 = (amount1 * 1005n) / 1000n; // запас на зміну ціни, зайве контракт не списує
  if (!(await ensureAllowance(contracts.token0, "tETH", amount0)) || !(await ensureAllowance(contracts.token1, "tUSD", most1))) return;
  const [supply, [reserve0]] = await Promise.all([contracts.pool.totalSupply(), contracts.pool.getReserves()]);
  const minimum = (((amount0 * supply) / reserve0) * 995n) / 1000n;
  await send("Додавання ліквідності", async () => contracts.pool.addLiquidity(amount0, most1, minimum, await deadline()));
};
$("#remove-form").onsubmit = async (event) => {
  event.preventDefault();
  const part = BigInt(event.target.elements.part.value);
  const [shares, supply, reserves] = await Promise.all([contracts.pool.balanceOf(account), contracts.pool.totalSupply(), contracts.pool.getReserves()]);
  const burned = (shares * part) / 100n;
  const least = (reserve) => (((reserve * burned) / supply) * 995n) / 1000n;
  await send("Виведення ліквідності", async () => contracts.pool.removeLiquidity(burned, least(reserves[0]), least(reserves[1]), await deadline()));
};

// --- Прогнози: читання з контракту та звірка звіту ---

async function readForecasts(page, size = PAGE) {
  forecastTotal = Number(await contracts.controller.forecastCount());
  const end = forecastTotal - page * size;
  if (end <= 0) return [];
  const offset = Math.max(0, end - size);
  const list = await contracts.controller.getForecasts(offset, end - offset);
  return list.map((item, i) => ({ id: offset + i, ...item.toObject(), status: STATUSES[Number(item.status)] })).reverse();
}
async function modelOf(modelId) {
  const key = Number(modelId);
  if (!models.has(key)) models.set(key, (await contracts.controller.getModel(key)).toObject());
  return models.get(key);
}
/** Хеш рахується в браузері, тому довіряти серверу не потрібно. */
async function loadReport(hash) {
  const response = await fetch(`/api/reports/${hash}`);
  if (response.status === 404) return { state: "missing" };
  const text = await response.text();
  const actual = hashText(text);
  return { state: actual === hash ? "ok" : "tampered", actual, text };
}
const REPORT_STATES = {
  ok: ["ok", "Звіт справжній"], tampered: ["bad", "Звіт підмінено"], missing: ["bad", "Звіт відсутній"],
};
const badge = (state) => element("span", { className: `state ${REPORT_STATES[state][0]}`, textContent: REPORT_STATES[state][1] });

async function renderDecisions() {
  const list = await readForecasts(0, 12);
  if (selected === null && list.length) selected = list[0].id;
  $("#decision-list").replaceChildren(...(list.length ? list.map((item) => {
    const node = button("", () => { selected = item.id; renderDecisions(); });
    node.setAttribute("aria-current", item.id === selected);
    node.append(element("span", { textContent: `№${item.id} · ${time(item.periodStart)}` }), element("span", { className: `state ${item.status}`, textContent: STATUS_NAMES[item.status] }));
    return node;
  }) : ["Прогнозів ще немає."]));
  if (selected !== null && list.length) await renderDecision(selected);
}

function factorRows(factors) {
  const widest = Math.max(...factors.map((f) => Math.abs(f.effect)), 0.01);
  return element("div", { className: "factors" }, ...factors.flatMap(({ label, effect }) => {
    const bar = element("i");
    const width = (Math.abs(effect) / widest) * 100;
    Object.assign(bar.style, { width: `${width}%`, left: effect < 0 ? `-${width}%` : "0", background: effect < 0 ? "var(--blue)" : "var(--orange)" });
    return [element("span", { textContent: label }), element("div", { className: "track" }, bar),
      element("span", { textContent: `${effect > 0 ? "+" : "−"}${Math.abs(effect * 100).toFixed(0)} %` })];
  }));
}

async function renderDecision(id) {
  const [row] = await contracts.controller.getForecasts(id, 1);
  const item = { ...row.toObject(), status: STATUSES[Number(row.status)] };
  const [model, report, submitted, applied, rejected] = await Promise.all([
    modelOf(item.modelId), loadReport(item.inputHash), api("events?name=ForecastSubmitted&limit=500"),
    api("events?name=ForecastApplied&limit=500"), api("events?name=ForecastRejected&limit=500")]);
  const find = (events) => events.find((e) => Number(e.args.id) === id);
  const [submission, application, rejection] = [submitted, applied, rejected].map(find);
  const target = await contracts.controller.targetFee(item.volatility);
  const parts = [
    element("div", { className: "bar" }, element("h2", { textContent: `Прогноз №${id} на ${time(item.periodStart)}` }), element("span", { className: `state ${item.status}`, textContent: STATUS_NAMES[item.status] })),
    element("p", { className: "result", textContent: percent(item.volatility) }),
    element("p", { className: "muted", textContent: "очікуване стандартне відхилення ціни ETH за годину" }),
  ];
  let details = null;
  if (report.state === "ok") {
    try { details = JSON.parse(report.text); } catch { /* звіт без пояснення показуємо як є */ }
  }
  const forecast = details?.forecast;
  const facts = [["Цільова комісія", percent(target)]];
  if (application) facts.push(["Комісія", `${percent(application.args.previousFee)} → ${percent(application.args.newFee)}`]);
  if (forecast) facts.unshift(["Упевненість: 80 % випадків", `${percent(forecast.low * 1e6).slice(0, -2)}–${percent(forecast.high * 1e6)}`]);
  facts.push(["Модель", model.version]);
  const list = element("dl", { className: "rows" }, ...rows(facts));
  const add = (name, value) => list.append(element("dt", { textContent: name }), element("dd", {}, value));
  if (submission) add("Подано", link(submission.tx));
  if (application) add("Застосовано", link(application.tx));
  if (rejection) { add("Відхилено", link(rejection.tx)); add("Причина", rejection.args.reason); }
  parts.push(list);
  if (forecast) parts.push(element("h2", { textContent: "Що вплинуло найбільше" }), factorRows(forecast.factors),
    element("p", { className: "muted", textContent: "Відсоток показує, на скільки ознака змінила прогноз порівняно із середнім." }));
  if (details?.unusual?.length) parts.push(element("p", { className: "notice", textContent: `Незвичні для моделі значення: ${details.unusual.join(", ").toLowerCase()}. Прогноз менш надійний.` }));
  parts.push(element("h2", { textContent: "Цілісність вхідних даних" }), element("p", {}, badge(report.state)),
    element("p", {}, "У контракті ", element("code", { textContent: item.inputHash })));
  if (report.actual) parts.push(element("p", {}, "У сховищі ", element("code", { textContent: report.actual })));
  if (report.text) parts.push(element("details", {}, element("summary", { textContent: "Повний звіт" }), element("pre", { textContent: report.text })));
  $("#decision").replaceChildren(...parts);
}

async function renderAudit() {
  const list = await readForecasts(auditPage);
  const versions = await Promise.all(list.map((item) => modelOf(item.modelId)));
  $("#audit").replaceChildren(
    element("tr", {}, ...["№", "Година", "Волатильність", "Комісія", "Стан", "Модель", "Хеш вхідних даних", "Звіт"].map((text) => cell(text, "th"))),
    ...list.map((item, i) => element("tr", {}, cell(item.id), cell(time(item.periodStart)), cell(percent(item.volatility)),
      cell(item.fee ? percent(item.fee) : "–"), cell(element("span", { className: `state ${item.status}`, textContent: STATUS_NAMES[item.status] })),
      cell(versions[i].version), cell(element("code", { title: item.inputHash, textContent: short(item.inputHash) })),
      Object.assign(cell("–"), { id: `check-${item.id}` }))));
  $("#audit").dataset.items = JSON.stringify(list.map(({ id, inputHash }) => ({ id, inputHash })));
  const pages = Math.max(1, Math.ceil(forecastTotal / PAGE));
  $("#page").textContent = `Сторінка ${auditPage + 1} з ${pages}, усього прогнозів: ${forecastTotal}`;
  $("#newer").disabled = auditPage === 0;
  $("#older").disabled = auditPage >= pages - 1;
  const active = Number(await contracts.controller.activeModel());
  const known = [];
  for (let id = 1; ; id++) {
    try { known.push(await modelOf(id)); } catch { break; }
  }
  $("#models").replaceChildren(
    element("tr", {}, ...["№", "Версія", "SHA-256 файлу моделі", "SHA-256 картки", ""].map((text) => cell(text, "th"))),
    ...known.map((model, i) => element("tr", {}, cell(i + 1), cell(model.version), cell(element("code", { title: model.artifactHash, textContent: short(model.artifactHash) })),
      cell(element("code", { title: model.cardHash, textContent: short(model.cardHash) })),
      cell(element("span", {}, i + 1 === active ? "чинна " : "", button("Картка", () => showCard(model)))))));
}
async function showCard(model) {
  const response = await fetch(`/api/models/${encodeURIComponent(model.version)}/card`);
  $("#card").hidden = false;
  if (!response.ok) return ($("#card").textContent = "Картки цієї версії на сервері немає.");
  const bytes = await response.arrayBuffer();
  const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const verdict = `0x${digest}` === model.cardHash ? "Хеш картки збігається з контрактом." : "УВАГА: хеш картки не збігається з контрактом.";
  $("#card").textContent = `${verdict}\n\n${new TextDecoder().decode(bytes)}`;
}
$("#verify-all").onclick = async () => {
  for (const { id, inputHash } of JSON.parse($("#audit").dataset.items ?? "[]")) {
    $(`#check-${id}`).replaceChildren(badge((await loadReport(inputHash)).state));
  }
};
$("#newer").onclick = () => { auditPage -= 1; renderAudit(); };
$("#older").onclick = () => { auditPage += 1; renderAudit(); };

// --- Монітор ---

async function renderMonitor() {
  const [events, journal] = await Promise.all([api("events?limit=25"), api("journal?limit=30")]);
  $("#events").replaceChildren(
    element("tr", {}, ...["Час", "Подія", "Транзакція"].map((text) => cell(text, "th"))),
    ...events.filter((e) => eventText(e)).map((e) => element("tr", {}, cell(time(e.time)), cell(eventText(e)), cell(link(e.tx)))));
  $("#journal").replaceChildren(...(journal.length ? journal.map((r) => element("div", { className: r.level, textContent: `${new Date(r.time * 1000).toLocaleTimeString("uk")}  ${r.message}` })) : ["Записів ще немає."]));
}

// --- Керування ---

async function loadRoles() {
  const { controller, pool } = contracts;
  const [guardian, admin] = await Promise.all([controller.GUARDIAN_ROLE(), controller.DEFAULT_ADMIN_ROLE()]);
  const [isGuardian, isAdmin] = await Promise.all([controller.hasRole(guardian, account), controller.hasRole(admin, account)]);
  roles = { guardian: isGuardian && (await pool.hasRole(guardian, account)), admin: isAdmin };
  $("[data-tab=manage]").hidden = !(roles.guardian || roles.admin);
  $("#guardian").hidden = !roles.guardian;
  $("#admin").hidden = !roles.admin;
  $("#clock").hidden = config.chainId !== 31337;
  $("#clock .bar").replaceChildren(button("Плюс 2 хвилини", () => forward(121)), button("Плюс 1 година", () => forward(3600)));
  if (roles.admin) {
    const current = await controller.config();
    for (const name of ["minFee", "baseFee", "maxFee", "maxStep"]) $(`#config-form [name=${name}]`).value = Number(current[name]) / 10_000;
    $("#config-form [name=sensitivity]").value = Number(current.sensitivity) / 1e6;
    $("#oracle-form [name=previous]").value = config.oracle ?? "";
  }
}
async function forward(seconds) { // працює лише з локальним вузлом Hardhat
  const node = new JsonRpcProvider(config.rpc);
  await node.send("evm_increaseTime", [seconds]);
  await node.send("evm_mine", []);
  await refresh();
}
async function renderManage() {
  if (!roles.guardian) return;
  const { controller, pool } = contracts;
  const [list, delay, block, paused] = await Promise.all([readForecasts(0, 5), controller.VETO_DELAY(), pool.runner.provider.getBlock("latest"),
    Promise.all([controller.paused(), pool.paused()])]);
  const pending = list.filter((item) => item.status === "Pending");
  if (!$("#veto").contains(document.activeElement)) {
    $("#veto").replaceChildren(...(pending.length ? pending.map((item) => {
      const left = Number(item.submittedAt + delay) - block.timestamp;
      const reason = element("input", { placeholder: "Причина", ariaLabel: "Причина відхилення" });
      return element("div", {}, element("p", { textContent: `Прогноз №${item.id}: волатильність ${percent(item.volatility)}. ${left > 0 ? `Застосування можливе через ${left} с.` : "Прогноз уже можна застосувати."}` }),
        element("div", { className: "bar" }, reason, button("Відхилити прогноз", () => send("Відхилення прогнозу", () => controller.rejectForecast(item.id, reason.value.trim() || "без пояснення")))));
    }) : [element("p", { className: "muted", textContent: "Прогнозів, що очікують, немає." })]));
  }
  const toggle = (contract, name, stopped) => stopped
    ? button(`Відновити ${name}`, () => send(`Відновлення: ${name}`, () => contract.unpause()))
    : button(`Зупинити ${name}`, () => send(`Зупинка: ${name}`, () => contract.pause()));
  $("#pause").replaceChildren(toggle(controller, "прогнози", paused[0]), toggle(pool, "обміни", paused[1]));
}
$("#config-form").onsubmit = (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  const value = (name, unit) => Math.round(Number(form.get(name).replace(",", ".")) * unit);
  send("Зміна параметрів", () => contracts.controller.setConfig([...["minFee", "baseFee", "maxFee", "maxStep"].map((name) => value(name, 10_000)), value("sensitivity", 1e6)]));
};
$("#oracle-form").onsubmit = (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  send("Заміна оракула", () => contracts.controller.replaceOracle(form.get("previous").trim(), form.get("current").trim()));
};

// --- Оновлення ---

const VIEWS = {
  swap: () => Promise.all([renderQuote(), renderCharts()]), liquidity: renderPosition, decision: renderDecisions,
  audit: renderAudit, monitor: renderMonitor, manage: renderManage,
};
let tab = "swap", refreshing = null, again = false;
async function refresh() {
  if (refreshing) { again = true; return refreshing; }
  refreshing = (async () => {
    do {
      again = false;
      const [facts, view] = await Promise.allSettled([renderFacts(), VIEWS[tab]()]);
      const failed = [facts, view].find((result) => result.status === "rejected");
      const paused = failed ? false : await contracts.pool.paused().catch(() => false);
      notice(failed ? `Не вдалося оновити дані: ${explain(failed.reason, contracts)}` : wrongNetwork || (paused ? "Обміни тимчасово зупинено. Вивести ліквідність можна й зараз." : ""));
    } while (again);
  })().finally(() => { refreshing = null; });
  return refreshing;
}
function show(name) {
  tab = name;
  for (const item of document.querySelectorAll("[data-tab]")) item.setAttribute("aria-current", item.dataset.tab === name);
  for (const view of document.querySelectorAll("[data-view]")) view.hidden = view.dataset.view !== name;
  refresh();
}
$("#tabs").onclick = ({ target }) => target.dataset.tab && show(target.dataset.tab);

// --- Гаманець ---

let wrongNetwork = "";
const open = (runner) => Object.fromEntries(Object.entries(config.contracts).map(([name, { address, abi }]) => [name, new Contract(address, abi, runner)]));

async function connect() {
  if (!window.ethereum) { wrongNetwork = "Встановіть розширення MetaMask і перезавантажте сторінку."; return notice(wrongNetwork); }
  try {
    const provider = new BrowserProvider(window.ethereum);
    signer = await provider.getSigner();
    const { chainId } = await provider.getNetwork();
    if (Number(chainId) !== config.chainId) {
      const name = NETWORKS[config.chainId] ?? config.chainId;
      wrongNetwork = `Гаманець під'єднано до іншої мережі. Потрібна: ${name}.`;
      $("#account").replaceChildren(button(`Перейти: ${name}`, () => window.ethereum.request({ method: "wallet_switchEthereumChain", params: [{ chainId: `0x${config.chainId.toString(16)}` }] })
        .catch(() => notice("Перемкніть мережу в гаманці вручну."))));
      return notice(wrongNetwork);
    }
    wrongNetwork = "";
    account = signer.address;
    contracts = open(signer);
    await loadRoles();
    const role = roles.admin ? "адміністратор" : roles.guardian ? "охоронець" : "користувач";
    $("#account").replaceChildren(element("span", { title: account, textContent: `${short(account)} · ${role} · ${NETWORKS[config.chainId]}` }));
    await refresh();
  } catch (error) {
    notice(error.code === "ACTION_REJECTED" ? "Доступ до гаманця не надано." : explain(error, contracts));
  }
}
$("#connect").onclick = connect;
window.ethereum?.on?.("accountsChanged", () => location.reload());
window.ethereum?.on?.("chainChanged", () => location.reload());

config = await api("config");
contracts = open(new JsonRpcProvider(config.rpc)); // переглядати дані можна й без гаманця
show("swap");
setInterval(refresh, 4000);
