// Заглушка оракула: надсилає в контракт задану волатильність замість прогнозу моделі.
// У лабораторній роботі № 3 її замінює сервіс із навченою моделлю.
import { HOUR } from "./context.js";

export const STUB_MODEL = "stub-0.1.0";

/** Перша година, на яку ще можна подати прогноз: поточна або наступна. */
export async function freePeriod({ controller, clock }) {
  for (let attempt = 0; attempt < 2; attempt++) {
    const hour = await clock.hour();
    for (const period of [hour, hour + HOUR]) {
      if ((await controller.forecastFor(period)) === 0n) return period;
    }
    if (!clock.local) break;
    await clock.waitUntil(hour + HOUR);
  }
  throw new Error("Прогнози на поточну й наступну години вже подано. Спробуйте в наступній годині.");
}

export async function submitForecast(context, store, volatility) {
  const { controller, oracle } = context;
  const periodStart = await freePeriod(context);
  const modelId = await controller.activeModel();
  const report = {
    periodStart,
    model: (await controller.getModel(modelId)).version,
    volatility,
    inputs: { source: "заглушка", note: "тестове значення, не прогноз моделі" },
  };
  const inputHash = store.put(report);
  const transaction = await controller.connect(oracle).submitForecast(periodStart, volatility, modelId, inputHash);
  const receipt = await transaction.wait();
  return { id: Number((await controller.forecastFor(periodStart)) - 1n), periodStart, inputHash, receipt };
}

export async function applyForecast({ controller, oracle, clock }, id) {
  const { submittedAt } = (await controller.getForecasts(id, 1))[0];
  await clock.waitUntil(Number(submittedAt + (await controller.VETO_DELAY())));
  return (await controller.connect(oracle).applyForecast(id)).wait();
}
