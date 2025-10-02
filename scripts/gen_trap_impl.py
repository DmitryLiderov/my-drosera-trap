#!/usr/bin/env python3
import os, re, sys, pathlib

root = pathlib.Path("node_modules") / "drosera-contracts"
if not root.exists():
    print("❌ Нет node_modules/drosera-contracts. Сначала: npm i -D drosera-contracts", file=sys.stderr)
    sys.exit(1)

# 1) найдём настоящий Trap.sol
candidates = []
for p, _, files in os.walk(root):
    for f in files:
        if f == "Trap.sol":
            path = pathlib.Path(p) / f
            try:
                txt = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if re.search(r"\bcontract\s+Trap\b", txt):
                candidates.append((path, txt))

if not candidates:
    print("❌ Не найден Trap.sol c 'contract Trap' внутри.", file=sys.stderr)
    sys.exit(1)

# возьмём первый осмысленный
trap_path, text = candidates[0]

# 2) вырежем тело контракта Trap (от 'contract Trap' до соответствующей '}')
m = re.search(r"\bcontract\s+Trap\b[^{]*\{", text)
if not m:
    print(f"❌ В {trap_path} не нашёл начало тела контракта Trap", file=sys.stderr)
    sys.exit(1)

start = m.end()  # позиция после '{'
depth = 1
i = start
while i < len(text) and depth > 0:
    if text[i] == "{":
        depth += 1
    elif text[i] == "}":
        depth -= 1
    i += 1

if depth != 0:
    print(f"❌ Не смог сбалансировать скобки в {trap_path}", file=sys.stderr)
    sys.exit(1)

body = text[start-1:i]  # включая первую '{' и завершающую '}'

# 3) вытащим абстрактные функции (завершаются ';')
#    Пример: function eventFilter() external view virtual returns (EventFilter memory filter);
func_re = re.compile(r"\bfunction\s+(\w+)\s*\([^)]*\)\s*(?:public|external)?[^{;]*;", re.S)
funcs = func_re.findall(body)
func_sigs = {name: s.group(0).strip() for s in (re.finditer(func_re, body)) for name in [s.group(1)]}

needed = ["eventFilter", "shouldRespond", "collect"]
missing = [n for n in needed if n not in func_sigs]
if missing:
    # fallback: определим по типам returns
    # выберем:
    # - EventFilter memory -> eventFilter
    # - returns (bool) и принимает EventLog -> shouldRespond
    # - returns (bytes memory) -> collect
    def ret(sig):
        m = re.search(r"returns\s*\(([^)]*)\)", sig)
        return m.group(1) if m else ""
    def args(sig):
        m = re.search(r"\(\s*([^)]*)\)", sig)
        return m.group(1) if m else ""

    for name, sig in list(func_sigs.items()):
        R = ret(sig)
        A = args(sig)
        if "EventFilter" in R and "eventFilter" not in func_sigs:
            func_sigs["eventFilter"] = sig
        elif "bool" in R and "EventLog" in A and "shouldRespond" not in func_sigs:
            func_sigs["shouldRespond"] = sig
        elif "bytes" in R and "collect" not in func_sigs:
            func_sigs["collect"] = sig

missing2 = [n for n in needed if n not in func_sigs]
if missing2:
    print("❌ Не нашёл обязательные сигнатуры в твоём Trap.sol:", *missing2, file=sys.stderr)
    print(f"Путь: {trap_path}", file=sys.stderr)
    sys.exit(1)

# 4) Проверим именованный возврат у eventFilter
ef_sig = func_sigs["eventFilter"]
ef_named = bool(re.search(r"returns\s*\(\s*.*EventFilter\s+memory\s+\w+", ef_sig))

# pure/view у shouldRespond
sr_sig = func_sigs["shouldRespond"]
is_pure = bool(re.search(r"\bpure\b", sr_sig))

def with_body(sig, lines):
    head = sig.rstrip(";")
    body = "{\n" + "\n".join("        " + l for l in lines) + "\n    }"
    return f"    {head} {body}\n"

if ef_named:
    event_impl = with_body(ef_sig, [
        "// пустой фильтр — обработка по cooldown / выборке блоков",
        "return filter;"
    ])
else:
    event_impl = with_body(ef_sig, [
        "EventFilter memory filter;",
        "// пустой фильтр — обработка по cooldown / выборке блоков",
        "return filter;"
    ])

if is_pure:
    should_impl = with_body(sr_sig, [
        '// deterministic pure-ветка, без чтения chain state',
        'return (uint256(keccak256("cadet")) % 8) == 0;'
    ])
else:
    should_impl = with_body(sr_sig, [
        "// view-ветка — можно смотреть блок",
        "return (block.number % 8) == 0;"
    ])

collect_impl = with_body(func_sigs["collect"], [
    '// отдадим твой discord username',
    'return abi.encode("dmitryliderov");'
])

out = f"""// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {{Trap, EventFilter, EventLog, EventFilterLib}} from "drosera-contracts/Trap.sol";

contract HelloWorldTrap is Trap {{
    using EventFilterLib for EventFilter;

{event_impl}{should_impl}{collect_impl}}}
"""

path_out = pathlib.Path("src/HelloWorldTrap.sol")
path_out.write_text(out, encoding="utf-8")
print(f"✅ Сгенерирован {path_out}")
print(f"ℹ️  Использован Trap.sol: {trap_path}")
