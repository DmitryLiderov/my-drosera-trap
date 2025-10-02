// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * Минимальный приёмник для Cadet-трапа.
 * Событие удобно смотреть в обозревателе и дашборде.
 */
contract CadetResponse {
    event DiscordSubmitted(string discord, address sender);

    function respondWithDiscordName(string calldata discord) external {
        emit DiscordSubmitted(discord, msg.sender);
    }
}
