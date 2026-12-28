// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {FeeController} from "../contracts/FeeController.sol";
import {Base} from "./Base.sol";

contract FeeControllerTest is Base {
    // --- Розгортання ---

    function test_ConstructorAssignsRolesAndConfig() public view {
        assertTrue(controller.hasRole(controller.DEFAULT_ADMIN_ROLE(), admin));
        assertTrue(controller.hasRole(controller.ORACLE_ROLE(), oracle));
        assertTrue(controller.hasRole(controller.GUARDIAN_ROLE(), guardian));
        FeeController.FeeConfig memory c = controller.config();
        assertEq(c.minFee, 1000);
        assertEq(c.baseFee, 3000);
        assertEq(c.maxFee, 10_000);
        assertEq(c.maxStep, 1000);
        assertEq(c.sensitivity, 400_000);
    }

    function test_RevertWhen_ConstructorGetsZeroAddress() public {
        vm.expectRevert(FeeController.ZeroAddress.selector);
        new FeeController(address(0), oracle, guardian, defaultConfig());
        vm.expectRevert(FeeController.ZeroAddress.selector);
        new FeeController(admin, address(0), guardian, defaultConfig());
        vm.expectRevert(FeeController.ZeroAddress.selector);
        new FeeController(admin, oracle, address(0), defaultConfig());
    }

    // --- Подання прогнозу ---

    function test_SubmitStoresResultModelAndHash() public {
        vm.expectEmit(address(controller));
        emit FeeController.ForecastSubmitted(0, START, oracle, 9000, MODEL, HASH);
        uint256 id = submit(9000);

        FeeController.Forecast memory f = controller.getForecasts(id, 1)[0];
        assertEq(f.periodStart, START);
        assertEq(f.submittedAt, START);
        assertEq(f.volatility, 9000);
        assertEq(f.modelId, MODEL);
        assertEq(f.inputHash, HASH);
        assertEq(f.fee, 0);
        assertTrue(f.status == FeeController.Status.Pending);
        assertEq(controller.forecastFor(START), id + 1);
    }

    function test_SubmitAcceptsNextHour() public {
        vm.prank(oracle);
        controller.submitForecast(START + 1 hours, 9000, MODEL, HASH);
        assertEq(controller.forecastCount(), 1);
    }

    function test_RevertWhen_StrangerSubmits() public {
        vm.expectRevert(missingRole(stranger, controller.ORACLE_ROLE()));
        vm.prank(stranger);
        controller.submitForecast(START, 9000, MODEL, HASH);
    }

    function test_RevertWhen_PeriodIsWrong() public {
        uint64[4] memory periods = [START - 1 hours, START + 2 hours, START + 1, uint64(0)];
        for (uint256 i = 0; i < periods.length; ++i) {
            vm.expectRevert(abi.encodeWithSelector(FeeController.InvalidPeriod.selector, periods[i]));
            vm.prank(oracle);
            controller.submitForecast(periods[i], 9000, MODEL, HASH);
        }
    }

    function test_RevertWhen_PeriodSubmittedTwice() public {
        submit(9000);
        vm.expectRevert(abi.encodeWithSelector(FeeController.AlreadySubmitted.selector, START));
        vm.prank(oracle);
        controller.submitForecast(START, 9500, MODEL, HASH);
    }

    function test_RevertWhen_VolatilityIsZero() public {
        vm.expectRevert(FeeController.InvalidVolatility.selector);
        vm.prank(oracle);
        controller.submitForecast(START, 0, MODEL, HASH);
    }

    function test_RevertWhen_InputHashIsEmpty() public {
        vm.expectRevert(FeeController.EmptyHash.selector);
        vm.prank(oracle);
        controller.submitForecast(START, 9000, MODEL, bytes32(0));
    }

    function test_RevertWhen_ModelIsNotActive() public {
        vm.prank(admin);
        controller.registerModel("model-2", HASH, HASH);
        vm.expectRevert(abi.encodeWithSelector(FeeController.ModelNotActive.selector, 1, 2));
        vm.prank(oracle);
        controller.submitForecast(START, 9000, 1, HASH);
    }

    function test_RevertWhen_NoModelRegistered() public {
        FeeController fresh = new FeeController(admin, oracle, guardian, defaultConfig());
        vm.expectRevert(abi.encodeWithSelector(FeeController.ModelNotActive.selector, 0, 0));
        vm.prank(oracle);
        fresh.submitForecast(START, 9000, 0, HASH);
    }

    // --- Застосування ---

    function test_ApplyMovesFeeByLimitedStepUp() public {
        uint256 id = submit(30_000); // ціль 1000 + 30 000 · 0,4 = 13 000, обмежено 10 000
        skip(2 minutes);
        vm.expectEmit(address(controller));
        emit FeeController.ForecastApplied(id, 3000, 4000, 10_000);
        vm.prank(stranger); // застосувати може будь-хто
        controller.applyForecast(id);
        assertEq(controller.currentFee(), 4000);
        FeeController.Forecast memory f = controller.getForecasts(id, 1)[0];
        assertEq(f.fee, 4000);
        assertTrue(f.status == FeeController.Status.Applied);
        assertEq(controller.feeValidUntil(), START + 2 hours);
    }

    function test_ApplyMovesFeeByLimitedStepDown() public {
        submitAndApply(1); // ціль 1000
        assertEq(controller.currentFee(), 2000);
    }

    function test_ApplyReachesTargetWithinStep() public {
        submitAndApply(6000); // ціль 1000 + 2400 = 3400
        assertEq(controller.currentFee(), 3400);
        nextHour();
        submitAndApply(5000); // ціль 3000
        assertEq(controller.currentFee(), 3000);
    }

    function test_ApplyAccumulatesStepsOverHours() public {
        for (uint256 i = 0; i < 9; ++i) {
            submitAndApply(100_000);
            nextHour();
        }
        assertEq(controller.currentFee(), 10_000);
    }

    function test_RevertWhen_AppliedBeforeVetoDelay() public {
        uint256 id = submit(9000);
        skip(2 minutes - 1);
        vm.expectRevert(abi.encodeWithSelector(FeeController.VetoNotOver.selector, id, START + 2 minutes));
        controller.applyForecast(id);
    }

    function test_RevertWhen_NewerForecastAlreadyApplied() public {
        uint256 current = submit(9000);
        vm.prank(oracle);
        uint256 next = controller.submitForecast(START + 1 hours, 9000, MODEL, HASH);
        skip(2 minutes);
        controller.applyForecast(next);
        vm.expectRevert(abi.encodeWithSelector(FeeController.NewerForecastApplied.selector, current));
        controller.applyForecast(current);
    }

    // --- Недопустимі переходи стану ---

    function test_RevertWhen_AppliedTwice() public {
        uint256 id = submitAndApply(9000);
        expectWrongStatus(id, FeeController.Status.Applied);
        controller.applyForecast(id);
    }

    function test_RevertWhen_RejectedAfterApplied() public {
        uint256 id = submitAndApply(9000);
        expectWrongStatus(id, FeeController.Status.Applied);
        vm.prank(guardian);
        controller.rejectForecast(id, "late");
    }

    function test_RevertWhen_AppliedAfterRejected() public {
        uint256 id = submit(9000);
        vm.prank(guardian);
        controller.rejectForecast(id, "bad");
        skip(2 minutes);
        expectWrongStatus(id, FeeController.Status.Rejected);
        controller.applyForecast(id);
    }

    function test_RevertWhen_AppliedAfterExpiry() public {
        uint256 id = submit(9000);
        vm.warp(START + 1 hours - 1);
        assertTrue(controller.statusOf(id) == FeeController.Status.Pending);
        vm.warp(START + 1 hours);
        assertTrue(controller.statusOf(id) == FeeController.Status.Expired);
        assertTrue(controller.getForecasts(id, 1)[0].status == FeeController.Status.Expired);
        expectWrongStatus(id, FeeController.Status.Expired);
        controller.applyForecast(id);
    }

    function test_RevertWhen_ForecastIsUnknown() public {
        assertTrue(controller.statusOf(5) == FeeController.Status.None);
        vm.expectRevert(abi.encodeWithSelector(FeeController.UnknownForecast.selector, 5));
        controller.applyForecast(5);
    }

    // --- Відхилення ---

    function test_GuardianRejectsForecast() public {
        uint256 id = submit(900_000);
        vm.expectEmit(address(controller));
        emit FeeController.ForecastRejected(id, guardian, "impossible");
        vm.prank(guardian);
        controller.rejectForecast(id, "impossible");
        assertTrue(controller.statusOf(id) == FeeController.Status.Rejected);
        assertEq(controller.currentFee(), 3000);
    }

    function test_RevertWhen_OracleRejects() public {
        uint256 id = submit(9000);
        vm.expectRevert(missingRole(oracle, controller.GUARDIAN_ROLE()));
        vm.prank(oracle);
        controller.rejectForecast(id, "");
    }

    // --- Строк дії комісії ---

    function test_FeeReturnsToBaseWhenOracleIsSilent() public {
        submitAndApply(30_000);
        vm.warp(START + 2 hours - 1);
        assertEq(controller.currentFee(), 4000);
        vm.warp(START + 2 hours);
        assertEq(controller.currentFee(), 3000);
    }

    // --- Моделі ---

    function test_RegisterModelMakesItActive() public {
        vm.expectEmit(address(controller));
        emit FeeController.ModelRegistered(2, "model-2", HASH, keccak256("card"));
        vm.prank(admin);
        controller.registerModel("model-2", HASH, keccak256("card"));
        assertEq(controller.activeModel(), 2);
        assertEq(controller.getModel(2).version, "model-2");
        assertEq(controller.getModel(2).cardHash, keccak256("card"));
    }

    function test_ActivateModelRollsBack() public {
        vm.startPrank(admin);
        controller.registerModel("model-2", HASH, HASH);
        vm.expectEmit(address(controller));
        emit FeeController.ModelActivated(1);
        controller.activateModel(1);
        vm.stopPrank();
        submit(9000);
        assertEq(controller.getForecasts(0, 1)[0].modelId, 1);
    }

    function test_RevertWhen_ModelIsUnknown() public {
        for (uint16 id = 0; id < 3; id += 2) {
            vm.expectRevert(abi.encodeWithSelector(FeeController.UnknownModel.selector, id));
            controller.getModel(id);
            vm.expectRevert(abi.encodeWithSelector(FeeController.UnknownModel.selector, id));
            vm.prank(admin);
            controller.activateModel(id);
        }
    }

    function test_RevertWhen_ModelHashIsEmpty() public {
        vm.startPrank(admin);
        vm.expectRevert(FeeController.EmptyHash.selector);
        controller.registerModel("x", bytes32(0), HASH);
        vm.expectRevert(FeeController.EmptyHash.selector);
        controller.registerModel("x", HASH, bytes32(0));
    }

    function test_RevertWhen_NonAdminManagesModels() public {
        bytes32 role = controller.DEFAULT_ADMIN_ROLE();
        vm.startPrank(oracle);
        vm.expectRevert(missingRole(oracle, role));
        controller.registerModel("x", HASH, HASH);
        vm.expectRevert(missingRole(oracle, role));
        controller.activateModel(1);
    }

    // --- Заміна оракула ---

    function test_ReplaceOracleRevokesOldKey() public {
        address fresh = makeAddr("newOracle");
        vm.expectEmit(address(controller));
        emit FeeController.OracleReplaced(oracle, fresh);
        vm.prank(admin);
        controller.replaceOracle(oracle, fresh);

        vm.expectRevert(missingRole(oracle, controller.ORACLE_ROLE()));
        vm.prank(oracle);
        controller.submitForecast(START, 9000, MODEL, HASH);
        vm.prank(fresh);
        controller.submitForecast(START, 9000, MODEL, HASH);
    }

    function test_RevertWhen_ReplacingWrongOracle() public {
        vm.startPrank(admin);
        vm.expectRevert(abi.encodeWithSelector(FeeController.NotOracle.selector, stranger));
        controller.replaceOracle(stranger, trader);
        vm.expectRevert(FeeController.ZeroAddress.selector);
        controller.replaceOracle(oracle, address(0));
    }

    // --- Параметри ---

    function test_SetConfigKeepsFeeInsideNewLimits() public {
        submitAndApply(30_000); // 4000
        vm.startPrank(admin);
        vm.expectEmit(address(controller));
        emit FeeController.ConfigChanged(1000, 2000, 3500, 500, 100_000);
        controller.setConfig(FeeController.FeeConfig(1000, 2000, 3500, 500, 100_000));
        assertEq(controller.currentFee(), 3500);
        controller.setConfig(FeeController.FeeConfig(5000, 6000, 9000, 500, 100_000));
        assertEq(controller.currentFee(), 5000);
    }

    function test_RevertWhen_ConfigIsInvalid() public {
        FeeController.FeeConfig[4] memory bad = [
            FeeController.FeeConfig(4000, 3000, 10_000, 1000, 1), // min > base
            FeeController.FeeConfig(1000, 3000, 2000, 1000, 1), // base > max
            FeeController.FeeConfig(1000, 3000, 20_001, 1000, 1), // понад 2 %
            FeeController.FeeConfig(1000, 3000, 10_000, 0, 1) // нульовий крок
        ];
        vm.startPrank(admin);
        for (uint256 i = 0; i < bad.length; ++i) {
            vm.expectRevert(FeeController.InvalidConfig.selector);
            controller.setConfig(bad[i]);
        }
    }

    function test_RevertWhen_NonAdminChangesConfig() public {
        vm.expectRevert(missingRole(guardian, controller.DEFAULT_ADMIN_ROLE()));
        vm.prank(guardian);
        controller.setConfig(defaultConfig());
    }

    // --- Пауза ---

    function test_PauseStopsForecastsButNotRejection() public {
        uint256 id = submit(9000);
        vm.prank(guardian);
        controller.pause();
        skip(2 minutes);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        controller.applyForecast(id);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        vm.prank(oracle);
        controller.submitForecast(START + 1 hours, 9000, MODEL, HASH);
        vm.startPrank(guardian);
        controller.rejectForecast(id, "incident");
        controller.unpause();
        vm.stopPrank();
        vm.prank(oracle);
        controller.submitForecast(START + 1 hours, 9000, MODEL, HASH);
    }

    function test_RevertWhen_AdminPauses() public {
        bytes32 role = controller.GUARDIAN_ROLE();
        vm.startPrank(admin);
        vm.expectRevert(missingRole(admin, role));
        controller.pause();
        vm.expectRevert(missingRole(admin, role));
        controller.unpause();
    }

    // --- Читання сторінками ---

    function test_GetForecastsReturnsPages() public {
        for (uint32 i = 1; i <= 3; ++i) {
            submit(i * 1000);
            nextHour();
        }
        assertEq(controller.getForecasts(0, 2).length, 2);
        assertEq(controller.getForecasts(2, 10).length, 1);
        assertEq(controller.getForecasts(2, 10)[0].volatility, 3000);
        assertEq(controller.getForecasts(3, 10).length, 0);
    }

    // --- Фазинг ---

    /// @dev За будь-якого прогнозу комісія лишається в межах і змінюється не більше ніж на крок.
    function testFuzz_FeeStaysInLimits(uint32 first, uint32 second) public {
        submitAndApply(uint32(bound(first, 1, type(uint32).max)));
        uint24 before = controller.currentFee();
        nextHour();
        submitAndApply(uint32(bound(second, 1, type(uint32).max)));
        uint24 current = controller.currentFee();
        assertGe(current, 1000);
        assertLe(current, 10_000);
        assertLe(current > before ? current - before : before - current, 1000);
    }

    /// @dev Більша волатильність ніколи не дає меншої цільової комісії.
    function testFuzz_TargetFeeIsMonotonic(uint32 a, uint32 b) public view {
        if (a > b) (a, b) = (b, a);
        assertLe(controller.targetFee(a), controller.targetFee(b));
    }

    function expectWrongStatus(uint256 id, FeeController.Status status) private {
        vm.expectRevert(abi.encodeWithSelector(FeeController.WrongStatus.selector, id, status));
    }
}
