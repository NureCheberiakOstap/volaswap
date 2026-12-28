# VolaSwap

Децентралізований обмінник із керованою комісією. Модель прогнозує волатильність наступної години,
оракул передає прогноз у контракт, а контракт плавно змінює комісію пулу.
Лабораторні роботи з дисципліни «Технологія блокчейн та машинне навчання», тема 15.

## Швидкий запуск

    SOURCE=replay docker compose up --build

Команда піднімає локальну мережу, розгортає контракти, реєструє модель, запускає оракул та API.
Застосунок відкриється на <http://localhost:8000>, документація API – на <http://localhost:8000/docs>.
Без `SOURCE=replay` оракул бере живі дані Binance. З ним – історію від 8 листопада 2026 року, 17:00 UTC,
тому прогнози можна отримувати швидко: адміністратор перемотує час кнопками на вкладці «Керування».

Гаманець: додайте в MetaMask мережу `http://localhost:8545` (chainId 31337) та імпортуйте тестові ключі,
які `docker compose logs chain` показує під час запуску. Ролі: №0 – адміністратор, №1 – оракул, №2 – охоронець,
№3 – постачальник, №4 – трейдер. Ключі загальновідомі, справжніх коштів на них тримати не можна.

## Структура

    chain/        контракти Solidity, тести, скрипти розгортання (ЛР 2)
    ml/           дані, ознаки, моделі, ноутбуки (ЛР 1, ЛР 3)
    server/       API, індексатор подій, сервіс-оракул (ЛР 3)
    web/          вебінтерфейс (ЛР 3)
    e2e/          сценарій у браузері (ЛР 3)
    experiments/  досліди та їхні сирі результати (ЛР 4)
    docs/         діаграми та архітектурні рішення (ADR)

## Дані та аналіз

Потрібен Python 3.11 або новіший.

    cd ml
    pip install -r requirements.txt
    python -m dexfee.download          # близько 290 МБ
    jupyter notebook notebooks/01_eda.ipynb

Навчання моделей, таблиці та графіки однією командою:

    python pipeline.py                 # близько 20 хвилин на 4 ядрах
    python pipeline.py --tune          # разом із підбором гіперпараметрів
    python -m pytest                   # 7 тестів: витік майбутнього, поділ, метрики, імітація

Зерна генераторів зафіксовано. Результати лежать у `ml/results`, моделі з картками – у `ml/models/<версія>`.

Свічки Binance Public Data поширюються за ліцензією CC BY-NC-SA 4.0 і до репозиторію не входять.

## Контракти

Потрібен Node.js 22 або новіший.

    cd chain
    npm install
    npm test                    # 86 тестів Solidity (8 з них – атаки) і 6 тестів JavaScript
    npm run coverage
    npm run gas                 # газ до і після оптимізації

Локальна мережа, у двох терміналах:

    npm run node
    npm run deploy:local && npm run seed && npm run scenario

`npm run oracle:stub -- --volatility 12000` подає один тестовий прогноз від імені оракула.
`npm run check` звіряє збережені звіти з хешами в контракті, `npm run tamper -- --id 3` підмінює звіт для демонстрації.

### Sepolia

Скопіюйте `.env.example` у `.env`, заповніть ключі двох тестових акаунтів (розгортач і оракул) та виконайте:

    npm run deploy:sepolia
    npm run verify:sepolia
    npm run seed -- --network sepolia
    npm run scenario -- --network sepolia

| Контракт | Адреса в Sepolia |
| --- | --- |
| tETH, tUSD | – |
| FeeController | – |
| LiquidityPool | – |

### Статичний аналіз

`npm run slither` потребує `slither-analyzer` і `solc` 0.8.28. Зауваження двох видів прийнято свідомо:

- `timestamp`: години прогнозів і пауза на відхилення вимірюються хвилинами, а час блоку зсувається щонайбільше на секунди;
- `divide-before-multiply`: ділення й множення на 3600 навмисно відкидають хвилини, щоб отримати початок години.

## Оракул, API та інтерфейс без Docker

Потрібні локальний вузол, розгорнуті контракти та завантажені дані (для `SOURCE=replay`).

    cd chain && npm run deploy:local && npm run seed -- --basic && npm run model:register
    cd ../server && pip install -r requirements.txt
    export PYTHONPATH=.:../ml SOURCE=replay REPLAY_FROM=2026-11-08T17:00
    ORACLE_PRIVATE_KEY=0x… python -m volaswap.oracle
    uvicorn volaswap.api:app --port 8000

Тести сервера: `cd server && python -m pytest` (44 тести). Сценарій у браузері з гаманцем-заміною:
`cd e2e && npm install && npx playwright install chromium && npm test`.

## Досліди (ЛР 4)

Дані та сирі результати – у `experiments/results`.

    cd chain && npm run attacks                              # атаки на контракти
    node scripts/experiments.js growth                       # газ і кількість записів
    node scripts/experiments.js latency|throughput           # потрібен локальний вузол
    node scripts/experiments.js latency --network sepolia --count 20
    cd .. && python experiments/models.py significance|robustness|size|versions
    python experiments/stages.py                             # тривалість етапів прогнозу
    python experiments/load.py api|central                   # навантаження
    python experiments/figures.py                            # графіки
