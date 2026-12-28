# VolaSwap

Децентралізований обмінник із керованою комісією. Модель прогнозує волатильність наступної години,
оракул передає прогноз у контракт, а контракт плавно змінює комісію пулу.
Лабораторні роботи з дисципліни «Технологія блокчейн та машинне навчання», тема 15.

## Структура

    chain/     контракти Solidity, тести, скрипти розгортання (ЛР 2)
    ml/        дані, ознаки, моделі, ноутбуки (ЛР 1, ЛР 3)
    server/    API, індексатор подій, сервіс-оракул (ЛР 3)
    web/       вебінтерфейс (ЛР 3)
    docs/      діаграми та архітектурні рішення (ADR)

## Дані та аналіз

Потрібен Python 3.11 або новіший.

    cd ml
    pip install -r requirements.txt
    python -m dexfee.download          # близько 290 МБ
    jupyter notebook notebooks/01_eda.ipynb

Свічки Binance Public Data поширюються за ліцензією CC BY-NC-SA 4.0 і до репозиторію не входять.

## Контракти

Потрібен Node.js 22 або новіший.

    cd chain
    npm install
    npm test                    # 78 тестів Solidity і 6 тестів JavaScript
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
