#!/usr/bin/env python3
import os, re, sys, pathlib

ROOT = pathlib.Path("node_modules") / "drosera-contracts"
if not ROOT.exists():
    print("❌ Нет node_modules/drosera-contracts. Сначала: npm i -D drosera-contracts forge-std", file=sys.stderr)
    sys.exit(1)

# Найти фактический Trap.sol (в пакете путь может отличаться)
cands = []
for p, _, files in os.walk(ROOT):
    for f in files:
        if f == "Trap.sol":
            path = pathlib.Path(p) / f
            try:
                txt = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if re.search(r"\bcontract\s+Trap\b", txt):
                cands.append((path, txt))

if not cands:
    print("❌ Не нашли Trap.sol в drosera-contracts", file=sys.stderr)
    sys.exit(1)

trap_path, trap_src = cands[0]
print(f"== Using Trap.sol: {trap_path}")

def find_decl(fn_name):
    # Находим абстрактную декларацию: function <name>(...) ... ;
    pat = re.compile(rf'\bfunction\s+{fn_name}\s*\([^)]*\)\s*[^;]*;', re.S)
    m = pat.search(trap_src)
    return m.group(0).strip() if m else None

collect_decl = find_decl("collect")
should_decl  = find_decl("shouldRespond")
missing = []
if not collect_decl: missing.append("collect")
if not should_decl:  missing.append("shouldRespond")
if missing:
    print("❌ Не нашли сигнатуры в Trap.sol:", ", ".join(missing), file=sys.stderr)
    print("\n--- Trap.sol (первые 120 строк) ---")
    print("\n".join(trap_src.splitlines()[:120]))
    sys.exit(1)

def ensure_override(decl: str) -> str:
    # меняем virtual -> override; если override нет — добавим перед returns
    d = re.sub(r'\bvirtual\b', 'override', decl)
    d = d.rstrip().rstrip(';').rstrip()
    if 'override' not in d:
        d = re.sub(r'\)\s*(returns\s*\()', r') override \1', d)
        if 'override' not in d:
            d = d + ' override'
    return d

def parse_returns(decl: str):
    m = re.search(r'returns\s*\((.*?)\)', decl, re.S)
    if not m:
        return []  # без возвращаемых значений
    raw = m.group(1)
    parts = [p.strip() for p in raw.split(',') if p.strip()]
    # извлекаем только тип (без имени)
    types = []
    for p in parts:
        # уберём "memory|calldata|storage" и имена
        t = re.sub(r'\b(memory|calldata|storage)\b', '', p)
        t = t.strip()
        # если есть имя (последнее слово может быть именем), оставим только типовую часть
        # эвристика: если два слова и второе не похоже на тип — отбросим второе
        tokens = t.split()
        if len(tokens) > 1:
            # оставим всё, кроме последнего, если похоже на имя (a-z _)
            if re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', tokens[-1]):
                t = " ".join(tokens[:-1])
        types.append(t.strip())
    return types

def default_for_type(t: str) -> str:
    tl = t.lower().replace(' ', '')
    if tl.startswith('bool'):
        return 'false'
    if tl.startswith('string'):
        return '""'
    if tl.startswith('bytes'):
        return 'bytes("")'
    if tl.startswith('address'):
        return 'address(0)'
    if tl.startswith('uint') or tl.startswith('int'):
        return '0'
    # неизвестные — вернём "0" как безопасный дефолт для статических типов
    return '0'

# Собираем тела функций
collect_body = '        return abi.encode("dmitryliderov");'

ret_types = parse_returns(should_decl)
if len(ret_types) == 0:
    # void shouldRespond() — просто return;
    should_body = '        return;'
elif len(ret_types) == 1:
    # одиночный тип
    should_body = f'        return {default_for_type(ret_types[0])};'
else:
    # кортеж
    defaults = ", ".join(default_for_type(t) for t in ret_types)
    should_body = f'        return ({defaults});'

collect_impl = ensure_override(collect_decl) + " {\n" + collect_body + "\n    }"
should_impl  = ensure_override(should_decl)  + " {\n" + should_body  + "\n    }"

IMPORT_LINE = 'import {Trap, EventLog} from "drosera-contracts/Trap.sol";'

out_src = f"""// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

{IMPORT_LINE}

contract HelloWorldTrap is Trap {{

    {collect_impl}

    {should_impl}
}}
"""

path = pathlib.Path("src/HelloWorldTrap.sol")
path.write_text(out_src, encoding="utf-8")
print(f"✔ Wrote {path}")
