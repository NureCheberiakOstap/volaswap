#!/usr/bin/env bash
# Статичний аналіз робочих контрактів.
# Аналіз іде в тимчасовій теці без конфігурацій Hardhat і Foundry, тому потрібні лише slither і solc 0.8.28.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/node_modules"
cp -r contracts "$work/"
cp -r node_modules/@openzeppelin "$work/node_modules/"
cd "$work"
status=0
for contract in FeeController LiquidityPool MarketToken; do
  echo "=== $contract ==="
  slither "contracts/$contract.sol" --compile-force-framework solc --solc "${SOLC_PATH:-solc}" \
    --solc-remaps "@openzeppelin/=node_modules/@openzeppelin/" \
    --solc-args "--evm-version cancun --optimize" --solc-disable-warnings \
    --filter-paths "node_modules" "$@" || status=1
done
exit $status
