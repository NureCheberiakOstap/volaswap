// Позаланцюгове сховище звітів прогнозу: таблиця SQLite, ключ – keccak256 вмісту.
// Той самий хеш записано в контракті, тому підміну видно без довіри до сховища.
import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { keccak256, toUtf8Bytes } from "ethers";

export const hashOf = (text) => keccak256(toUtf8Bytes(text));

export class ReportStore {
  constructor(path = process.env.REPORTS_DB ?? "../data/reports.db") {
    if (path !== ":memory:") mkdirSync(dirname(path), { recursive: true });
    this.db = new DatabaseSync(path);
    this.db.exec("CREATE TABLE IF NOT EXISTS reports (hash TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT");
  }

  /** Зберігає звіт і повертає його хеш. Повторний запис того самого звіту нічого не змінює. */
  put(report) {
    const body = JSON.stringify(report, null, 2);
    const hash = hashOf(body);
    this.db.prepare("INSERT OR IGNORE INTO reports VALUES (?, ?)").run(hash, body);
    return hash;
  }

  /** Повертає збережений текст або undefined. */
  get(hash) {
    return this.db.prepare("SELECT body FROM reports WHERE hash = ?").get(hash)?.body;
  }

  /** Звіряє вміст із хешем, прочитаним із контракту. */
  verify(chainHash) {
    const body = this.get(chainHash);
    if (body === undefined) return { status: "missing" };
    const actual = hashOf(body);
    return { status: actual === chainHash ? "ok" : "tampered", actual, body };
  }

  close() {
    this.db.close();
  }
}
