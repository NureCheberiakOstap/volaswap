// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuardTransient} from "@openzeppelin/contracts/utils/ReentrancyGuardTransient.sol";
import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {IFeeController} from "./interfaces/IFeeController.sol";

/// @title Пул ліквідності зі сталим добутком і керованою комісією
/// @notice Ціна визначається запасами: x · y = k. Уся комісія лишається в пулі й належить постачальникам.
/// Контракт сам є токеном частки (LP) постачальника.
contract LiquidityPool is ERC20, AccessControl, Pausable, ReentrancyGuardTransient {
    using SafeERC20 for IERC20;

    /// @notice Роль, яка зупиняє обміни.
    bytes32 public constant GUARDIAN_ROLE = keccak256("GUARDIAN_ROLE");
    /// @notice Частки, які блокуються назавжди, щоб перший постачальник не міг спотворити їхню ціну.
    uint256 public constant MINIMUM_SHARES = 1000;
    uint256 private constant FEE_UNIT = 1_000_000;
    address private constant LOCKED = address(0xdEaD);

    IERC20 public immutable token0;
    IERC20 public immutable token1;

    /// @notice Контракт, у якого пул перед кожним обміном питає комісію.
    IFeeController public feeController;

    uint112 private _reserve0;
    uint112 private _reserve1;

    event LiquidityAdded(address indexed provider, uint256 amount0, uint256 amount1, uint256 shares);
    event LiquidityRemoved(address indexed provider, uint256 amount0, uint256 amount1, uint256 shares);
    event Swapped(
        address indexed trader, address indexed tokenIn, uint256 amountIn, uint256 amountOut, uint24 fee
    );
    event FeeControllerChanged(address indexed controller);

    error DeadlinePassed();
    error UnknownToken(address token);
    error ZeroAmount();
    error SlippageExceeded();
    error FeeTooHigh(uint24 fee, uint24 maxFee);
    error InsufficientLiquidity();
    error ReserveOverflow();
    error IdenticalTokens();
    error ZeroAddress();

    modifier before(uint256 deadline) {
        if (block.timestamp > deadline) revert DeadlinePassed();
        _;
    }

    /// @param admin Адміністратор, який може замінити контролер комісії.
    /// @param guardian Адреса, яка може зупинити обміни.
    constructor(IERC20 token0_, IERC20 token1_, IFeeController controller, address admin, address guardian)
        ERC20("VolaSwap LP", "VLP")
    {
        if (address(token0_) == address(token1_)) revert IdenticalTokens();
        if (
            address(token0_) == address(0) || address(token1_) == address(0) || admin == address(0)
                || guardian == address(0)
        ) revert ZeroAddress();
        token0 = token0_;
        token1 = token1_;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(GUARDIAN_ROLE, guardian);
        _setFeeController(controller);
    }

    // --- Ліквідність ---

    /// @notice Додає ліквідність у поточній пропорції запасів і випускає частки.
    /// @param max0 Найбільша кількість token0, яку готовий внести постачальник.
    /// @param max1 Найбільша кількість token1.
    /// @param minShares Найменша прийнятна кількість часток.
    /// @param deadline Час, після якого транзакція недійсна.
    function addLiquidity(uint256 max0, uint256 max1, uint256 minShares, uint256 deadline)
        external
        nonReentrant
        whenNotPaused
        before(deadline)
        returns (uint256 shares, uint256 amount0, uint256 amount1)
    {
        if (max0 == 0 || max1 == 0) revert ZeroAmount();
        (uint256 reserve0, uint256 reserve1) = (_reserve0, _reserve1);
        uint256 supply = totalSupply();
        if (supply == 0) {
            (amount0, amount1) = (max0, max1);
            shares = Math.sqrt(amount0 * amount1);
            if (shares <= MINIMUM_SHARES) revert InsufficientLiquidity();
            shares -= MINIMUM_SHARES;
            _mint(LOCKED, MINIMUM_SHARES);
        } else {
            shares = Math.min(Math.mulDiv(max0, supply, reserve0), Math.mulDiv(max1, supply, reserve1));
            if (shares == 0) revert InsufficientLiquidity();
            // Округлення на користь пулу.
            amount0 = Math.mulDiv(shares, reserve0, supply, Math.Rounding.Ceil);
            amount1 = Math.mulDiv(shares, reserve1, supply, Math.Rounding.Ceil);
        }
        if (shares < minShares) revert SlippageExceeded();

        _setReserves(reserve0 + amount0, reserve1 + amount1);
        _mint(msg.sender, shares);
        emit LiquidityAdded(msg.sender, amount0, amount1, shares);
        token0.safeTransferFrom(msg.sender, address(this), amount0);
        token1.safeTransferFrom(msg.sender, address(this), amount1);
    }

    /// @notice Спалює частки й повертає обидва токени разом із накопиченою комісією.
    /// @dev Працює і під час паузи: зупинка не може утримувати чужі кошти.
    function removeLiquidity(uint256 shares, uint256 min0, uint256 min1, uint256 deadline)
        external
        nonReentrant
        before(deadline)
        returns (uint256 amount0, uint256 amount1)
    {
        if (shares == 0) revert ZeroAmount();
        (uint256 reserve0, uint256 reserve1) = (_reserve0, _reserve1);
        uint256 supply = totalSupply();
        _burn(msg.sender, shares);
        amount0 = Math.mulDiv(shares, reserve0, supply);
        amount1 = Math.mulDiv(shares, reserve1, supply);
        if (amount0 < min0 || amount1 < min1) revert SlippageExceeded();

        _setReserves(reserve0 - amount0, reserve1 - amount1);
        emit LiquidityRemoved(msg.sender, amount0, amount1, shares);
        token0.safeTransfer(msg.sender, amount0);
        token1.safeTransfer(msg.sender, amount1);
    }

    // --- Обмін ---

    /// @notice Обмінює точну кількість `tokenIn` на другий токен.
    /// @param minAmountOut Найменша прийнятна кількість на виході.
    /// @param maxFee Найбільша прийнятна комісія: захищає від її зміни перед обміном.
    function swap(address tokenIn, uint256 amountIn, uint256 minAmountOut, uint24 maxFee, uint256 deadline)
        external
        nonReentrant
        whenNotPaused
        before(deadline)
        returns (uint256 amountOut)
    {
        uint24 fee;
        (amountOut, fee) = quote(tokenIn, amountIn);
        if (fee > maxFee) revert FeeTooHigh(fee, maxFee);
        if (amountOut < minAmountOut) revert SlippageExceeded();
        if (amountOut == 0) revert InsufficientLiquidity();

        bool zeroForOne = tokenIn == address(token0);
        (uint256 reserve0, uint256 reserve1) = (_reserve0, _reserve1);
        if (zeroForOne) _setReserves(reserve0 + amountIn, reserve1 - amountOut);
        else _setReserves(reserve0 - amountOut, reserve1 + amountIn);
        emit Swapped(msg.sender, tokenIn, amountIn, amountOut, fee);
        IERC20(tokenIn).safeTransferFrom(msg.sender, address(this), amountIn);
        (zeroForOne ? token1 : token0).safeTransfer(msg.sender, amountOut);
    }

    // --- Адміністрування ---

    /// @notice Замінює контролер комісії.
    function setFeeController(IFeeController controller) external onlyRole(DEFAULT_ADMIN_ROLE) {
        _setFeeController(controller);
    }

    /// @notice Зупиняє обміни та додавання ліквідності. Виведення лишається доступним.
    function pause() external onlyRole(GUARDIAN_ROLE) {
        _pause();
    }

    /// @notice Відновлює роботу.
    function unpause() external onlyRole(GUARDIAN_ROLE) {
        _unpause();
    }

    // --- Читання ---

    /// @notice Скільки токенів дасть обмін і яка буде комісія.
    function quote(address tokenIn, uint256 amountIn) public view returns (uint256 amountOut, uint24 fee) {
        if (amountIn == 0) revert ZeroAmount();
        (uint256 reserveIn, uint256 reserveOut) = (_reserve0, _reserve1);
        if (tokenIn == address(token1)) (reserveIn, reserveOut) = (reserveOut, reserveIn);
        else if (tokenIn != address(token0)) revert UnknownToken(tokenIn);
        if (reserveIn == 0) revert InsufficientLiquidity();

        fee = feeController.currentFee();
        uint256 effectiveIn = amountIn * (FEE_UNIT - fee);
        amountOut = Math.mulDiv(reserveOut, effectiveIn, reserveIn * FEE_UNIT + effectiveIn);
    }

    /// @notice Поточні запаси.
    function getReserves() external view returns (uint256 reserve0, uint256 reserve1) {
        return (_reserve0, _reserve1);
    }

    // --- Внутрішні функції ---

    function _setReserves(uint256 reserve0, uint256 reserve1) private {
        if (reserve0 > type(uint112).max || reserve1 > type(uint112).max) revert ReserveOverflow();
        _reserve0 = uint112(reserve0);
        _reserve1 = uint112(reserve1);
    }

    function _setFeeController(IFeeController controller) private {
        if (address(controller) == address(0)) revert ZeroAddress();
        feeController = controller;
        emit FeeControllerChanged(address(controller));
    }
}
