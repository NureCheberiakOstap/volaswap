// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {Test} from "forge-std/Test.sol";
import {FeeController} from "../contracts/FeeController.sol";
import {LiquidityPool} from "../contracts/LiquidityPool.sol";
import {MarketToken} from "../contracts/MarketToken.sol";
import {Base} from "./Base.sol";

/// @dev Виконує випадкові дії постачальників, трейдерів, оракула й охоронця.
contract Handler is Test {
    LiquidityPool private immutable pool;
    FeeController private immutable controller;
    MarketToken[2] private tokens;
    address private immutable oracle;
    address private immutable guardian;
    address[3] public actors = [address(0xA1), address(0xB2), address(0xC3)];

    /// @notice Найбільша зміна комісії за одне застосування.
    uint256 public largestStep;
    /// @notice Чи зменшувалася вартість однієї частки.
    bool public shareLostValue;
    uint256 public swaps;
    uint256 public applied;

    constructor(LiquidityPool p, FeeController c, MarketToken a, MarketToken b, address admin, address o, address g) {
        (pool, controller, oracle, guardian) = (p, c, o, g);
        tokens = [a, b];
        for (uint256 i = 0; i < 3; ++i) {
            for (uint256 j = 0; j < 2; ++j) {
                vm.prank(admin);
                tokens[j].mint(actors[i], 1e30);
                vm.prank(actors[i]);
                tokens[j].approve(address(p), type(uint256).max);
            }
        }
    }

    modifier checkShareValue() {
        uint256 before = _shareValue();
        _;
        if (_shareValue() < before) shareLostValue = true;
    }

    function add(uint256 who, uint256 a, uint256 b) external checkShareValue {
        vm.prank(actors[who % 3]);
        try pool.addLiquidity(bound(a, 1, 1e24), bound(b, 1, 1e27), 0, type(uint256).max) {} catch {}
    }

    function remove(uint256 who, uint256 part) external checkShareValue {
        address actor = actors[who % 3];
        uint256 shares = pool.balanceOf(actor);
        if (shares == 0) return;
        vm.prank(actor);
        pool.removeLiquidity(bound(part, 1, shares), 0, 0, type(uint256).max);
    }

    function swap(uint256 who, uint256 amount, bool side) external checkShareValue {
        vm.prank(actors[who % 3]);
        try pool.swap(address(tokens[side ? 0 : 1]), bound(amount, 1, 1e25), 0, 1_000_000, type(uint256).max) {
            ++swaps;
        } catch {}
    }

    function forecast(uint32 volatility, bool next) external {
        uint64 period = uint64(block.timestamp) / 1 hours * 1 hours + (next ? 1 hours : 0);
        vm.prank(oracle);
        try controller.submitForecast(period, volatility, 1, keccak256("report")) {} catch {}
    }

    function applyLast(uint256 back) external {
        uint256 count = controller.forecastCount();
        if (count == 0) return;
        uint256 before = controller.currentFee();
        try controller.applyForecast(count - 1 - bound(back, 0, count > 2 ? 2 : count - 1)) {
            uint256 current = controller.currentFee();
            uint256 step = current > before ? current - before : before - current;
            if (step > largestStep) largestStep = step;
            ++applied;
        } catch {}
    }

    function reject(uint256 chance) external {
        uint256 count = controller.forecastCount();
        if (count == 0 || chance % 5 != 0) return;
        vm.prank(guardian);
        try controller.rejectForecast(count - 1, "") {} catch {}
    }

    function wait(uint256 time) external {
        vm.warp(vm.getBlockTimestamp() + bound(time, 1 minutes, 90 minutes));
    }

    /// @dev Корінь добутку запасів на одну частку, помножений на 1e18.
    function _shareValue() private view returns (uint256) {
        (uint256 r0, uint256 r1) = pool.getReserves();
        return Math.mulDiv(Math.sqrt(r0 * r1), 1e18, pool.totalSupply());
    }
}

contract InvariantTest is Base {
    Handler internal handler;

    function setUp() public override {
        super.setUp();
        addLiquidity();
        handler = new Handler(pool, controller, eth, usd, admin, oracle, guardian);
        targetContract(address(handler));
    }

    /// @dev Записані запаси завжди дорівнюють справжнім балансам пулу.
    function invariant_ReservesMatchBalances() public view {
        (uint256 r0, uint256 r1) = pool.getReserves();
        assertEq(r0, eth.balanceOf(address(pool)));
        assertEq(r1, usd.balanceOf(address(pool)));
    }

    /// @dev Жодна дія не зменшує вартості частки постачальника.
    function invariant_ShareNeverLosesValue() public view {
        assertFalse(handler.shareLostValue());
    }

    /// @dev Комісія не виходить за встановлені межі.
    function invariant_FeeStaysInLimits() public view {
        uint24 fee = controller.currentFee();
        assertGe(fee, 1000);
        assertLe(fee, 10_000);
    }

    /// @dev Одне застосування не змінює комісію більше ніж на крок.
    function invariant_StepIsLimited() public view {
        assertLe(handler.largestStep(), 1000);
    }

    /// @dev Пул не можна вичерпати, а заблоковані частки лишаються на місці.
    function invariant_PoolIsNeverEmpty() public view {
        (uint256 r0, uint256 r1) = pool.getReserves();
        assertGt(r0, 0);
        assertGt(r1, 0);
        assertEq(pool.balanceOf(address(0xdEaD)), 1000);
    }
}
