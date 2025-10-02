#!/usr/bin/env python3
import re, pathlib, sys

trap_path = pathlib.Path("node_modules/drosera-contracts/src/Trap.sol")
if not trap_path.exists():
    print("❌ Не найден node_modules/drosera-contracts/src/Trap.sol — поставь зависимость (npm i -D drosera-contracts)", file=sys.stderr)
    sys.exit(1)

text = trap_path.read_text(encoding="utf-8")

def find_sig(name):
    # находим строку с нужной функцией до ';'
    pat = re.compile(rf'\bfunction\s+{name}\s*\([^\)]*\)\s*[^\;]*;', re.S)
    m = pat.search(text)
    if not m:
        print(f"❌ Не нашёл сигнатуру {name}(...) в {trap_path}", file=sys.stderr)
        sys.exit(1)
    sig = m.group(0).strip()
    return sig

sig_name         = find_sig("name")
sig_eventFilter  = find_sig("eventFilter")
sig_shouldResp   = find_sig("shouldRespond")
sig_collect      = find_sig("collect")

def header_to_body(sig, body_lines):
    header = sig.rstrip(';').strip()
    body = "{\n" + "\n".join("        " + l for l in body_lines) + "\n    }"
    return f"    {header} {body}\n"

# разберём возвращаемые типы eventFilter, чтобы правильно вернуть значение
returns = re.search(r"returns\s*\((.*?)\)", sig_eventFilter, re.S)
eventfilter_named_ret = False
if returns:
    if re.search(r"\bEventFilter\s+memory\s+\w+\b", returns.group(1)):
        eventfilter_named_ret = True

# определим, pure ли shouldRespond (если pure — нельзя читать block.number)
is_should_pure = bool(re.search(r"\bpure\b", sig_shouldResp))

name_impl = header_to_body(sig_name, [
    'return "Cadet Hello (discord)";'
])

if eventfilter_named_ret:
    ev_impl = header_to_body(sig_eventFilter, [
        "// пустой фильтр — запуск по cooldown / выборке блоков",
        "return filter;"
    ])
else:
    ev_impl = header_to_body(sig_eventFilter, [
        "// пустой фильтр — запуск по cooldown / выборке блоков",
        "EventFilter memory filter;",
        "return filter;"
    ])

if is_should_pure:
    # pure: без доступа к окружению — делаем детерминированный ответ (не постоянно true)
    should_impl = header_to_body(sig_shouldResp, [
        'return (uint256(keccak256("cadet")) % 8) == 0;'
    ])
else:
    # view: можно смотреть block.number
    should_impl = header_to_body(sig_shouldResp, [
        "return (block.number % 8) == 0;"
    ])

collect_impl = header_to_body(sig_collect, [
    'return abi.encode("dmitryliderov");'
])

out = f"""// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

// импорт идёт через remapping: drosera-contracts/ -> node_modules/drosera-contracts/src/
import {{Trap, EventFilter, EventLog, EventFilterLib}} from "drosera-contracts/Trap.sol";

contract HelloWorldTrap is Trap {{
    using EventFilterLib for EventFilter;

{name_impl}
{ev_impl}
{should_impl}
{collect_impl}
}}
"""

path_out = pathlib.Path("src/HelloWorldTrap.sol")
path_out.write_text(out, encoding="utf-8")
print(f"✅ Сгенерирован {path_out}")
