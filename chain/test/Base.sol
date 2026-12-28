// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {Test} from "forge-std/Test.sol";
import {FeeController} from "../contracts/FeeController.sol";
import {LiquidityPool} from "../contracts/LiquidityPool.sol";
import {MarketToken} from "../contracts/MarketToken.sol";

/// @dev Спільна підготовка: контракти, ролі, токени учасників і зареєстрована модель.
abstract contract Base is Test {
    MarketToken internal eth;
    MarketToken internal usd;
    FeeController internal controller;
    LiquidityPool internal pool;

    address internal admin = makeAddr("admin");
    address internal oracle = makeAddr("oracle");
    address internal guardian = makeAddr("guardian");
    address internal provider = makeAddr("provider");
    address internal trader = makeAddr("trader");
    address internal stranger = makeAddr("stranger");

    uint64 internal constant START = 1_767_225_600; // початок години
    bytes32 internal constant HASH = keccak256("report");
    uint16 internal constant MODEL = 1;
    uint24 internal constant ANY_FEE = 1_000_000;
    uint256 internal deadline;

    function setUp() public virtual {
        vm.warp(START);
        deadline = START + 365 days;
        eth = new MarketToken("Test Ether", "tETH", admin);
        usd = new MarketToken("Test Dollar", "tUSD", admin);
        controller = new FeeController(admin, oracle, guardian, defaultConfig());
        pool = new LiquidityPool(eth, usd, controller, admin, guardian);

        vm.startPrank(admin);
        controller.registerModel("model-1", HASH, HASH);
        eth.mint(provider, 1000 ether);
        usd.mint(provider, 2_000_000 ether);
        eth.mint(trader, 1000 ether);
        usd.mint(trader, 2_000_000 ether);
        vm.stopPrank();
        approveAll(provider);
        approveAll(trader);
    }

    function defaultConfig() internal pure returns (FeeController.FeeConfig memory) {
        return FeeController.FeeConfig({
            minFee: 1000, baseFee: 3000, maxFee: 10_000, maxStep: 1000, sensitivity: 400_000
        });
    }

    function approveAll(address user) internal {
        vm.startPrank(user);
        eth.approve(address(pool), type(uint256).max);
        usd.approve(address(pool), type(uint256).max);
        vm.stopPrank();
    }

    function addLiquidity() internal returns (uint256 shares) {
        vm.prank(provider);
        (shares,,) = pool.addLiquidity(100 ether, 200_000 ether, 0, deadline);
    }

    function hour() internal view returns (uint64) {
        return uint64(vm.getBlockTimestamp()) / 1 hours * 1 hours;
    }

    function submit(uint32 volatility) internal returns (uint256 id) {
        uint64 period = hour();
        vm.prank(oracle);
        id = controller.submitForecast(period, volatility, MODEL, HASH);
    }

    function submitAndApply(uint32 volatility) internal returns (uint256 id) {
        id = submit(volatility);
        skip(controller.VETO_DELAY());
        controller.applyForecast(id);
    }

    function nextHour() internal {
        vm.warp(hour() + 1 hours);
    }

    function missingRole(address account, bytes32 role) internal pure returns (bytes memory) {
        return abi.encodeWithSignature("AccessControlUnauthorizedAccount(address,bytes32)", account, role);
    }
}
