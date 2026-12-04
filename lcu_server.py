#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LOL LCU 本地接口服务
=====================================================
把英雄联盟客户端的本地 LCU 接口封装成标准 HTTP + JSON API。
零第三方依赖，只需要 Python 3.8+。

启动:
    python lcu_server.py                 # 默认 http://127.0.0.1:8790
    python lcu_server.py --port 9000     # 指定端口
    python lcu_server.py --quiet         # 不打印访问日志

凭据自动获取:
    1) 优先读 <安装目录>\\LeagueClient\\lockfile
    2) 失败则扫描最新的 *LeagueClientUx.log 里的 --app-port / --remoting-auth-token
    客户端重启后端口和 token 会变，服务会在请求失败时自动重新获取，无需重启服务。

只读: 本服务只发 GET 请求，不改任何账号数据。
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import re
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

# ---------------------------------------------------------------- 配置

INSTALL_DIRS = [
    r"E:\WeGameApps\英雄联盟（含经典模式）",
    r"E:\WeGameApps\英雄联盟",
    r"C:\Program Files\WeGameApps\英雄联盟",
    r"D:\WeGameApps\英雄联盟",
]
LOCKFILE_REL = os.path.join("LeagueClient", "lockfile")
HOST = "127.0.0.1"
DEFAULT_PORT = 8790
CRED_TTL = 180          # 凭据缓存秒数
BIG_CACHE_TTL = 600     # catalog / skins.json 缓存秒数

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

_lock = threading.Lock()
_creds = {"port": None, "token": None, "ts": 0.0}
_cache: dict[str, tuple[float, object]] = {}
_source: dict[str, str] = {}

# 客户端未启动时的离线快照（静态数据，用于品质/价格查询）
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
SNAPSHOT = {
    "/lol-game-data/assets/v1/skins.json": os.path.join(PROJECT_DIR, "lol_skins_data.json"),
    "/lol-store/v1/catalog": os.path.join(PROJECT_DIR, "lol_catalog.json"),
}


class LcuError(Exception):
    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code = code
        self.msg = msg


# ---------------------------------------------------------------- 凭据

def _read_lockfile():
    for base in INSTALL_DIRS:
        lf = os.path.join(base, LOCKFILE_REL)
        if not os.path.exists(lf):
            continue
        try:
            raw = open(lf, "r", encoding="utf-8", errors="ignore").read().strip()
        except OSError:
            continue
        parts = raw.split(":")
        if len(parts) >= 5 and parts[2].isdigit():
            return int(parts[2]), parts[3]
    return None, None


def _scan_logs():
    pat_port = re.compile(r"--app-port=(\d+)")
    pat_tok = re.compile(r"--remoting-auth-token=([\w\-]+)")
    for base in INSTALL_DIRS:
        d = os.path.join(base, "LeagueClient")
        if not os.path.isdir(d):
            continue
        files = []
        for fn in os.listdir(d):
            if fn.endswith("LeagueClientUx.log"):
                p = os.path.join(d, fn)
                try:
                    files.append((os.path.getmtime(p), p))
                except OSError:
                    pass
        files.sort(reverse=True)
        for _, path in files[:3]:
            try:
                size = os.path.getsize(path)
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    if size > 3_000_000:
                        fh.seek(size - 3_000_000)
                    text = fh.read()
            except OSError:
                continue
            mp = pat_port.search(text)
            mt = pat_tok.search(text)
            if mp and mt:
                return int(mp.group(1)), mt.group(1)
    return None, None


def creds(force: bool = False):
    with _lock:
        if not force and _creds["port"] and (time.time() - _creds["ts"]) < CRED_TTL:
            return _creds["port"], _creds["token"]
    port, token = _read_lockfile()
    src = "lockfile"
    if not port:
        port, token = _scan_logs()
        src = "log"
    with _lock:
        _creds.update(port=port, token=token, ts=time.time())
    return port, token


def creds_info():
    port, token = _creds["port"], _creds["token"]
    return {
        "port": port,
        "token_present": bool(token),
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_creds["ts"])) if _creds["ts"] else None,
    }


# ---------------------------------------------------------------- LCU 请求

def lcu_get(path: str, timeout: int = 30):
    last = None
    for attempt in range(2):
        port, token = creds(force=(attempt > 0))
        if not port:
            raise LcuError("NOT_RUNNING", "未找到 LCU 凭据：英雄联盟客户端可能没有启动或没登录")
        auth = "Basic " + base64.b64encode(f"riot:{token}".encode()).decode()
        url = f"https://127.0.0.1:{port}{path}"
        req = Request(url, headers={"Authorization": auth, "Accept": "application/json"})
        try:
            with urlopen(req, context=SSL_CTX, timeout=timeout) as r:
                body = r.read()
                if not body:
                    return None
                return json.loads(body.decode("utf-8", errors="replace"))
        except HTTPError as e:
            if e.code == 404:
                raise LcuError("NOT_FOUND", f"LCU 端点不存在: {path}")
            if e.code in (401, 403):
                last = LcuError("AUTH_FAIL", f"{path} 认证失败，可能是客户端刚重启，请重试")
            else:
                last = LcuError(f"HTTP_{e.code}", f"{path} 返回 HTTP {e.code}")
        except URLError as e:
            last = LcuError("CONN_FAIL", f"连接 LCU 失败: {e.reason}")
        except json.JSONDecodeError:
            return None
        except ssl.SSLError as e:
            last = LcuError("TLS_FAIL", f"TLS 握手失败: {e}")
    raise last or LcuError("UNKNOWN", "未知错误")


def cached(path: str, ttl: int = BIG_CACHE_TTL):
    """带缓存；客户端不可用时回退到离线快照文件"""
    now = time.time()
    hit = _cache.get(path)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        val = lcu_get(path, timeout=90)
        _source[path] = "live"
    except LcuError:
        snap = SNAPSHOT.get(path)
        if not snap or not os.path.exists(snap):
            raise
        with open(snap, "r", encoding="utf-8") as fh:
            val = json.load(fh)
        _source[path] = "snapshot:" + os.path.basename(snap)
    _cache[path] = (now, val)
    return val


# ---------------------------------------------------------------- 数据加工

SKIN_CLASSIC_MIN = 10_000_000  # 经典模式（怀旧服）资产 ID 起点


def _summoner():
    return lcu_get("/lol-summoner/v1/current-summoner")


def _inventory_champions():
    s = _summoner()
    sid = s.get("summonerId") or s.get("accountId")
    return lcu_get(f"/lol-champions/v1/inventories/{sid}/champions", timeout=60)


def _catalog_active_map():
    """skinId -> bool(在售)"""
    cat = cached("/lol-store/v1/catalog")
    m = {}
    for it in cat or []:
        if it.get("inventoryType") != "CHAMPION_SKIN":
            continue
        if it.get("subInventoryType") == "RECOLOR":
            continue  # 炫彩 ID 不属于皮肤编号体系，必须排除
        m[int(it.get("itemId", 0))] = bool(it.get("active"))
    return m


def _collect_skins(include_classic: bool = False):
    inv = _inventory_champions()
    active = _catalog_active_map()
    rows = []
    for ch in inv or []:
        cid = int(ch.get("id", 0))
        if cid <= 0:
            continue
        cname = ch.get("name") or ""
        for sk in ch.get("skins") or []:
            own = (sk.get("ownership") or {}).get("owned")
            if not own:
                continue
            sid = int(sk.get("id", 0))
            classic = sid >= SKIN_CLASSIC_MIN
            if classic and not include_classic:
                continue
            if classic:
                status = "经典模式"
            elif sid not in active:
                status = "未知"
            elif active[sid]:
                status = "在售"
            else:
                status = "下架/限定"
            rows.append({
                "champion": cname,
                "championId": cid,
                "skinId": sid,
                "skinName": sk.get("name") or "",
                "status": status,
                "classic": classic,
                "chromas": len(sk.get("chromas") or []),
            })
    rows.sort(key=lambda r: (r["champion"], r["skinId"]))
    return rows


def _champion_names():
    try:
        data = cached("/lol-game-data/assets/v1/champion-summary.json")
    except LcuError:
        return {}
    out = {}
    for c in data or []:
        cid = int(c.get("id", -1))
        if cid > 0:
            out[cid] = c.get("name") or c.get("alias") or str(cid)
    return out


# ---------------------------------------------------------------- 路由处理

def h_health(q):
    info = {"service": "lcu-server", "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    if q.get("probe", ["0"])[0] in ("1", "true", "yes"):
        try:
            s = _summoner()
            info["lcu"] = "ok"
            info["summoner"] = s.get("displayName") or s.get("gameName")
        except LcuError as e:
            info["lcu"] = "error"
            info["error"] = f"{e.code}: {e.msg}"
    else:
        info["lcu"] = "untested"
    info["creds"] = creds_info()
    info["snapshots"] = {os.path.basename(v): os.path.exists(v) for v in SNAPSHOT.values()}
    return info


def h_me(q):
    s = _summoner()
    return {
        "displayName": s.get("displayName"),
        "gameName": s.get("gameName"),
        "tagLine": s.get("tagLine"),
        "summonerId": s.get("summonerId"),
        "accountId": s.get("accountId"),
        "summonerLevel": s.get("summonerLevel"),
        "profileIconId": s.get("profileIconId"),
        "puuid": s.get("puuid"),
    }


def h_skins(q):
    include_classic = q.get("include_classic", ["0"])[0] in ("1", "true", "yes")
    rows = _collect_skins(include_classic)
    stats = {"total": len(rows), "在售": 0, "下架/限定": 0, "经典模式": 0, "未知": 0}
    for r in rows:
        stats[r["status"]] = stats.get(r["status"], 0) + 1
    return {"stats": stats, "skins": rows}


def h_skins_by_champ(q):
    rows = _collect_skins(False)
    agg = {}
    for r in rows:
        k = r["champion"]
        if k not in agg:
            agg[k] = {"champion": k, "championId": r["championId"], "count": 0, "skins": []}
        agg[k]["count"] += 1
        agg[k]["skins"].append(r["skinName"])
    out = sorted(agg.values(), key=lambda x: (-x["count"], x["champion"]))
    return {"champions_with_skin": len(out), "total_skins": len(rows), "list": out}


def h_coverage(q):
    """所有英雄 + 该英雄正式服已拥有皮肤数，用来找零皮肤英雄"""
    names = _champion_names()
    rows = _collect_skins(False)
    cnt = {}
    for r in rows:
        cnt[r["championId"]] = cnt.get(r["championId"], 0) + 1
    only_empty = q.get("empty_only", ["0"])[0] in ("1", "true", "yes")
    out = []
    for cid, name in names.items():
        n = cnt.get(cid, 0)
        if only_empty and n > 0:
            continue
        out.append({"championId": cid, "champion": name, "ownedSkins": n})
    out.sort(key=lambda x: (x["ownedSkins"], x["champion"]))
    return {"total_champions": len(names), "no_skin_count": sum(1 for x in out if x["ownedSkins"] == 0), "list": out}


def h_loot(q):
    data = lcu_get("/lol-loot/v1/player-loot", timeout=60)
    rows = []
    for it in data or []:
        rows.append({
            "lootId": it.get("lootId"),
            "lootName": it.get("lootName"),
            "type": it.get("type"),
            "itemDesc": it.get("itemDesc"),
            "count": it.get("count"),
            "rarity": it.get("rarity"),
            "value": it.get("value"),
            "isRental": it.get("isRental"),
            "upgradeEssenceValue": it.get("upgradeEssenceValue"),
            "disenchantValue": it.get("disenchantValue"),
            "skinName": it.get("itemDesc"),
        })
    return {"count": len(rows), "loot": rows}


def h_loot_recipes(q):
    loot_id = q.get("lootId", [""])[0]
    if not loot_id:
        raise LcuError("BAD_REQUEST", "缺少 lootId 参数，例如 ?lootId=SKIN_RENTAL_202014")
    return lcu_get(f"/lol-loot/v1/recipes/initial-item/{loot_id}", timeout=30)


def h_mastery(q):
    top = int(q.get("top", ["0"])[0] or 0)
    names = _champion_names()
    data = lcu_get("/lol-champion-mastery/v1/local-player/champion-mastery", timeout=60)
    rows = []
    for it in data or []:
        cid = int(it.get("championId", 0))
        rows.append({
            "championId": cid,
            "champion": names.get(cid, str(cid)),
            "level": it.get("championLevel"),
            "points": it.get("championPoints"),
            "lastPlayTime": it.get("lastPlayTime"),
            "lastPlayDate": time.strftime("%Y-%m-%d", time.localtime(it["lastPlayTime"] / 1000))
            if it.get("lastPlayTime") else None,
            "tokensEarned": it.get("tokensEarned"),
        })
    rows.sort(key=lambda x: x["points"] or 0, reverse=True)
    if top > 0:
        rows = rows[:top]
    return {"count": len(rows), "mastery": rows}


def h_matches(q):
    n = int(q.get("count", ["20"])[0] or 20)
    data = lcu_get("/lol-match-history/v1/products/lol/current-summoner/matches?begIndex=0&endIndex=%d" % n, timeout=60)
    games = ((data or {}).get("games") or {}).get("games") or []
    names = _champion_names()
    out = []
    for g in games:
        parts = []
        for p in ((g.get("participants") or [{}])[0].get("participants") or []):
            cid = int(p.get("championId", 0))
            parts.append({"championId": cid, "champion": names.get(cid, str(cid))})
        out.append({
            "gameId": g.get("gameId"),
            "queueId": g.get("queueId"),
            "gameMode": g.get("gameMode"),
            "created": time.strftime("%Y-%m-%d %H:%M", time.localtime(g["gameCreation"] / 1000))
            if g.get("gameCreation") else None,
            "durationMin": round((g.get("gameDuration") or 0) / 60, 1),
            "participants": parts,
        })
    return {"count": len(out), "matches": out}


def _rp_price(prices, currency="RP"):
    for p in prices or []:
        if p.get("currency") == currency:
            return int(p.get("cost") or 0)
    return None


def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def h_catalog(q):
    """
    商城目录。
      参数: type=CHAMPION_SKIN|CHAMPION|WARD_SKIN|ALL
            active=1      只看在售
            on_sale=1     只看正在打折
            recolors=0    默认排除炫彩(RECOLOR)，传 1 才包含
            limit=N       限制条数
    """
    itype = q.get("type", ["CHAMPION_SKIN"])[0]
    only_active = q.get("active", ["1"])[0] in ("1", "true", "yes")
    on_sale = q.get("on_sale", ["0"])[0] in ("1", "true", "yes")
    with_recolors = q.get("recolors", ["0"])[0] in ("1", "true", "yes")
    limit = int(q.get("limit", ["0"])[0] or 0)
    now = datetime.datetime.now(datetime.timezone.utc)
    data = cached("/lol-store/v1/catalog")

    out = []
    for it in data or []:
        if itype != "ALL" and it.get("inventoryType") != itype:
            continue
        if only_active and not it.get("active"):
            continue
        sub = it.get("subInventoryType")
        is_recolor = (sub == "RECOLOR")
        if is_recolor and not with_recolors:
            continue

        rp = _rp_price(it.get("prices"), "RP")
        sale = it.get("sale") or {}
        sale_rp = _rp_price(sale.get("prices"), "RP")
        end = _parse_dt(sale.get("endDate"))
        live_sale = bool(sale_rp and end and end > now)
        if on_sale and not live_sale:
            continue

        loc = ((it.get("localizations") or {}).get("zh_CN") or {})
        tags = it.get("tags") or []
        champ = tags[0] if tags and not is_recolor else None
        out.append({
            "itemId": it.get("itemId"),
            "name": loc.get("name") or "",
            "champion": champ,
            "inventoryType": it.get("inventoryType"),
            "subInventoryType": sub,
            "isRecolor": is_recolor,
            "active": it.get("active"),
            "releaseDate": (it.get("releaseDate") or "")[:10],
            "rpPrice": rp,
            "onSale": live_sale,
            "salePrice": sale_rp if live_sale else None,
            "discount": (round(sale_rp / rp, 3) if (live_sale and rp) else None),
            "saleEnd": (sale.get("endDate") or "")[:16] if live_sale else None,
        })
        if limit and len(out) >= limit:
            break
    return {"count": len(out), "type": itype,
            "source": _source.get("/lol-store/v1/catalog", "live"), "items": out}


def h_meta(q):
    """皮肤元数据：品质/是否基础皮/上架分类"""
    data = cached("/lol-game-data/assets/v1/skins.json")
    props = getattr(data, "items", None)
    seq = list(data.values()) if isinstance(data, dict) else (data or [])
    only = q.get("ids", [""])[0]
    want = set()
    if only:
        want = {int(x) for x in only.split(",") if x.strip().isdigit()}
    out = []
    for s in seq:
        sid = int(s.get("id", 0))
        if want and sid not in want:
            continue
        out.append({
            "id": sid,
            "name": s.get("name"),
            "championId": sid // 1000,
            "rarity": s.get("rarity"),
            "isBase": s.get("isBase"),
            "skinClassification": s.get("skinClassification"),
            "isLegacy": s.get("isLegacy"),
        })
    return {"count": len(out), "source": _source.get("/lol-game-data/assets/v1/skins.json", "live"), "skins": out}


def h_raw(q):
    path = q.get("path", [""])[0]
    if not path.startswith("/lol-"):
        raise LcuError("BAD_REQUEST", "path 必须以 /lol- 开头，且只允许 GET 只读端点")
    return lcu_get(path, timeout=90)


ROUTES = {
    "/health": h_health,
    "/me": h_me,
    "/skins": h_skins,
    "/skins/by-champion": h_skins_by_champ,
    "/champions/coverage": h_coverage,
    "/loot": h_loot,
    "/loot/recipes": h_loot_recipes,
    "/mastery": h_mastery,
    "/matches": h_matches,
    "/catalog": h_catalog,
    "/skins/meta": h_meta,
    "/raw": h_raw,
}


# ---------------------------------------------------------------- HTTP 层

class Handler(BaseHTTPRequestHandler):
    server_version = "LCU-Server/1.0"
    quiet = False

    def log_message(self, fmt, *args):
        if not self.quiet:
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False, indent=2, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        q = parse_qs(parsed.query)
        fn = ROUTES.get(path)
        if not fn:
            self._send(404, {
                "ok": False,
                "error": {"code": "NO_ROUTE", "message": f"未知路径 {path}"},
                "routes": sorted(ROUTES.keys()),
            })
            return
        t0 = time.time()
        try:
            data = fn(q)
            self._send(200, {"ok": True, "elapsed_ms": int((time.time() - t0) * 1000), "data": data})
        except LcuError as e:
            self._send(503, {"ok": False, "error": {"code": e.code, "message": e.msg},
                             "elapsed_ms": int((time.time() - t0) * 1000)})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"ok": False, "error": {"code": "INTERNAL", "message": repr(e)}})


def main():
    ap = argparse.ArgumentParser(description="LOL LCU 本地 HTTP 接口服务")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    Handler.quiet = a.quiet
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    port, _ = _read_lockfile()
    print("=" * 52)
    print("  LOL LCU Server  ->  http://%s:%d" % (a.host, a.port))
    print("  LCU lockfile    ->  %s" % ("OK port=%s" % port if port else "未找到（启动客户端后自动重试）"))
    print("  可用端点: %s" % ", ".join(sorted(ROUTES.keys())))
    print("  Ctrl+C 退出")
    print("=" * 52)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.shutdown()


if __name__ == "__main__":
    main()
