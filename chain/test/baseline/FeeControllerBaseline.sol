// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {IFeeController} from "../../contracts/interfaces/IFeeController.sol";

/// @title Контролер комісії до оптимізації газу
/// @dev Кожне поле займає окремий слот, адреса оракула дублюється у сховищі. Лише для порівняння.
/// @notice Приймає від оракула прогноз волатильності й плавно змінює комісію пулу.
/// Оракул не задає комісію прямо: її обчислює контракт у межах, які встановив адміністратор.
contract FeeControllerBaseline is AccessControl, Pausable, IFeeController {
    /// @notice Роль сервісу, який подає прогнози.
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");
    /// @notice Роль, яка відхиляє прогнози та зупиняє їх приймання.
    bytes32 public constant GUARDIAN_ROLE = keccak256("GUARDIAN_ROLE");

    /// @notice Верхня межа комісії, яку не може перевищити й адміністратор: 2 %.
    uint24 public constant FEE_CAP = 20_000;
    /// @notice Довжина інтервалу прогнозу.
    uint64 public constant PERIOD = 1 hours;
    /// @notice Скільки часу охоронець має на відхилення прогнозу.
    uint64 public constant VETO_DELAY = 2 minutes;
    /// @notice Застосована комісія діє до кінця інтервалу прогнозу і ще стільки часу.
    uint64 public constant GRACE = 1 hours;

    enum Status {
        None,
        Pending,
        Applied,
        Rejected,
        Expired
    }

    /// @dev Займає вісім слотів.
    struct Forecast {
        uint256 periodStart;
        uint256 submittedAt;
        uint256 volatility;
        uint256 fee;
        uint256 modelId;
        uint256 status;
        address oracle;
        bytes32 inputHash; // keccak256 файлу з вхідними даними та поясненням
    }

    /// @dev Займає два слоти, крім назви.
    struct Model {
        bytes32 artifactHash; // SHA-256 файлу моделі
        bytes32 cardHash; // SHA-256 картки моделі
        string version;
    }

    struct FeeConfig {
        uint24 minFee;
        uint24 baseFee; // діє, коли свіжого прогнозу немає
        uint24 maxFee;
        uint24 maxStep; // найбільша зміна за одне застосування
        uint32 sensitivity; // приріст комісії на одиницю волатильності, мільйонні частки
    }

    /// @dev Усе, що потрібно для обчислення комісії, займає сім слотів.
    struct FeeState {
        uint256 minFee;
        uint256 baseFee;
        uint256 maxFee;
        uint256 maxStep;
        uint256 sensitivity;
        uint256 fee;
        uint256 validUntil;
    }

    FeeState private _state;
    /// @notice Модель, прогнози якої приймаються. 0 означає, що модель не зареєстровано.
    uint256 public activeModel;

    Forecast[] private _forecasts;
    Model[] private _models;
    /// @notice Номер прогнозу для години, збільшений на одиницю; 0 – прогнозу немає.
    mapping(uint64 periodStart => uint256 idPlusOne) public forecastFor;

    event ForecastSubmitted(
        uint256 indexed id,
        uint64 indexed periodStart,
        address indexed oracle,
        uint32 volatility,
        uint16 modelId,
        bytes32 inputHash
    );
    event ForecastApplied(uint256 indexed id, uint24 previousFee, uint24 newFee, uint24 targetFee);
    event ForecastRejected(uint256 indexed id, address indexed guardian, string reason);
    event ModelRegistered(uint16 indexed modelId, string version, bytes32 artifactHash, bytes32 cardHash);
    event ModelActivated(uint16 indexed modelId);
    event OracleReplaced(address indexed previous, address indexed current);
    event ConfigChanged(uint24 minFee, uint24 baseFee, uint24 maxFee, uint24 maxStep, uint32 sensitivity);

    error InvalidConfig();
    error InvalidPeriod(uint64 periodStart);
    error AlreadySubmitted(uint64 periodStart);
    error InvalidVolatility();
    error EmptyHash();
    error UnknownModel(uint16 modelId);
    error ModelNotActive(uint16 modelId, uint16 activeModel);
    error UnknownForecast(uint256 id);
    error WrongStatus(uint256 id, Status current);
    error VetoNotOver(uint256 id, uint64 availableAt);
    error NewerForecastApplied(uint256 id);
    error ZeroAddress();
    error NotOracle(address account);

    /// @param admin Адміністратор системи.
    /// @param oracle Адреса сервісу прогнозів.
    /// @param guardian Адреса охоронця.
    constructor(address admin, address oracle, address guardian, FeeConfig memory config_) {
        if (admin == address(0) || oracle == address(0) || guardian == address(0)) revert ZeroAddress();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(ORACLE_ROLE, oracle);
        _grantRole(GUARDIAN_ROLE, guardian);
        _setConfig(config_);
    }

    // --- Прогнози ---

    /// @notice Записує прогноз волатильності на годину, що починається в `periodStart`.
    /// @param periodStart Початок години, кратний 3600 секундам: поточна або наступна година.
    /// @param volatility Прогнозоване стандартне відхилення за годину, мільйонні частки.
    /// @param modelId Версія моделі, яка дала прогноз; має збігатися з чинною.
    /// @param inputHash Хеш файлу з вхідними даними моделі, що зберігається поза ланцюгом.
    /// @return id Номер прогнозу.
    function submitForecast(uint64 periodStart, uint32 volatility, uint16 modelId, bytes32 inputHash)
        external
        onlyRole(ORACLE_ROLE)
        whenNotPaused
        returns (uint256 id)
    {
        uint64 currentPeriod = uint64(block.timestamp) / PERIOD * PERIOD;
        if (periodStart != currentPeriod && periodStart != currentPeriod + PERIOD) {
            revert InvalidPeriod(periodStart);
        }
        if (forecastFor[periodStart] != 0) revert AlreadySubmitted(periodStart);
        if (volatility == 0) revert InvalidVolatility();
        if (inputHash == bytes32(0)) revert EmptyHash();
        if (modelId == 0 || modelId != activeModel) revert ModelNotActive(modelId, uint16(activeModel));

        id = _forecasts.length;
        _forecasts.push(
            Forecast({
                periodStart: periodStart,
                submittedAt: block.timestamp,
                volatility: volatility,
                fee: 0,
                modelId: modelId,
                status: uint256(Status.Pending),
                oracle: msg.sender,
                inputHash: inputHash
            })
        );
        forecastFor[periodStart] = id + 1;
        emit ForecastSubmitted(id, periodStart, msg.sender, volatility, modelId, inputHash);
    }

    /// @notice Застосовує прогноз після паузи на відхилення. Викликати може будь-хто.
    /// @dev Комісія наближається до цільової не більше ніж на `maxStep`.
    function applyForecast(uint256 id) external whenNotPaused {
        Forecast storage forecast = _requirePending(id);
        uint64 availableAt = uint64(forecast.submittedAt) + VETO_DELAY;
        if (block.timestamp < availableAt) revert VetoNotOver(id, availableAt);

        uint64 validUntil = uint64(forecast.periodStart) + PERIOD + GRACE;
        FeeState storage state = _state;
        if (validUntil <= state.validUntil) revert NewerForecastApplied(id);

        uint24 previous = _currentFee(state);
        uint24 target = _targetFee(state, uint32(forecast.volatility));
        uint24 next = _step(previous, target, uint24(state.maxStep));
        forecast.status = uint256(Status.Applied);
        forecast.fee = next;
        _state.fee = next;
        _state.validUntil = validUntil;
        emit ForecastApplied(id, previous, next, target);
    }

    /// @notice Відхиляє підозрілий прогноз, доки його не застосовано.
    /// @param reason Коротке пояснення для журналу.
    function rejectForecast(uint256 id, string calldata reason) external onlyRole(GUARDIAN_ROLE) {
        _requirePending(id).status = uint256(Status.Rejected);
        emit ForecastRejected(id, msg.sender, reason);
    }

    // --- Адміністрування ---

    /// @notice Реєструє версію моделі й робить її чинною.
    function registerModel(string calldata version, bytes32 artifactHash, bytes32 cardHash)
        external
        onlyRole(DEFAULT_ADMIN_ROLE)
        returns (uint16 modelId)
    {
        if (artifactHash == bytes32(0) || cardHash == bytes32(0)) revert EmptyHash();
        _models.push(Model(artifactHash, cardHash, version));
        modelId = uint16(_models.length);
        activeModel = modelId;
        emit ModelRegistered(modelId, version, artifactHash, cardHash);
    }

    /// @notice Повертає в роботу раніше зареєстровану модель, якщо нова виявилася гіршою.
    function activateModel(uint16 modelId) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelId == 0 || modelId > _models.length) revert UnknownModel(modelId);
        activeModel = modelId;
        emit ModelActivated(modelId);
    }

    /// @notice Замінює адресу оракула, наприклад після витоку ключа.
    function replaceOracle(address previous, address current) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (current == address(0)) revert ZeroAddress();
        if (!_revokeRole(ORACLE_ROLE, previous)) revert NotOracle(previous);
        _grantRole(ORACLE_ROLE, current);
        emit OracleReplaced(previous, current);
    }

    /// @notice Змінює параметри комісії. Чинна комісія зміниться з наступним прогнозом.
    function setConfig(FeeConfig calldata config_) external onlyRole(DEFAULT_ADMIN_ROLE) {
        _setConfig(config_);
    }

    /// @notice Зупиняє приймання та застосування прогнозів.
    function pause() external onlyRole(GUARDIAN_ROLE) {
        _pause();
    }

    /// @notice Відновлює приймання прогнозів.
    function unpause() external onlyRole(GUARDIAN_ROLE) {
        _unpause();
    }

    // --- Читання ---

    /// @inheritdoc IFeeController
    /// @dev Якщо оракул замовк, після закінчення строку повертається базова комісія.
    function currentFee() public view returns (uint24) {
        return _currentFee(_state);
    }

    /// @notice Чинні параметри комісії.
    function config() external view returns (FeeConfig memory) {
        FeeState memory s = _state;
        return FeeConfig(
            uint24(s.minFee), uint24(s.baseFee), uint24(s.maxFee), uint24(s.maxStep), uint32(s.sensitivity)
        );
    }

    /// @notice Час, до якого діє комісія за останнім застосованим прогнозом.
    function feeValidUntil() external view returns (uint64) {
        return uint64(_state.validUntil);
    }

    /// @notice Комісія, до якої веде прогноз, без обмеження кроку.
    function targetFee(uint32 volatility) external view returns (uint24) {
        return _targetFee(_state, volatility);
    }

    /// @notice Стан прогнозу. Незастосований вчасно прогноз вважається простроченим.
    function statusOf(uint256 id) external view returns (Status) {
        if (id >= _forecasts.length) return Status.None;
        return _status(_forecasts[id]);
    }

    /// @notice Кількість прогнозів.
    function forecastCount() external view returns (uint256) {
        return _forecasts.length;
    }

    /// @notice Повертає не більше `limit` прогнозів, починаючи з `offset`.
    function getForecasts(uint256 offset, uint256 limit) external view returns (Forecast[] memory page) {
        uint256 total = _forecasts.length;
        if (offset >= total) return new Forecast[](0);
        uint256 size = limit < total - offset ? limit : total - offset;
        page = new Forecast[](size);
        for (uint256 i = 0; i < size; ++i) {
            Forecast storage forecast = _forecasts[offset + i];
            page[i] = forecast;
            page[i].status = uint256(_status(forecast));
        }
    }

    /// @notice Дані зареєстрованої моделі. Нумерація починається з 1.
    function getModel(uint16 modelId) external view returns (Model memory) {
        if (modelId == 0 || modelId > _models.length) revert UnknownModel(modelId);
        return _models[modelId - 1];
    }

    // --- Внутрішні функції ---

    function _status(Forecast storage forecast) private view returns (Status) {
        Status stored = Status(forecast.status);
        if (stored == Status.Pending && block.timestamp >= forecast.periodStart + PERIOD) {
            return Status.Expired;
        }
        return stored;
    }

    function _requirePending(uint256 id) private view returns (Forecast storage forecast) {
        if (id >= _forecasts.length) revert UnknownForecast(id);
        forecast = _forecasts[id];
        Status current = _status(forecast);
        if (current != Status.Pending) revert WrongStatus(id, current);
    }

    function _setConfig(FeeConfig memory c) private {
        if (
            c.minFee > c.baseFee || c.baseFee > c.maxFee || c.maxFee > FEE_CAP || c.maxStep == 0
        ) revert InvalidConfig();
        FeeState storage state = _state;
        state.minFee = c.minFee;
        state.baseFee = c.baseFee;
        state.maxFee = c.maxFee;
        state.maxStep = c.maxStep;
        state.sensitivity = c.sensitivity;
        emit ConfigChanged(c.minFee, c.baseFee, c.maxFee, c.maxStep, c.sensitivity);
    }

    function _currentFee(FeeState storage state) private view returns (uint24) {
        if (block.timestamp >= state.validUntil) return uint24(state.baseFee);
        // Адміністратор міг звузити межі вже після застосування.
        return _clamp(uint24(state.fee), uint24(state.minFee), uint24(state.maxFee));
    }

    function _targetFee(FeeState storage state, uint32 volatility) private view returns (uint24) {
        uint256 raw = state.minFee + uint256(volatility) * state.sensitivity / 1e6;
        return raw > state.maxFee ? uint24(state.maxFee) : uint24(raw);
    }

    function _step(uint24 from, uint24 to, uint24 maxStep) private pure returns (uint24) {
        if (to > from) return to - from > maxStep ? from + maxStep : to;
        return from - to > maxStep ? from - maxStep : to;
    }

    function _clamp(uint24 value, uint24 low, uint24 high) private pure returns (uint24) {
        if (value < low) return low;
        return value > high ? high : value;
    }
}
