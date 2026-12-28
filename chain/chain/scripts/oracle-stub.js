// node scripts/oracle-stub.js --network localhost --volatility 12000
import { ReportStore } from "../offchain/store.js";
import { connect, readArgs } from "./context.js";
import { applyForecast, submitForecast } from "./oracle.js";
import { percent } from "./format.js";

const args = readArgs({ volatility: { type: "string", default: "8000" } });
const context = await connect(args.network);
const store = new ReportStore();

const before = await context.controller.currentFee();
const { id, inputHash, receipt } = await submitForecast(context, store, Number(args.volatility));
console.log(`Прогноз ${id}: волатильність ${percent(args.volatility)}, звіт ${inputHash}`);
console.log(`submitForecast ${receipt.hash}`);
const applied = await applyForecast(context, id);
console.log(`applyForecast  ${applied.hash}`);
console.log(`Комісія ${percent(before)} -> ${percent(await context.controller.currentFee())}`);
store.close();
