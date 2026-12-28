// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {FeeController} from "../contracts/FeeController.sol";
import {Base} from "./Base.sol";

/// @dev Інтеграційні тести: кілька контрактів і ролей в одному сценарії.
contract ScenarioTest is Base {
    function test_FullScenario() public {
        uint256 shares = addLiquidity();
        uint256 fees;
        uint256[3] memory outputs;
        for (uint256 i = 0; i < 3; ++i) {
            vm.prank(trader);
            outputs[i] = pool.swap(address(eth), 1 ether, 0, ANY_FEE, deadline);
            fees += controller.currentFee();
            submitAndApply(30_000);
            nextHour();
        }
        assertEq(fees, 3000 + 4000 + 5000);
        assertGt(outputs[0], outputs[1]);
        assertGt(outputs[1], outputs[2]);
        vm.prank(provider);
        (uint256 a0, uint256 a1) = pool.removeLiquidity(shares, 0, 0, deadline);
        assertGt(a0 * a1, 100 ether * 200_000 ether);
    }

    /// @dev Викрадений ключ оракула: шкода обмежена кроком, а ключ замінюють.
    function test_StolenOracleKeyIsContained() public {
        addLiquidity();
        submitAndApply(type(uint32).max); // найбільше можливе значення
        assertEq(controller.currentFee(), 4000);

        nextHour();
        uint256 id = submit(type(uint32).max);
        vm.prank(guardian);
        controller.rejectForecast(id, "stolen key");
        vm.prank(admin);
        controller.replaceOracle(oracle, stranger);
        vm.expectRevert(missingRole(oracle, controller.ORACLE_ROLE()));
        vm.prank(oracle);
        controller.submitForecast(START + 2 hours, 1, MODEL, HASH);

        vm.prank(trader); // обміни весь цей час працюють
        pool.swap(address(eth), 1 ether, 0, 4000, deadline);
    }

    /// @dev Оракул зник: пул працює далі з базовою комісією.
    function test_PoolSurvivesSilentOracle() public {
        addLiquidity();
        submitAndApply(30_000);
        skip(30 days);
        vm.prank(trader);
        pool.swap(address(eth), 1 ether, 0, 3000, deadline);
    }

    /// @dev Пауза контролера не зупиняє обмінів.
    function test_PausedControllerDoesNotStopSwaps() public {
        addLiquidity();
        vm.prank(guardian);
        controller.pause();
        vm.prank(trader);
        pool.swap(address(eth), 1 ether, 0, 3000, deadline);
    }

    /// @dev Після зміни моделі старі прогнози й далі вказують на свою версію.
    function test_HistoryKeepsModelVersion() public {
        submit(9000);
        nextHour();
        vm.prank(admin);
        controller.registerModel("model-2", HASH, HASH);
        uint64 period = hour();
        vm.prank(oracle);
        controller.submitForecast(period, 9000, 2, HASH);
        FeeController.Forecast[] memory list = controller.getForecasts(0, 10);
        assertEq(list[0].modelId, 1);
        assertEq(list[1].modelId, 2);
        assertEq(controller.getModel(1).version, "model-1");
    }
}
