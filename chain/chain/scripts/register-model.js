// Реєструє навчену модель: у контракт записуються версія та SHA-256 файлу моделі й картки.
// node scripts/register-model.js --network localhost --model lightgbm-1.0.0
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { connect, readArgs } from "./context.js";

const { network, model } = readArgs({ model: { type: "string", default: "lightgbm-1.0.0" } });
const digest = async (name) => `0x${createHash("sha256").update(await readFile(`../ml/models/${model}/${name}`)).digest("hex")}`;
const [artifactHash, cardHash] = [await digest("model.txt"), await digest("card.md")];

const { controller } = await connect(network);
const active = await controller.activeModel();
if (active !== 0n && (await controller.getModel(active)).artifactHash === artifactHash) {
  console.log(`Модель ${model} вже чинна, номер ${active}`);
} else {
  const receipt = await (await controller.registerModel(model, artifactHash, cardHash)).wait();
  console.log(`Модель ${model} зареєстровано, номер ${await controller.activeModel()}`);
  console.log(`  файл   ${artifactHash}\n  картка ${cardHash}\n  транзакція ${receipt.hash}`);
}
