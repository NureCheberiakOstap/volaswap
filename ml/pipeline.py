"""Увесь шлях від сирих даних до моделі, таблиць і графіків однією командою: python pipeline.py

python pipeline.py --tune      ще й заново підбирає гіперпараметри (додатково близько години)
python pipeline.py --from train починає з указаного кроку
"""
import argparse
import importlib
import time

from dexfee.config import DATA_DIR, PAIRS

STEPS = ["download", "tune", "train", "simulate", "figures"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="first", choices=STEPS, default="download")
    parser.add_argument("--tune", action="store_true")
    args = parser.parse_args()
    for step in STEPS[STEPS.index(args.first):]:
        if step == "tune" and not (args.tune or args.first == "tune"):
            continue  # знайдені параметри лежать у results/params_*.json
        if step == "download" and all((DATA_DIR / f"{pair}_{size}.parquet").is_file() for pair in PAIRS for size in ("1h", "1m")):
            print("== download: дані вже завантажено")
            continue
        print(f"== {step}", flush=True)
        started, module = time.perf_counter(), importlib.import_module(f"dexfee.{step}")
        for argument in ["lightgbm", "gru"] if step == "tune" else [None]:
            module.main(argument) if argument else module.main()
        print(f"== {step}: {time.perf_counter() - started:.0f} с", flush=True)


if __name__ == "__main__":
    main()
