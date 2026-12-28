// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @title Джерело комісії для пулу
interface IFeeController {
    /// @notice Чинна комісія в мільйонних частках: 3000 = 0,30 %.
    function currentFee() external view returns (uint24 fee);
}
