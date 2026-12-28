// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {console} from "forge-std/console.sol";
import {Base} from "./Base.sol";
import {FeeController} from "../contracts/FeeController.sol";
import {LiquidityPool} from "../contracts/LiquidityPool.sol";

/// @dev Спроби заробити на пулі або зашкодити йому. Результати друкує `npm run attacks`.
contract AttacksTest is Base {
    address internal attacker = makeAddr("attacker");

    function setUp() public override {
        super.setUp();
        vm.startPrank(admin);
        eth.mint(attacker, 1000 ether);
        usd.mint(attacker, 2_000_000 ether);
        vm.stopPrank();
        approveAll(attacker);
    }

    function swap(address who, address token, uint256 amount, uint256 minimum) private returns (uint256) {
        vm.prank(who);
        return pool.swap(token, amount, minimum, ANY_FEE, deadline);
    }

    /// @dev Вартість усього, що є в адреси, у доларах за ціною 2000.
    function wealth(address who) private view returns (int256) {
        return int256(usd.balanceOf(who) + eth.balanceOf(who) * 2000);
    }

    /// @dev Сендвіч: зловмисник купує перед жертвою та продає одразу після неї.
    function sandwich(uint256 amount, uint256 victim) private returns (int256 profit) {
        int256 start = wealth(attacker);
        uint256 bought = swap(attacker, address(usd), amount, 0);
        swap(trader, address(usd), victim, 0);
        swap(attacker, address(eth), bought, 0);
        return wealth(attacker) - start;
    }

    function test_SandwichWorksWithoutLimit() public {
        addLiquidity();
        int256 profit = sandwich(50_000 ether, 10_000 ether);
        console.log("sandwich, no limit: attacker profit, USD", uint256(profit) / 1e18);
        assertGt(profit, 0);
    }

    function test_SandwichFailsWhenTraderSetsMinimum() public {
        addLiquidity();
        (uint256 expected,) = pool.quote(address(usd), 10_000 ether);
        uint256 minimum = expected * 995 / 1000; // допуск інтерфейсу 0,5 %
        swap(attacker, address(usd), 50_000 ether, 0);
        vm.expectRevert(LiquidityPool.SlippageExceeded.selector);
        swap(trader, address(usd), 10_000 ether, minimum);
    }

    /// @dev Найбільша сума, з якою обмін жертви ще проходить через допуск 0,5 %.
    function largestAttack(uint256 victim) private returns (uint256 low) {
        (uint256 expected,) = pool.quote(address(usd), victim);
        uint256 high = 50_000 ether;
        while (high - low > 1 ether) {
            uint256 middle = (low + high) / 2;
            uint256 snapshot = vm.snapshotState();
            swap(attacker, address(usd), middle, 0);
            (uint256 output,) = pool.quote(address(usd), victim);
            vm.revertToState(snapshot);
            if (output >= expected * 995 / 1000) low = middle;
            else high = middle;
        }
    }

    /// @dev Допуск обмежує здобич: великий обмін втрачає не більше за 0,5 % суми.
    function test_ToleranceBoundsSandwichOfLargeSwap() public {
        addLiquidity();
        int256 profit = sandwich(largestAttack(10_000 ether), 10_000 ether);
        console.log("sandwich of a 10000 USD swap, 0.5% limit: profit, USD cents", profit / 1e16);
        assertLt(profit, 50 ether);
    }

    /// @dev Обмін на 0,25 % пулу атакувати збитково: двічі сплачена комісія більша за здобич.
    function test_SandwichOfSmallSwapLosesMoney() public {
        addLiquidity();
        int256 profit = sandwich(largestAttack(500 ether), 500 ether);
        console.log("sandwich of a 500 USD swap, 0.5% limit: profit, USD cents", profit / 1e16);
        assertLt(profit, 0);
    }

    /// @dev Завищення ціни частки: перший постачальник дарує пулу токени, щоб внесок другого округлився до нуля.
    function test_ShareInflationIsNotProfitable() public {
        vm.startPrank(attacker);
        pool.addLiquidity(1001, 1001 * 2000, 0, deadline);
        eth.transfer(address(pool), 100 ether);
        usd.transfer(address(pool), 200_000 ether);
        vm.stopPrank();

        vm.prank(provider);
        (uint256 shares,,) = pool.addLiquidity(1 ether, 2000 ether, 0, deadline);
        int256 before = wealth(provider);
        vm.prank(provider);
        pool.removeLiquidity(shares, 0, 0, deadline);
        console.log("inflation: victim gets back, USD", uint256(wealth(provider) - before) / 1e18);
        assertApproxEqAbs(wealth(provider) - before, 4000 ether, 1 ether);
        assertEq(eth.balanceOf(attacker), 900 ether - 1001); // подарунок втрачено
    }

    /// @dev Викрадений ключ оракула намагається підняти комісію до межі. Охоронець бездіє.
    function test_StolenOracleNeedsSevenHoursToReachMaximum() public {
        uint256 hoursNeeded;
        while (controller.currentFee() < defaultConfig().maxFee) {
            nextHour();
            submitAndApply(type(uint32).max);
            hoursNeeded++;
        }
        console.log("stolen oracle: hours to reach 1%", hoursNeeded);
        assertEq(hoursNeeded, 7);
    }

    /// @dev Комісію знижено, щоб дешевше обміняти: охоронець відхиляє прогноз за дві хвилини паузи.
    function test_ForecastCannotTakeEffectInstantly() public {
        uint256 id = submit(1);
        vm.expectRevert(abi.encodeWithSelector(FeeController.VetoNotOver.selector, id, START + 120));
        vm.prank(attacker);
        controller.applyForecast(id);
        vm.prank(guardian);
        controller.rejectForecast(id, "suspicious");
        skip(120);
        vm.expectRevert();
        controller.applyForecast(id);
        assertEq(controller.currentFee(), 3000);
    }

    /// @dev Зловмисник вносить ліквідність перед великим обміном і відразу її забирає.
    function test_JustInTimeLiquidityTakesOnlyFeeShare() public {
        addLiquidity();
        int256 start = wealth(attacker);
        vm.prank(attacker);
        (uint256 shares,,) = pool.addLiquidity(900 ether, 1_800_000 ether, 0, deadline);
        swap(trader, address(usd), 100_000 ether, 0);
        // Ціна пулу зрушила, тому арбітражер повертає її до ринкової.
        uint256 back = eth.balanceOf(trader) - 1000 ether;
        swap(trader, address(eth), back, 0);
        vm.prank(attacker);
        pool.removeLiquidity(shares, 0, 0, deadline);
        int256 profit = wealth(attacker) - start;
        console.log("just-in-time liquidity: share of fees, USD", uint256(profit) / 1e18);
        assertGt(profit, 0); // атака можлива: це описано в обмеженнях
        assertLt(uint256(profit), 100_000 ether * 2 * 3000 / 1_000_000); // не більше за самі комісії
    }
}
