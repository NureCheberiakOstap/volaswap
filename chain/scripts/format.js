import { formatEther } from "ethers";

/** 3000 мільйонних часток -> "0.30 %" */
export const percent = (pips) => `${(Number(pips) / 10_000).toFixed(2)} %`;
export const amount = (wei, digits = 4) => Number(formatEther(wei)).toFixed(digits);
