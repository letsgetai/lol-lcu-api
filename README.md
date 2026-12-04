# LOL LCU API

把《英雄联盟》客户端的本地 **LCU 接口**封装成标准 HTTP + JSON API，附带一层 MCP 工具包装。

- **只读**：所有请求都是 GET，不修改任何账号数据
- **零依赖**：只用 Python 标准库（3.8+）
- **自动凭据**：客户端重启后不需要改配置
- **离线兼容**：客户端没开时，静态数据（皮肤品质、商城目录）自动走本地快照

实测环境：Windows / Python 3.13 / 国服 WeGame 客户端。

> ⚠️ LCU 是游戏客户端自带的本地调试接口，非官方公开 API。本项目只做只读查询，不注入、不修改、不绕过任何检测。使用风险自行承担。

---

## 快速开始

```bash
# 1. 先启动英雄联盟客户端并登录（LCU 才有数据）
# 2. 启动服务
python lcu_server.py

# 或者双击 start_server.bat
```

默认监听 `http://127.0.0.1:8790`，只绑定本机回环地址，不对外网开放。

```bash
python lcu_server.py --port 9000   # 换端口
python lcu_server.py --quiet       # 不打印访问日志
```

---

## 凭据是怎么自动拿到的

客户端每次重启，端口和 token 都会变。服务按这个顺序取：

1. 读 `<安装目录>\LeagueClient\lockfile`（格式 `名字:pid:端口:密码:协议`）
2. 失败则扫描最新的 `*LeagueClientUx.log`，抓 `--app-port` 和 `--remoting-auth-token`
3. 请求失败时自动作废缓存重取一次，所以 **不需要重启服务**

默认搜索这些安装目录，换路径改 `INSTALL_DIRS`：

```
E:\WeGameApps\英雄联盟（含经典模式）
E:\WeGameApps\英雄联盟
C:\Program Files\WeGameApps\英雄联盟
D:\WeGameApps\英雄联盟
```

---

## 接口清单

所有响应统一格式：

```json
{ "ok": true, "elapsed_ms": 12, "data": { ... } }
{ "ok": false, "error": { "code": "NOT_RUNNING", "message": "..." } }
```

| 端点 | 说明 | 需要客户端 |
|---|---|---|
| `GET /health` | 服务状态；`?probe=1` 实际探测客户端 | 否 |
| `GET /me` | 当前召唤师信息 | 是 |
| `GET /skins` | 已拥有皮肤清单（默认排除经典服） | 是 |
| `GET /skins/by-champion` | 按英雄聚合皮肤数量与名称 | 是 |
| `GET /champions/coverage` | 全部英雄 + 皮肤数；`?empty_only=1` 只看零皮肤 | 是 |
| `GET /skins/meta` | 皮肤品质档位；`?ids=777001,147001` | 否（快照） |
| `GET /catalog` | 商城目录、价格、折扣 | 否（快照） |
| `GET /loot` | 战利品（碎片/试用券/宝箱/钥匙/精萃） | 是 |
| `GET /loot/recipes` | 某战利品的合成配方；`?lootId=...` | 是 |
| `GET /mastery` | 熟练度排行；`?top=20` | 是 |
| `GET /matches` | 最近对局；`?count=20` | 是 |
| `GET /raw` | 透传任意只读端点；`?path=/lol-honor-v2/v1/profile` | 是 |

### /catalog 参数

| 参数 | 说明 |
|---|---|
| `type` | `CHAMPION_SKIN`（默认）/ `CHAMPION` / `WARD_SKIN` / `ALL` |
| `active` | `1` 只看在售（默认），`0` 全部 |
| `on_sale` | `1` 只看正在打折 |
| `recolors` | `1` 包含炫彩；**默认排除** |
| `limit` | 条数限制，0 = 全部 |

返回字段：`itemId / name / champion / rpPrice / onSale / salePrice / discount / saleEnd / releaseDate`。
折扣数据来自条目自带的 `sale` 字段，`discount` 是折后价 / 原价（0.5 表示五折）。

---

## 调用示例

PowerShell：

```powershell
# 皮肤统计
(Invoke-RestMethod "http://127.0.0.1:8790/skins").data.stats

# 零皮肤英雄
(Invoke-RestMethod "http://127.0.0.1:8790/champions/coverage?empty_only=1").data.list

# 当前打折的皮肤
(Invoke-RestMethod "http://127.0.0.1:8790/catalog?on_sale=1").data.items

# 某几个皮肤是什么档位
(Invoke-RestMethod "http://127.0.0.1:8790/skins/meta?ids=147001,777001").data.skins |
    Select-Object name, rarity
```

curl：

```bash
curl "http://127.0.0.1:8790/mastery?top=10"
curl "http://127.0.0.1:8790/catalog?type=CHAMPION_SKIN&limit=5"
```

Python：

```python
import json, urllib.request
r = json.load(urllib.request.urlopen("http://127.0.0.1:8790/skins"))
print(r["data"]["stats"])
```

---

## MCP 包装（可选）

`mcp_server.py` 把上面 12 个接口包装成 MCP 工具，走 stdio，需要先启动 `lcu_server.py`。

**Codex**（`~/.codex/config.toml`）：

```toml
[mcp_servers.lol_lcu]
command = 'python'
args = ['<lol-tools-dir>\\mcp_server.py']
```

**Claude Desktop**（`claude_desktop_config.json`）：

```json
{
  "mcpServers": {
    "lol_lcu": {
      "command": "python",
      "args": ["<lol-tools-dir>/mcp_server.py"]
    }
  }
}
```

自检：

```bash
python mcp_server.py --selftest
```

工具列表：`lcu_skin_meta`、`lcu_catalog`、`lcu_skins`、`lcu_skins_by_champion`、`lcu_coverage`、`lcu_mastery`、`lcu_loot`、`lcu_loot_recipes`、`lcu_matches`、`lcu_me`、`lcu_raw`、`lcu_health`

> MCP 只是 HTTP 服务的转发壳，本身不直接访问 LCU。

---

## 离线快照

客户端没启动时，两个静态端点会自动回退到本地 JSON（放在服务目录的上一级）：

| 端点 | 快照文件 |
|---|---|
| `/lol-game-data/assets/v1/skins.json` | `../lol_skins_data.json` |
| `/lol-store/v1/catalog` | `../lol_catalog.json` |

响应里的 `source` 字段会标明来源：`live` 表示实时，`snapshot:xxx.json` 表示旧快照。快照会过期（价格、折扣、新上架皮肤都会变）。

这两个文件需要自己从客户端拉一次生成，且 **包含账号信息，不要提交到公开仓库**（`.gitignore` 已默认忽略）。

---

## 实测过的 LCU 端点

**可用**：

```
/lol-summoner/v1/current-summoner
/lol-champions/v1/inventories/{summonerId}/champions
/lol-loot/v1/player-loot
/lol-loot/v1/recipes/initial-item/{lootId}
/lol-store/v1/catalog
/lol-game-data/assets/v1/skins.json
/lol-game-data/assets/v1/champion-summary.json
/lol-champion-mastery/v1/local-player/champion-mastery
/lol-match-history/v1/products/lol/current-summoner/matches
/lol-missions/v1/series
/lol-honor-v2/v1/profile
```

**确认返回 404（国服不存在）**：

```
/lol-banners/v1/banners            /lol-shop/v1/products
/lol-store/v1/promos               /lol-purchase-widget/v1/products
/lol-active-events/v1/current-events  /lol-events/v1/events
/lol-store/v1/wallet               /lol-catalog/v1/bluebanner
/lol-missions/v1/objectives        /lol-missions/v1/config
/lol-store/v1/items                /lol-store/v1/get-store-tabs
/lol-champions/v1/skins/minimal    /lol-event-hub/v1/navigation
```

---

## 数据陷阱（踩过的坑）

**1. 经典模式资产混在正式服里**

`/lol-champions/v1/inventories/{sid}/champions` 返回的资产里包含怀旧服道具，皮肤 ID 是 8 位数（≥ 10000000），例如 `60103301`、`60064001`。
判"某英雄有没有皮肤"必须先过滤 `< 10000000`，否则会把部分英雄误判成已经有皮肤。

**2. catalog 的 CHAMPION_SKIN 里混着炫彩**

炫彩条目的 `subInventoryType = RECOLOR`，`itemId`（如 10011）不是"英雄ID×1000+序号"格式，用它去匹配皮肤 ID 会得到错位结果，所以 `/catalog` 默认排除。

**3. 皮肤名在 localizations 里**

catalog 条目没有 `itemName` 字段，中文名在 `localizations.zh_CN.name`。

---

## 常见错误码

| code | 含义 | 处理 |
|---|---|---|
| `NOT_RUNNING` | 找不到 LCU 凭据 | 启动客户端并登录 |
| `CONN_FAIL` | 端口连不上 | 客户端没跑，或凭据过期（服务会自动重取） |
| `NOT_FOUND` | 端点不存在 | 换一个端点 |
| `AUTH_FAIL` | 认证失败 | 客户端刚重启，重试一次 |
| `SERVER_DOWN`（MCP） | 连不上 8790 | 先启动 lcu_server.py |

---

## 文件结构

```
lol-lcu-api/
├── lcu_server.py      # HTTP 接口服务（主程序，零依赖）
├── mcp_server.py      # MCP 包装层（stdio，转发到 HTTP）
├── start_server.bat   # 双击启动（Windows）
├── LICENSE
└── README.md
```

换机器只需拷贝整个目录并修改 `INSTALL_DIRS`。

## License

MIT
