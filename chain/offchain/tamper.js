// Навчальна підміна звіту у сховищі, щоб показати перевірку цілісності:
// node offchain/tamper.js --network localhost --id 3 (--restore повертає початковий вміст)
import { connect, readArgs } from "../scripts/context.js";
import { ReportStore } from "./store.js";

const { network, id, restore } = readArgs({ id: { type: "string" }, restore: { type: "boolean" } });
const { controller } = await connect(network);
const [{ inputHash, volatility }] = await controller.getForecasts(Number(id), 1);
const store = new ReportStore();
const [genuine, forged] = [`"volatility": ${volatility}`, `"volatility": ${volatility / 10n}`];
const [from, to] = restore ? [forged, genuine] : [genuine, forged];
const { changes } = store.db.prepare("UPDATE reports SET body = replace(body, ?, ?) WHERE hash = ?").run(from, to, inputHash);
console.log(changes ? `У звіті прогнозу ${id}: ${from} -> ${to}` : "Звіт не знайдено");
store.close();
