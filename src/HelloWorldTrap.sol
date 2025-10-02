// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {Trap, EventLog} from "drosera-contracts/Trap.sol";

contract HelloWorldTrap is Trap {

    function collect() external view override returns (bytes memory) {
        return abi.encode("dmitryliderov");
    }

    function shouldRespond(
        bytes[] calldata data
    ) external pure override returns (bool, bytes memory) {
        return (false, bytes(""));
    }
}
