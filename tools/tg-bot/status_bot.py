#!/usr/bin/env python3
import os, re, time, json, requests, subprocess, pathlib, hashlib

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID   = os.getenv("CHAT_ID")
if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN not set")
if not CHAT_ID:
    raise SystemExit("CHAT_ID not set")

BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
DROSERA_TOML = os.getenv("DROSERA_TOML","/home/trader/my-drosera-trap/drosera.toml")
DRO_LOCAL    = os.getenv("DRO_LOCAL","http://127.0.0.1:31314")
CHAIN_ID_EXPECTED = os.getenv("CHAIN_ID_EXPECTED","0x88bb0")  # Hoodi

# Доп. источники
EXTRA = "/etc/status-endpoints.env"
MYRIA_RPC = None
MYRIA_CHAIN_ID_HEX = None
if os.path.exists(EXTRA):
    for line in open(EXTRA):
        line=line.strip()
        if not line or line.startswith("#") or "=" not in line: continue
        k,v = line.split("=",1)
        k=k.strip(); v=v.strip()
        if k=="MYRIA_RPC": MYRIA_RPC=v
        if k=="MYRIA_CHAIN_ID_HEX": MYRIA_CHAIN_ID_HEX=v

STATE_DIR = pathlib.Path("/var/lib/drosera")
STATE_DIR.mkdir(parents=True, exist_ok=True)
LAST_HASH_FILE   = STATE_DIR / "status_last.hash"
LAST_ALERT_FILE  = STATE_DIR / "status_last_alert_ts"
OFFSET_FILE      = STATE_DIR / "status_bot.offset"

# Периодичность опроса и антиспам
INTERVAL_SEC     = int(os.getenv("STATUS_INTERVAL","60"))   # опрос
MIN_ALERT_GAP_S  = int(os.getenv("STATUS_MIN_ALERT_GAP","900"))  # не чаще 15 мин одинаковый алерт
DAILY_PING_HOURS = int(os.getenv("STATUS_DAILY_PING_HOURS","6")) # контрольный отчёт каждые 6 часов

# ---------------- helpers ----------------
def tg_send(text, disable_preview=True):
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": disable_preview,
    }
    r = requests.post(f"{BASE_URL}/sendMessage", json=payload, timeout=20)
    try:
        data = r.json()
    except Exception:
        data = {"ok": False, "status_code": r.status_code, "text": r.text}
    return data

def jsonrpc(url, method, params=None, timeout=10):
    payload = {"jsonrpc":"2.0","id":1,"method":method,"params":params or []}
    r = requests.post(url, json=payload, timeout=timeout)
    r.raise_for_status()
    j = r.json()
    if "error" in j:
        raise RuntimeError(f"rpc error: {j['error']}")
    return j["result"]

def get_services_status(names):
    out = {}
    for n in names:
        try:
            r = subprocess.run(["/bin/systemctl","is-active",n], capture_output=True, text=True, timeout=5)
            out[n] = (r.returncode==0 and r.stdout.strip()=="active")
        except Exception:
            out[n] = False
    return out

def parse_toml_minimal(path):
    # читаем ethereum_rpc, drosera_rpc и секции [traps.*]
    eth_rpc = None
    dro_rpc = None
    traps = {}
    cur = None
    for line in open(path, encoding="utf-8", errors="ignore"):
        line=line.strip()
        if not line or line.startswith("#"): continue
        m = re.match(r'^ethereum_rpc\s*=\s*"(.*)"', line)
        if m: eth_rpc = m.group(1); continue
        m = re.match(r'^drosera_rpc\s*=\s*"(.*)"', line)
        if m: dro_rpc = m.group(1); continue
        m = re.match(r'^\[traps\.([A-Za-z0-9_]+)\]\s*$', line)
        if m:
            cur = m.group(1); traps[cur] = {}
            continue
        if cur:
            kv = re.match(r'^([a-zA-Z0-9_]+)\s*=\s*(.*)$', line)
            if kv:
                k = kv.group(1); v = kv.group(2).strip()
                v = v.strip('"')
                traps[cur][k]=v
    return eth_rpc, dro_rpc, traps

def eth_get_code_nonzero(rpc, addr):
    if not addr or addr=="0x0000000000000000000000000000000000000000":
        return False
    try:
        code = jsonrpc(rpc, "eth_getCode", [addr, "latest"])
        return code not in ("0x","0x0","")
    except Exception:
        return False

def now_ts():
    return int(time.time())

def read_int(path):
    try: return int(path.read_text().strip())
    except: return 0

def write_int(path, val):
    try: path.write_text(str(int(val)))
    except: pass

def hash_semantic(obj):
    h = hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()
    return h

def build_status():
    eth_rpc, dro_rpc, traps = parse_toml_minimal(DROSERA_TOML)

    # ETH RPC
    eth = {"ok": False, "chainId": None}
    try:
        cid = jsonrpc(eth_rpc, "eth_chainId")
        eth["chainId"]=cid
        eth["ok"] = (cid.lower()==CHAIN_ID_EXPECTED.lower())
    except Exception:
        eth["ok"]=False

    # Drosera local health
    dro_local_ok=False
    try:
        r = requests.post(DRO_LOCAL, json={"jsonrpc":"2.0","id":1,"method":"drosera_healthCheck","params":[]}, timeout=5)
        dro_local_ok = r.ok and r.json().get("result",{}).get("ok",False)
    except Exception:
        dro_local_ok=False

    # Drosera remote reachability (optional)
    dro_remote_ok=False
    try:
        # проверяем, что удалённый RPC отвечает хотя бы eth_chainId
        cid2 = jsonrpc(eth_rpc, "eth_chainId")  # используем тот же RPC; удалённый drosera_rpc может быть без методов
        dro_remote_ok = bool(cid2)
    except Exception:
        dro_remote_ok=False

    # Traps: только булевы «есть ли код по адресу»
    traps_ok = {}
    traps_details = {}
    for name, cfg in traps.items():
        addr = cfg.get("address","")
        ok = eth_get_code_nonzero(eth_rpc, addr)
        traps_ok[name]=ok
        traps_details[name]={
            "addr": addr,
            "path": cfg.get("path",""),
            "response_function": cfg.get("response_function",""),
            "response_contract": cfg.get("response_contract",""),
            "code_ok": ok,
        }

    # Services
    services = get_services_status(["drosera-operator","drosera-status-bot"])

    # Myria
    myria = {"ok": None, "rpc": MYRIA_RPC}
    if MYRIA_RPC:
        try:
            cid = jsonrpc(MYRIA_RPC, "eth_chainId")
            if MYRIA_CHAIN_ID_HEX:
                myria["ok"] = (cid.lower()==MYRIA_CHAIN_ID_HEX.lower())
            else:
                # если chainId просто ответил — считаем ок
                myria["ok"] = True
        except Exception:
            myria["ok"]=False

    semantic = {
        "eth_ok": eth["ok"],
        "dro_local_ok": dro_local_ok,
        "dro_remote_ok": dro_remote_ok,
        "traps_ok": traps_ok,
        "services": {k:bool(v) for k,v in services.items()},
        "myria_ok": myria["ok"],
    }
    # отчётный текст
    lines = []
    lines.append(("✅" if eth["ok"] else "❌") + f" eth_chainId: {eth.get('chainId') or 'n/a'}")
    lines.append(("✅" if dro_local_ok else "❌") + " drosera_healthCheck")
    lines.append("")
    lines.append("Traps:")
    for n, d in traps_details.items():
        c = "✅" if d["code_ok"] else "❌"
        lines.append(f"• *{n}*: addr=`{d['addr']}`, code={c}")
        if d["path"]:
            lines.append(f"  ├─ path: `{d['path']}`")
        rf = d.get("response_function") or ""
        rc = d.get("response_contract") or ""
        if rf or rc:
            lines.append(f"  └─ resp: {rf} → `{rc}`")
    lines.append("")
    for svc, ok in services.items():
        icon = "✅" if ok else "⚠️"
        # watcher необязателен; если его нет — отметим «—»
        if svc=="drosera-tg-watcher" and not ok:
            lines.append(f"— svc {svc}: not configured")
        else:
            lines.append(f"{icon} svc {svc}: {'running' if ok else 'not active'}")
    if MYRIA_RPC:
        lines.append(("✅" if myria["ok"] else "❌") + f" myria @ {MYRIA_RPC}: {'ok' if myria['ok'] else 'fail'}")

    text = "\n".join(lines)
    return semantic, text

def status_changed(prev_hash, new_hash):
    return prev_hash != new_hash

def should_alert(prev_hash, new_hash):
    if not prev_hash:
        return True
    if not status_changed(prev_hash, new_hash):
        return False
    now = now_ts()
    last_alert = read_int(LAST_ALERT_FILE)
    if now - last_alert < MIN_ALERT_GAP_S:
        return False
    return True

def handle_updates():
    # обрабатываем /status
    offset = 0
    try:
        offset = int(OFFSET_FILE.read_text().strip())
    except Exception:
        pass
    try:
        r = requests.get(f"{BASE_URL}/getUpdates", params={"timeout":5, "offset": offset+1}, timeout=10)
        j = r.json()
        for upd in j.get("result",[]):
            upd_id = upd.get("update_id",0)
            msg = upd.get("message") or upd.get("channel_post") or {}
            text = (msg.get("text") or "").strip()
            if text.lower().startswith("/status"):
                _, report = build_status()
                tg_send("*Status*\n\n"+report)
            if upd_id>offset: offset=upd_id
        OFFSET_FILE.write_text(str(offset))
    except Exception:
        pass

def main_loop():
    last_hash = LAST_HASH_FILE.read_text().strip() if LAST_HASH_FILE.exists() else ""
    last_daily = read_int(LAST_ALERT_FILE)
    while True:
        try:
            semantic, report = build_status()
            new_hash = hash_semantic(semantic)
            # раз в N часов — контрольный отчёт
            now = now_ts()
            force_daily = (now - last_daily) > (DAILY_PING_HOURS*3600)
            if should_alert(last_hash, new_hash) or force_daily:
                prefix = "⚠️ *Status changed*\n" if status_changed(last_hash, new_hash) else "ℹ️ *Periodic status*\n"
                tg_send(prefix + "\n" + report)
                LAST_HASH_FILE.write_text(new_hash)
                write_int(LAST_ALERT_FILE, now)
                last_hash=new_hash
                last_daily=now
        except Exception as e:
            tg_send(f"❌ *Status bot exception*: `{e}`")
        # обработка входящих команд
        handle_updates()
        time.sleep(INTERVAL_SEC)

if __name__ == "__main__":
    import sys
    if "--once" in sys.argv:
        _, report = build_status()
        tg_send("*Status*\n\n"+report)
    else:
        main_loop()
