// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import {ERC20} from "@openzeppelin/contracts/token/ERC20/ERC20.sol";

/// @dev Токен, який під час переказу повідомляє власника коштів, як це робить ERC-777.
/// Через таке повідомлення зловмисник намагається повторно ввійти в пул.
contract HookToken is ERC20 {
    constructor() ERC20("Hook", "HOOK") {}

    function mint(address to, uint256 amount) external {
        _mint(to, amount);
    }

    function _update(address from, address to, uint256 value) internal override {
        super._update(from, to, value);
        if (from == address(0)) return; // випуск токенів
        if (from.code.length > 0) _notify(from);
        if (to.code.length > 0) _notify(to);
    }

    function _notify(address account) private {
        (bool ok, bytes memory data) = account.call(abi.encodeWithSignature("onTokenMoved()"));
        // Контракти без обробника ігноруються, помилка обробника повертається.
        if (!ok && data.length > 0) {
            assembly {
                revert(add(data, 32), mload(data))
            }
        }
    }
}
