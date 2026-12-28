// Перевірка цілісності звітів прогнозів: node scripts/check-report.js --network localhost [--id 3]
import { ReportStore } from "../offchain/store.js";
import { connect, readArgs } from "./context.js";

const args = readArgs({ id: { type: "string" } });
const { controller } = await connect(args.network);
const store = new ReportStore();
const TEXT = { ok: "справжній", tampered: "ПІДМІНЕНО", missing: "ВІДСУТНІЙ" };

const first = args.id === undefined ? 0 : Number(args.id);
const forecasts = await controller.getForecasts(first, args.id === undefined ? 100 : 1);
let failed = 0;
for (const [index, { inputHash }] of forecasts.entries()) {
  const { status, actual } = store.verify(inputHash);
  if (status !== "ok") failed++;
  console.log(`Прогноз ${first + index}: ${TEXT[status]}`);
  console.log(`  у контракті ${inputHash}`);
  if (actual) console.log(`  у сховищі   ${actual}`);
}
store.close();
process.exitCode = failed ? 1 : 0;
