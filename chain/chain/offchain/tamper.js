// Навчальна підміна звіту у сховищі, щоб показати перевірку цілісності:
// node offchain/tamper.js --network localhost --id 3 (--restore повертає початковий вміст)
import { connect, readArgs } from "../scripts/context.js";
import { ReportStore } from "./store.js";

const { network, id, restore } = readArgs({ id: { type: "string" }, restore: { type: "boolean" } });
const { controller } = await connect(network);
const [{ inputHash, volatility }] = await controller.getForecasts(Number(id), 1);
const store = new ReportStore();
// Заглушка записує волатильність у поле volatility, справжній оракул – у поле ppm.
const forms = ["volatility", "ppm"].map((field) => [`"${field}": ${volatility}`, `"${field}": ${volatility / 10n}`]);
const before = store.get(inputHash);
const [genuine, forged] = forms.find((pair) => pair.some((text) => before?.includes(`${text}\n`) || before?.includes(`${text},`))) ?? [];
if (genuine) {
  const [from, to] = restore ? [forged, genuine] : [genuine, forged];
  store.db.prepare("UPDATE reports SET body = replace(body, ?, ?) WHERE hash = ?").run(from, to, inputHash);
  console.log(`У звіті прогнозу ${id}: ${from} -> ${to}`);
} else console.log("Звіт не знайдено");
store.close();
