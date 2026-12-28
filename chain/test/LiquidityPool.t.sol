// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {ReentrancyGuardTransient} from "@openzeppelin/contracts/utils/ReentrancyGuardTransient.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IFeeController} from "../contracts/interfaces/IFeeController.sol";
import {FeeController} from "../contracts/FeeController.sol";
import {LiquidityPool} from "../contracts/LiquidityPool.sol";
import {HookToken} from "./mocks/HookToken.sol";
import {Base} from "./Base.sol";

contract LiquidityPoolTest is Base {
    // --- Розгортання ---

    function test_RevertWhen_ConstructorArgumentsAreWrong() public {
        vm.expectRevert(LiquidityPool.IdenticalTokens.selector);
        new LiquidityPool(eth, eth, controller, admin, guardian);
        IERC20 zero = IERC20(address(0));
        vm.expectRevert(LiquidityPool.ZeroAddress.selector);
        new LiquidityPool(zero, usd, controller, admin, guardian);
        vm.expectRevert(LiquidityPool.ZeroAddress.selector);
        new LiquidityPool(eth, zero, controller, admin, guardian);
        vm.expectRevert(LiquidityPool.ZeroAddress.selector);
        new LiquidityPool(eth, usd, controller, address(0), guardian);
        vm.expectRevert(LiquidityPool.ZeroAddress.selector);
        new LiquidityPool(eth, usd, controller, admin, address(0));
        vm.expectRevert(LiquidityPool.ZeroAddress.selector);
        new LiquidityPool(eth, usd, IFeeController(address(0)), admin, guardian);
    }

    // --- Додавання ліквідності ---

    function test_FirstDepositLocksMinimumShares() public {
        uint256 expected = 4472135954999579392818 - 1000; // sqrt(100e18 · 200000e18) - 1000
        vm.expectEmit(address(pool));
        emit LiquidityPool.LiquidityAdded(provider, 100 ether, 200_000 ether, expected);
        uint256 shares = addLiquidity();
        assertEq(shares, expected);
        assertEq(pool.balanceOf(provider), expected);
        assertEq(pool.balanceOf(address(0xdEaD)), 1000);
        (uint256 r0, uint256 r1) = pool.getReserves();
        assertEq(r0, 100 ether);
        assertEq(r1, 200_000 ether);
    }

    function test_SecondDepositKeepsRatioAndTakesOnlyNeeded() public {
        addLiquidity();
        vm.prank(trader);
        (, uint256 a0, uint256 a1) = pool.addLiquidity(10 ether, 1_000_000 ether, 0, deadline);
        assertApproxEqAbs(a0, 10 ether, 1000);
        assertApproxEqAbs(a1, 20_000 ether, 1e6);
        assertEq(usd.balanceOf(trader), 2_000_000 ether - a1); // надлишок не списано
    }

    function test_RevertWhen_FirstDepositIsTooSmall() public {
        vm.expectRevert(LiquidityPool.InsufficientLiquidity.selector);
        vm.prank(provider);
        pool.addLiquidity(1000, 1000, 0, deadline);
    }

    function test_RevertWhen_DepositGivesNoShares() public {
        addLiquidity();
        vm.expectRevert(LiquidityPool.InsufficientLiquidity.selector);
        vm.prank(provider);
        pool.addLiquidity(1 ether, 1, 0, deadline);
    }

    function test_RevertWhen_DepositIsZero() public {
        vm.startPrank(provider);
        vm.expectRevert(LiquidityPool.ZeroAmount.selector);
        pool.addLiquidity(0, 1 ether, 0, deadline);
        vm.expectRevert(LiquidityPool.ZeroAmount.selector);
        pool.addLiquidity(1 ether, 0, 0, deadline);
    }

    function test_RevertWhen_DepositGivesFewerSharesThanMinimum() public {
        vm.expectRevert(LiquidityPool.SlippageExceeded.selector);
        vm.prank(provider);
        pool.addLiquidity(100 ether, 200_000 ether, 5000 ether, deadline);
    }

    function test_RevertWhen_ReserveOverflows() public {
        uint256 tooMuch = uint256(type(uint112).max) + 1;
        vm.startPrank(admin);
        eth.mint(provider, tooMuch);
        usd.mint(provider, tooMuch);
        vm.stopPrank();
        vm.startPrank(provider);
        vm.expectRevert(LiquidityPool.ReserveOverflow.selector);
        pool.addLiquidity(tooMuch, 1 ether, 0, deadline);
        vm.expectRevert(LiquidityPool.ReserveOverflow.selector);
        pool.addLiquidity(1 ether, tooMuch, 0, deadline);
    }

    // --- Виведення ---

    function test_RemoveReturnsBothTokens() public {
        uint256 shares = addLiquidity();
        vm.prank(provider);
        (uint256 a0, uint256 a1) = pool.removeLiquidity(shares / 2, 0, 0, deadline);
        assertApproxEqRel(a0, 50 ether, 1e12);
        assertApproxEqRel(a1, 100_000 ether, 1e12);
        assertEq(pool.balanceOf(provider), shares - shares / 2);
    }

    function test_ProviderEarnsFees() public {
        uint256 shares = addLiquidity();
        vm.startPrank(trader);
        uint256 bought = pool.swap(address(usd), 20_000 ether, 0, ANY_FEE, deadline);
        pool.swap(address(eth), bought, 0, ANY_FEE, deadline);
        vm.stopPrank();
        vm.prank(provider);
        (uint256 a0, uint256 a1) = pool.removeLiquidity(shares, 0, 0, deadline);
        assertGt(a0 * a1, 100 ether * 200_000 ether);
    }

    function test_RemoveWorksDuringPause() public {
        uint256 shares = addLiquidity();
        vm.prank(guardian);
        pool.pause();
        vm.prank(provider);
        pool.removeLiquidity(shares, 0, 0, deadline);
        assertEq(pool.balanceOf(provider), 0);
    }

    function test_RevertWhen_RemovingMoreThanOwned() public {
        uint256 shares = addLiquidity();
        vm.expectRevert(
            abi.encodeWithSignature("ERC20InsufficientBalance(address,uint256,uint256)", stranger, 0, shares)
        );
        vm.prank(stranger);
        pool.removeLiquidity(shares, 0, 0, deadline);
    }

    function test_RevertWhen_RemovalIsZeroOrBelowMinimum() public {
        uint256 shares = addLiquidity();
        vm.startPrank(provider);
        vm.expectRevert(LiquidityPool.ZeroAmount.selector);
        pool.removeLiquidity(0, 0, 0, deadline);
        vm.expectRevert(LiquidityPool.SlippageExceeded.selector);
        pool.removeLiquidity(shares, 101 ether, 0, deadline);
        vm.expectRevert(LiquidityPool.SlippageExceeded.selector);
        pool.removeLiquidity(shares, 0, 200_001 ether, deadline);
    }

    // --- Обмін ---

    function test_SwapFollowsFormulaInBothDirections() public {
        addLiquidity();
        // 200000 · 1·0,997 / (100 + 0,997)
        uint256 expected = uint256(200_000 ether) * 997_000 / (100 * 1_000_000 + 997_000);
        vm.expectEmit(address(pool));
        emit LiquidityPool.Swapped(trader, address(eth), 1 ether, expected, 3000);
        vm.prank(trader);
        assertEq(pool.swap(address(eth), 1 ether, 0, 3000, deadline), expected);
        assertEq(usd.balanceOf(trader), 2_000_000 ether + expected);

        vm.prank(trader);
        uint256 back = pool.swap(address(usd), expected, 0, 3000, deadline);
        assertLt(back, 1 ether); // дві комісії
        assertGt(back, 0.99 ether);
    }

    function test_SwapUsesFeeFromController() public {
        addLiquidity();
        (uint256 cheap,) = pool.quote(address(eth), 1 ether);
        submitAndApply(30_000);
        (uint256 expensive, uint24 fee) = pool.quote(address(eth), 1 ether);
        assertEq(fee, 4000);
        assertLt(expensive, cheap);
    }

    function test_RevertWhen_FeeRoseAboveTraderLimit() public {
        addLiquidity();
        submitAndApply(30_000);
        vm.expectRevert(abi.encodeWithSelector(LiquidityPool.FeeTooHigh.selector, 4000, 3000));
        vm.prank(trader);
        pool.swap(address(eth), 1 ether, 0, 3000, deadline);
    }

    function test_RevertWhen_OutputIsBelowMinimum() public {
        addLiquidity();
        (uint256 quoted,) = pool.quote(address(eth), 1 ether);
        // Інший трейдер устигає раніше й погіршує ціну.
        vm.startPrank(trader);
        pool.swap(address(eth), 5 ether, 0, ANY_FEE, deadline);
        vm.expectRevert(LiquidityPool.SlippageExceeded.selector);
        pool.swap(address(eth), 1 ether, quoted, ANY_FEE, deadline);
    }

    function test_RevertWhen_DeadlinePassed() public {
        uint256 shares = addLiquidity();
        uint256 past = block.timestamp - 1;
        vm.expectRevert(LiquidityPool.DeadlinePassed.selector);
        pool.swap(address(eth), 1 ether, 0, ANY_FEE, past);
        vm.expectRevert(LiquidityPool.DeadlinePassed.selector);
        pool.addLiquidity(1 ether, 1 ether, 0, past);
        vm.expectRevert(LiquidityPool.DeadlinePassed.selector);
        pool.removeLiquidity(shares, 0, 0, past);
    }

    function test_RevertWhen_SwapInputIsWrong() public {
        vm.expectRevert(LiquidityPool.InsufficientLiquidity.selector);
        pool.swap(address(eth), 1 ether, 0, ANY_FEE, deadline); // порожній пул
        addLiquidity();
        vm.expectRevert(LiquidityPool.ZeroAmount.selector);
        pool.swap(address(eth), 0, 0, ANY_FEE, deadline);
        vm.expectRevert(abi.encodeWithSelector(LiquidityPool.UnknownToken.selector, stranger));
        pool.swap(stranger, 1 ether, 0, ANY_FEE, deadline);
        vm.expectRevert(LiquidityPool.InsufficientLiquidity.selector);
        pool.swap(address(usd), 1, 0, ANY_FEE, deadline); // вихід округлюється до нуля
    }

    function test_RevertWhen_SwapIsNotApproved() public {
        addLiquidity();
        vm.prank(admin);
        eth.mint(stranger, 1 ether);
        vm.expectRevert(
            abi.encodeWithSignature("ERC20InsufficientAllowance(address,uint256,uint256)", address(pool), 0, 1 ether)
        );
        vm.prank(stranger);
        pool.swap(address(eth), 1 ether, 0, ANY_FEE, deadline);
    }

    // --- Захист ---

    function test_DonationDoesNotChangePrice() public {
        addLiquidity();
        (uint256 before,) = pool.quote(address(eth), 1 ether);
        vm.prank(trader);
        usd.transfer(address(pool), 50_000 ether);
        (uint256 afterDonation,) = pool.quote(address(eth), 1 ether);
        assertEq(afterDonation, before);
    }

    function test_RevertWhen_TokenReentersPool() public {
        HookToken hook = new HookToken();
        LiquidityPool target = new LiquidityPool(hook, usd, controller, admin, guardian);
        Reentrant attacker = new Reentrant(target, hook);
        hook.mint(address(attacker), 100 ether);
        hook.mint(provider, 100 ether);
        vm.startPrank(provider);
        hook.approve(address(target), type(uint256).max);
        usd.approve(address(target), type(uint256).max);
        target.addLiquidity(100 ether, 100 ether, 0, deadline);
        vm.stopPrank();
        vm.expectRevert(ReentrancyGuardTransient.ReentrancyGuardReentrantCall.selector);
        attacker.attack();
    }

    function test_PauseStopsSwapsAndDeposits() public {
        addLiquidity();
        vm.prank(guardian);
        pool.pause();
        vm.expectRevert(Pausable.EnforcedPause.selector);
        pool.swap(address(eth), 1 ether, 0, ANY_FEE, deadline);
        vm.expectRevert(Pausable.EnforcedPause.selector);
        pool.addLiquidity(1 ether, 1 ether, 0, deadline);
        vm.prank(guardian);
        pool.unpause();
        vm.prank(trader);
        pool.swap(address(eth), 1 ether, 0, ANY_FEE, deadline);
    }

    function test_RevertWhen_StrangerManagesPool() public {
        bytes32 guardianRole = pool.GUARDIAN_ROLE();
        bytes32 adminRole = pool.DEFAULT_ADMIN_ROLE();
        vm.startPrank(stranger);
        vm.expectRevert(missingRole(stranger, guardianRole));
        pool.pause();
        vm.expectRevert(missingRole(stranger, guardianRole));
        pool.unpause();
        vm.expectRevert(missingRole(stranger, adminRole));
        pool.setFeeController(controller);
    }

    function test_AdminReplacesController() public {
        FeeController.FeeConfig memory c = defaultConfig();
        c.baseFee = 5000;
        FeeController other = new FeeController(admin, oracle, guardian, c);
        vm.expectEmit(address(pool));
        emit LiquidityPool.FeeControllerChanged(address(other));
        vm.prank(admin);
        pool.setFeeController(other);
        addLiquidity();
        (, uint24 fee) = pool.quote(address(eth), 1 ether);
        assertEq(fee, 5000);
    }

    // --- Токен ---

    function test_OnlyMinterMints() public {
        vm.expectRevert(missingRole(stranger, eth.MINTER_ROLE()));
        vm.prank(stranger);
        eth.mint(stranger, 1);
    }

    // --- Фазинг ---

    /// @dev Добуток запасів після обміну не зменшується, а вихід не вичерпує запас.
    function testFuzz_SwapNeverDecreasesProduct(uint256 amount, bool sellEth) public {
        addLiquidity();
        amount = bound(amount, 1e9, 1000 ether);
        (uint256 r0, uint256 r1) = pool.getReserves();
        vm.prank(trader);
        pool.swap(sellEth ? address(eth) : address(usd), amount, 0, ANY_FEE, deadline);
        (uint256 n0, uint256 n1) = pool.getReserves();
        assertGe(n0 * n1, r0 * r1);
        assertGt(n0, 0);
        assertGt(n1, 0);
    }

    /// @dev Внести й одразу вивести ліквідність не може бути вигідно.
    function testFuzz_DepositAndWithdrawIsNotProfitable(uint256 amount) public {
        addLiquidity();
        amount = bound(amount, 1e6, 900 ether);
        vm.startPrank(trader);
        (uint256 shares, uint256 in0, uint256 in1) = pool.addLiquidity(amount, 2_000_000 ether, 0, deadline);
        (uint256 out0, uint256 out1) = pool.removeLiquidity(shares, 0, 0, deadline);
        assertLe(out0, in0);
        assertLe(out1, in1);
    }
}

/// @dev Під час отримання повідомлення від токена знову викликає обмін.
contract Reentrant {
    LiquidityPool private immutable pool;
    HookToken private immutable token;

    constructor(LiquidityPool pool_, HookToken token_) {
        (pool, token) = (pool_, token_);
        token_.approve(address(pool_), type(uint256).max);
    }

    function attack() external {
        pool.swap(address(token), 1 ether, 0, 1_000_000, type(uint256).max);
    }

    function onTokenMoved() external {
        pool.swap(address(token), 1 ether, 0, 1_000_000, type(uint256).max);
    }
}
