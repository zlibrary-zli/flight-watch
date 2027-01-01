# 飞比 flight-watch · 详细部署与配置手册

> 本文档面向 Fork 本仓库的通用用户。文中的 `<你的用户名>` 请替换为你自己的 GitHub 用户名。
> 想快速跑通先看 [README.md](README.md) 的 5 分钟快速版；遇到报错或想精细调整再查本文。

目录：
1. [GitHub 云端挂机版部署详解](#1-github-云端挂机版部署详解)
2. [本地运行详解（Windows / macOS / Linux）](#2-本地运行详解)
3. [config.json 完整字段说明](#3-configjson-完整字段说明)
4. [修改监控时间与地点的 4 种方法](#4-修改监控时间与地点的-4-种方法)
5. [微信推送配置详解](#5-微信推送配置详解)
6. [抓取频率与 Cron 自定义](#6-抓取频率与-cron-自定义)
7. [常见问题排查 FAQ](#7-常见问题排查-faq)

---

## 1. GitHub 云端挂机版部署详解

### 1.1 整体运行原理

```text
GitHub Actions（update.yml）
  ├─ cron 定时触发 / push config.json 触发 / 手动 Run workflow 触发
  ├─ 先运行 python -m unittest discover -s tests（配置错会先被测试拦截）
  ├─ 运行 python web_fetch.py：抓同程+携程 → 比对历史 → 生成提醒 → 发微信
  ├─ 写 docs/data.json、docs/alerts.json、data/history.jsonl
  └─ 由 bot 自动 commit & push 回 main 分支
        ↓
GitHub Pages（Deploy from a branch: main /docs）
  └─ 直接把 docs/ 作为静态网站发布 → 浏览器加载 index.html + 拉取 data.json
```

**为什么查不到历史库的超大文件拖慢页面**：历史快照持续写入仓库 `data/history.jsonl`（不在 Pages 发布目录内），`web_fetch.py` 读取历史时自动过滤掉当前 `config.json` 已停用的航线并原子写文件，避免历史无限膨胀和本地并发写坏文件。

### 1.2 Fork 后完整检查清单

按顺序确认 6 项都已完成：

- [ ] **仓库为 Public**（公开仓库 Actions 免费额度充足且 Pages 可直接启用；若用 Private 仓库，免费版 Pages 不开放且 Actions 有月度分钟上限）。
- [ ] **Actions 总开关已启用**：首次点进仓库 `Actions` 页，若看到 `Workflows aren’t being run on this forked repository` 等提示，点击启用按钮（GitHub 默认禁用 Fork 仓库的定时任务）。
- [ ] **Pages 已指向 `main` 分支 `/docs` 目录**：`Settings → Pages → Build and deployment → Source: Deploy from a branch → main / /docs → Save`。保存后页面上方显示 `Your site is live at https://...` 即为正常。
- [ ] **Workflow permissions 为 Read and write permissions**：`Settings → Actions → General → Workflow permissions`。若选的是 `Read repository contents and packages permissions`，机器人提交 `data.json` 会报 `403 Resource not accessible by integration`。
- [ ] **`config.json` 里 `site_url` 已改成你的 Pages 地址**：例如 `"site_url": "https://zhangsan.github.io/flight-watch/"`，**末尾保留 `/`**。它只影响推送消息里的跳转链接，不影响抓取本身，但 Fork 不改会一直跳回模板仓库的网页！
- [ ] **手动触发首跑且变绿**：`Actions → update-prices → Run workflow`。首次抓取生成基础数据，跑 2~3 轮后价格分位、裸票长期波动图、60 天参考线会越来越准。

### 1.3 首次运行状态对照

| 现象 | 含义 | 处理 |
|---|---|---|
| `update-prices` 绿色勾，但有 bot 提交后 Pages 没变 | Pages 部署需额外 1~2 分钟 | 去 `Actions → pages build and deployment` 看是否变绿 |
| 列表里 `pages build and deployment` 有一次显示 cancelled（灰/红叉） | 连续两次提交触发 Pages 并发部署，旧构建被新构建取消（concurrency 正常行为） | **看最新那一次** Pages 运行是否 success 即可 |
| `update-prices` 失败且日志是 `HTTP 403` 写文件阶段 | 第 4 步 Workflow permissions 没改成 write | 改 `Read and write permissions` 后重跑 |
| `Run tests` 阶段失败报 `ConfigError` | `config.json` 日期格式/航线城市码/参数范围不合法 | 按日志中提示的字段名改 `config.json` 后重跑（线上旧数据未受影响） |

### 1.4 手动 `Run workflow` 临时试抓参数

入口：仓库 `Actions` → 左侧 `update-prices` → 右侧 `Run workflow` 下拉展开。所有输入框均可留空（留空即用 `config.json` 的正式配置）：

| 参数名 | 作用 | 示例 |
|---|---|---|
| `begin_date` | 临时监控开始日期 `YYYY-MM-DD` | `2027-05-01` |
| `end_date` | 临时监控结束日期 `YYYY-MM-DD` | `2027-05-05` |
| `from_city` | 临时把**所有启用航线**的出发地统一改为该城市（支持中文城市名或三字码） | `广州` 或 `CAN` |
| `pairs` | 临时指定完整航线列表（逗号分隔三字码），**优先级高于 `from_city`** | `ZUH-HAK,CAN-SYX` |

**特别注意**：
- `pairs` 是**整批替换本轮航线列表**，不是追加。想让原航线继续保留，就把原航线的三字码也一起写在 `pairs` 里。
- 临时参数只影响这一次抓取写入的 `docs/data.json`。因为 `config.json` 没有改动，下一次定时 cron 跑完会**自动恢复正式航线和日期**。适合临时比价测试，不适合长期改配置。

### 1.5 开启「Template repository」对使用者更友好（推荐给作者开启）

如果仓库作者在本仓库 `Settings → General` 勾选了 **Template repository**：
- 使用者除了 `Fork`，还能点仓库首页绿色的 **「Use this template → Create a new repository」** 生成一个干净的全新仓库；
- 新仓库**不带 Fork 关系、不带历史数据提交记录、默认不会关联模板仓库名下**，历史更干净；
- 若你没有开 Template，普通 Fork 也完全可用，只是第一次要点一下启用 Actions。

---

## 2. 本地运行详解

### 2.1 环境要求
- **Python 3.10+**（在 Python 3.12 / 3.13 / 3.15 上验证通过；全部使用标准库，**无需 pip 安装依赖**）。
- 纯命令行抓取或本地控制台均不依赖 Node、数据库服务或浏览器插件。

### 2.2 三种启动方式

| 方式 | 命令 / 操作 | 说明 |
|---|---|---|
| Windows 图形化一键 | 双击 `启动机票监控.bat` | 调起本地服务并打开浏览器；单实例复用，重复双击会提示已有实例并直接复用端口，不会起一堆重复进程 |
| 命令行启动 Web 控制台 | `python app.py` 或 `python app.py --no-browser --port 8765` | 默认监听 `127.0.0.1`（仅本机可访问，安全）；端口被占用会自动尝试后续端口 |
| 纯抓取不启服务 | `python web_fetch.py` | 立即按 `config.json` 抓一次，刷新 `docs/data.json`、历史库并触发提醒判断，抓完进程退出 |

### 2.3 本地控制台四个页面能做什么

1. **总览看板**：窗口内最低含税价卡片、趋势图与裸票价长期波动图、逐航班历史明细（SQLite）、往返日期组合热力图（一键计算去回两段含税+接驳总价矩阵、补齐往返航线）。
2. **时间与地点**：
   - 多套方案（Profiles）：保存多套时间+航线组合一键切换（本机 `profiles/` 目录，已被 `.gitignore` 忽略）；
   - 航线表格：中文城市名/三字码输入（自动识别联想）、启用开关、`+ 添加航线`、每行「加返程」、机建燃油 `surcharge`、接驳成本 `connect_cost` 与说明 `connect_note`、航线专属心理价 `below_price`；
   - 接驳模板一键套用：例如 `transfer_templates` 里可预置周边城市机场接驳路费（高铁/大巴），多出发地比价时一键套用到草稿航线。
   - **必须点顶部「保存全部修改」** 才会写入本地 `config.json`。
3. **规则与推送**：编辑 `rules` 各项参数（含晨报/周报/临近心理价/失联告警）、配置站点地址 `site_url`、配置**本地**推送密钥（保存在 `.local_secrets.json`）并可「发送测试推送」验证通道是否畅通。
4. **运行与部署**：立即抓取/取消抓取、开启/关闭 Windows 系统计划任务定时抓取（基于 `scheduled_fetch.py`）、手动检查更新与查看本地日志。

### 2.4 本地计划任务与定时规则
- Windows：控制台「运行与部署」页有开关，底层注册 Windows 计划任务定时调用 `scheduled_fetch.py`；脚本自带防并发保护，上一轮没跑完不会叠加开多个进程。
- 非 Windows 或自建服务器：用系统 `cron` / `systemd timer` 定时执行 `python /路径/web_fetch.py`，配合环境变量 `PUSHPLUS_TOKEN` / `WECOM_WEBHOOK` 即可。
- 本地环境变量优先级与读取：代码支持从环境变量 `PUSHPLUS_TOKEN` / `WECOM_WEBHOOK` 读取（`config.json` 的 `push.pushplus_env` / `push.wecom_webhook_env` 指定了环境变量名），本地控制台填写的密钥则写入 `.local_secrets.json` 供本地运行读取。

---

## 3. config.json 完整字段说明

顶层字段一览（当前默认值以仓库自带 `config.json` 为参考）：

| 字段 | 类型 / 默认 | 说明 |
|---|---|---|
| `brand_name` | 字符串，默认 `"飞比"` | 看板品牌名称展示 |
| `site_url` | URL 字符串 | 线上 Pages 完整网址（末尾建议带 `/`），用于推送卡片跳转。**Fork 后务必改** |
| `monitor_window` | 对象 `{begin, end}` | 监控起飞日期窗口，`YYYY-MM-DD`。开始晚于结束会自动互换；开始早于今天自动对齐到今天；结束早于今天报错；跨度最大 **366 天** |
| `query.end_date` | 字符串 或 `"auto"` | 查询接口时请求的截止日期。填 `"auto"` 或留空会自动跟随 `monitor_window.end`；若早于窗口结束日也会自动抬升（防止漏抓后半段日期） |
| `routes` | 数组 | 监控航线列表（至少保留 1 条 `enabled: true`）。`from == to` 会报错，重复航线会自动合并去重保留首条 |
| `rules` | 对象 | 提醒、价格口径与晨报/周报参数，详见下方 `rules` 子表 |
| `push_daily` | 布尔，默认 `true` | 是否启用每日晨报汇总推送逻辑（配合 `rules.daily_digest_time` 与 `quiet_hours`） |
| `quiet_hours` | 数组，默认 `[23, 7]` | 免打扰小时区间 `[开始小时, 结束小时]`（24 小时制）。区间内不发普通提醒与晨报周报 |
| `push` | 对象 | 推送通道读取的环境变量名映射：`{"wecom_webhook_env": "WECOM_WEBHOOK", "pushplus_env": "PUSHPLUS_TOKEN"}` |
| `fetch_policy` | 对象 | 防风控参数：`polite_min_s`（0~30 秒，默认 `1.5`）、`polite_max_s`（0~60 秒，默认 `3.5`，自动不小于 min）、`backoff_base_min`（1~240 分钟，默认 `30`） |
| `db_path` | 字符串，默认 `"data/prices.db"` | 本地 SQLite 明细库路径（云端主要写 `data.json` 与 `data/history.jsonl`） |
| `transfer_templates` | 数组 | 常用出发机场接驳模板 `{from_airport, label, cost, note}`，供多出发地比价组套用成本与说明 |

### `routes[]` 单条航线字段

| 字段 | 默认 / 示例 | 说明 |
|---|---|---|
| `from` / `to` | `"ZUH"` / `"PEK"`（或中文 `"珠海"`/`"北京"`） | 出发与到达机场/城市，保存或抓取时自动解析为三字码 |
| `enabled` | `true` | `false` 时不抓取（保留行备用）；停用航线的旧历史在下次迁移时也会被清出历史库 |
| `label` | 留空自动 `"珠海→北京"` | 自定义展示名；改城市后未手改过会自动重算 |
| `sources` | `["tongcheng", "ctrip"]` | 启用数据源列表，可只写其中一个 |
| `surcharge` | `200`（非负整数） | 机建燃油合计参考费（元），用于「含税总价 = 裸票 + surcharge」，可按航司当期标准调整 |
| `connect_cost` / `connect_note` | `0` / 文本 | 前往该出发机场的路面接驳成本（元）与备注（如高铁/大巴），计入「门到门总价」 |
| `below_price` | 数字，可省略 | 该航线专属目标**裸票价**；省略或填 `0`/空表示继承全局 `rules.below_price` |
| `single_flight` | `false` | 兼容字段，一般保持 `false` 即可 |

### `rules` 全部参数（含校验范围）

> 价格阈值口径提醒：云端提醒里的心理价、临近心理价、涨价/降价均针对**直飞裸票价**（不含 `surcharge` 机建燃油与 `connect_cost` 接驳费），中转报价不参与目标价提醒。

| 参数 | 默认值 | 合法范围 | 含义 |
|---|---|---|---|
| `below_price` | `1000` | 非负整数（元） | 全局目标裸票价，直飞裸票 `<=` 该值触发「低于目标价」 |
| `near_target_pct` | `0.05` | `0` ~ `0.5` | 临近心理价预提醒：直飞裸票处于 `(below_price, below_price*(1+0.05)]` 区间时提醒；设 `0` 关闭 |
| `drop_pct` / `drop_min` | `0.10` / `30` | 比例 `0`~`1` / 金额非负整数 | 较上次抓取的降幅比例或绝对金额达到阈值时触发降价提醒 |
| `rise_pct` / `rise_min` | `0.15` / `50` | 比例 `0`~`1` / 金额非负整数 | 涨价提醒的比例或绝对金额阈值 |
| `lookback_days` | `60` | 正整数（天） | 计算价格分位、周低等历史参考指标的回看窗口天数 |
| `alert_percentile` | `20` | 整数 `0`~`100` | 历史低分位提醒阈值（当前价格处于历史最低 N% 区间） |
| `low_min_cover_days` | `7` | 正整数（天） | 低分位/区间统计的最小覆盖天数门槛 |
| `transit_gap_pct` / `transit_deal_pct` | `0.1` / `0.25` | `0`~`1` 小数 | 中转与直飞价差相关的展示/提示口径比例 |
| `max_direct_minutes` | `360` | 分钟整数 | 直飞参考时长阈值（分钟） |
| `flight_mode` | `"direct"` | `"direct"` 或 `"all"` | 默认行程类型：`direct` 只看直飞，`all` 直飞与中转都展示 |
| `push_min_interval_min` | `0`（本例配置）/ 默认上限见说明 | 整数 `0`~`720` 分钟 | 普通提醒最小微信推送间隔分钟数，防轰炸；晨报/周报与健康告警不受其压制；设为 `0` 表示不按间隔拦截普通提醒 |
| `daily_digest_time` | `"08:00"` | `"HH:MM"` 或留空 `""` | 晨报发送时间；留空表示非免打扰时段当天第一次抓取即发晨报 |
| `weekly_digest` | `true` | `true` / `false` | 是否发送周报 |
| `weekly_digest_day` | `1` | 整数 `1`~`7` | 周报星期几发送（`1` 周一 … `7` 周日） |
| `weekly_digest_time` | `"09:00"` | `"HH:MM"` | 周报发送时间（24 小时制） |
| `stale_alert_hours` | `3` | 整数 `1`~`48` 小时 | 数据源连续多少小时未成功抓取触发「监控失联健康提醒」 |
| `stale_alert_interval_hours` | `6` | 整数 `1`~`72` 小时 | 失联期间两次健康告警之间的最小间隔小时数 |
| `fee_as_of` | 日期字符串 | `YYYY-MM-DD` | 机建燃油参考费率备注日期（记录用） |

> 注意 `quiet_hours` 为 `[23, 7]` 时，跨午夜区间（23:00–次日 07:00）的抓取任务本身仍照常运行（夜间每小时一次），只是不推微信消息打扰；晨报若设 `daily_digest_time` 落在免打扰时段内也不会在半夜发出。

---

## 4. 修改监控时间与地点的 4 种方法

### 4.1 线上网页看板直接改（支持手机远程操作）
1. 打开你自己的 Pages 网址 → 右上角**齿轮图标**（手机端底部「设置」）→ **监控时间与地点** 卡。
2. 「一、临时只看某段时间」只是当前浏览器的本机预览筛选，不改后台抓取配置；要改正式抓取配置请用「二、修改抓取任务的时间与航线」。
3. 改起止日期或点快捷顺延按钮 → 在下方两个输入框输入「出发地 → 目的地」（支持中文名联想或三字码）点 **「+ 添加」**，旧航线可取消勾选或删除。
4. 到「方式 B」填：
   - `GitHub 仓库`：`你的用户名/仓库名`（一般已自动推断填好）；
   - `GitHub Token`：需有该仓库 `Contents` 读写 + `Actions` 读写权限（Fine-grained token）或经典 token 勾 `repo` + `workflow`；
   - 自用设备可勾「记住 Token」（存于浏览器 `localStorage`）。
5. 点 **「提交时间与地点并立即抓取」** → 自动写回远端 `config.json` 的 `monitor_window`、`query`、`routes` 并触发 `workflow_dispatch`。1~3 分钟后点页面刷新。

### 4.2 本地控制台改
本地控制台「时间与地点」改好 → 点「保存全部修改」→ 点「立即抓取最新票价」。只作用于本地 `config.json`，**不会改动 GitHub 仓库**；想把本地精细配好的 `routes`（含接驳成本）同步上云，用 4.4 方法复制替换远端 `routes` 数组。

### 4.3 GitHub 手动 Run workflow 临时参数
见上文 [1.4 手动 Run workflow 临时试抓参数](#14-手动-run-workflow-临时试抓参数)。优点是不用申请 Token、不改配置文件；缺点是只维持一轮抓取。

### 4.4 GitHub 网页直接编辑 `config.json`
在仓库页面打开 `config.json` → 点铅笔图标 → 修改 `monitor_window` 与 `routes`（或直接粘贴本地整理好的 `routes` 数组）→ **Commit changes**。
- 因为 `update.yml` 的 `on.push.paths` 包含 `config.json`，提交即自动触发抓取，无需 Token；
- 提交前系统自动跑单元测试校验配置合法性。

### GitHub Token 申请参考（方法 4.1 需要）
1. GitHub 右上角头像 → `Settings` → 最底部 `Developer settings` → `Personal access tokens` → `Fine-grained tokens` → `Generate new token`。
2. `Repository access` 选 `Only select repositories` → 勾选你的监控仓库。
3. `Permissions → Repository permissions` 里将 **Contents** 和 **Actions** 都设为 **Read and write** → 生成并立即复制保存 `github_pat_...`（只显示一次）。
4. 经典 Token（Tokens classic）则勾选 `repo` 和 `workflow` 两个权限域。

---

## 5. 微信推送配置详解

本项目支持 **PushPlus** 和 **企业微信群机器人** 两个通道，可单独启用或同时启用：

### 5.1 PushPlus（推送到个人微信，最推荐个人用）
1. 浏览器打开 [https://www.pushplus.plus](https://www.pushplus.plus)，用微信扫码登录。
2. 在「一对一推送」页面复制 **Token**（形如 32 位字符串）。
3. 按使用场景二选一配置（也可以都配）：
   - **云端 GitHub Actions**：仓库 `Settings → Secrets and variables → Actions → New repository secret` → Name 填 `PUSHPLUS_TOKEN`，Secret 粘贴 Token。
   - **本地运行**：本地控制台「规则与推送」填写保存（写入 `.local_secrets.json`），或设置系统环境变量 `PUSHPLUS_TOKEN`。

### 5.2 企业微信群机器人（推送到企业微信群）
1. 在企业微信群右上角 `…` → `群机器人` → `添加` → 复制 Webhook 地址（`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...`）。
2. 云端 Secret 名填 `WECOM_WEBHOOK`；本地可在控制台填写或设环境变量 `WECOM_WEBHOOK`。

### 5.3 推送降噪与合并规则（避免被消息轰炸）
- **单次抓取最多合并发 1 条微信**：普通提醒（低于目标价、临近心理价、降价、恢复有票）、失联健康告警、晨报、周报如果同一轮触发，会合并成一条富文本消息发出（按各通道支持的 markdown/html 格式适配），每条航线/日期提醒附带直达该详情页的链接。
- **去重**：同一航线同一天同一类型提醒有去重保护；「恢复有票」仅在之前跟踪为无直飞报价、本次重新出现直飞报价时触发一次。
- **最小间隔与免打扰**：普通提醒受 `rules.push_min_interval_min`（分钟）间隔护栏约束，被拦截的提醒仍会记录到网页看板「最新提醒」里，不丢信息；免打扰时段 `quiet_hours`（默认 23 点–次日 7 点）不发微信。

---

## 6. 抓取频率与 Cron 自定义

当前 `.github/workflows/update.yml` 内置的定时表达式为：
```yaml
schedule:
  - cron: "9,39 0-15 * * *"   # UTC 00:09~15:39 → 北京时间 08:09~23:39，每半小时一次
  - cron: "19 16-23 * * *"    # UTC 16:19~23:19 → 北京时间 00:19~07:19，每小时一次
```
- **时区换算**：GitHub Actions 的 `cron` **一律按 UTC（世界标准时间）执行**，不受仓库所在地或夏令时影响；中国标准时间为 UTC+8 且全年无夏令时，换算规则是「北京时间 − 8 小时 = UTC」。改频率时注意跨日进位。
- **分钟避开整点**：故意用 `9,39` 而不是 `0,30`，因为 GitHub 官方建议避开整点/半点高峰，整点定时任务排队延迟更长。
- 想让白天抓得更密或更稀疏（例如每小时一次）：把第一条改为 `"9 * * * *"`（UTC 每小时第 9 分，对应北京每小时 `:09` 分）等。**不建议小于 15 分钟一次**，频繁请求既可能延迟，也更容易触发接口风控。

---

## 7. 常见问题排查 FAQ

### Q1：Fork 后等了半小时，看板一直没有自动更新？
按 GitHub 官方规则，**Fork 仓库的定时（schedule）工作流默认处于禁用状态**，直到你手动启用或手动触发过它。请到仓库 `Actions` 页面启用工作流，并先手动点一次 `Run workflow` 跑通。此外 GitHub 对长期无活动的公开仓库，超过 60 天仓库无 commit 也可能自动暂停 schedule，但本项目的定时抓取本身会定期产生数据 commit（有数据变动时），一般不会触发闲置停用。

### Q2：`Actions` 运行时 `Run tests` 或 `git push` 失败，提示 `403 Resource not accessible by integration`？
去 `Settings → Actions → General → Workflow permissions` 确认已改为 **Read and write permissions**，改完到失败的那次运行点 **Re-run jobs** 重跑即可。

### Q3：网页打开是 `404 There isn't a GitHub Pages site here.`
去 `Settings → Pages` 检查 Source 是否设为 **Deploy from a branch**，分支是不是 `main`、目录是不是 **`/docs`**（选成根目录 `/ (root)` 也能找到根目录文件，但本项目静态站在 `/docs` 下，必须选 `/docs`）。选好后等 2 分钟再访问 `https://<用户名>.github.io/<仓库名>/`（注意末尾仓库名拼写和大小写）。

### Q4：我已经改了 `config.json` 的航线，为什么网页上还是旧航线？
1. 看 `Actions → update-prices` 是否跑完（改 `config.json` 的提交会触发，但如果有别的新提交连发，前面未跑完的运行可能因 `concurrency: cancel-in-progress: true` 被取消，由最新一次取代——这是正常的，看最新一次是否绿勾）。
2. 浏览器可能缓存了旧页面/旧 Service Worker：点页面右上「刷新」图标，或电脑按 `Ctrl + F5` 强制刷新。

### Q5：本地控制台「发送测试推送」成功，但 GitHub 云端从来不发微信？
你配的是本地密钥（`.local_secrets.json`），云端 Actions 读的是仓库 `Secrets → Actions` 里的 `PUSHPLUS_TOKEN` / `WECOM_WEBHOOK`，两者互不通用。去仓库 Secrets 配置即可。另外推送内容里「查看完整看板」跳转到了模板作者网址的话，就是忘了改 `config.json` 里的 `site_url`。

### Q6：日志出现「[防风控退避] 接口处于冷却期」「该源跳过」或某平台没数据？
- 某数据源（同程或携程）出现限流/风控异常时会进入冷却期（默认基础 30 分钟起），冷却期间自动跳过该源、优先用另一个正常数据源出结果，冷却结束自动恢复。
- 缓解办法：不要调短抓取间隔到过高频率、不要同时启用过多航线（建议 6~10 条以内）；本地控制台可查看当前冷却剩余分钟数。

### Q7：我 Fork 后改了自己的 `config.json`，作者以后发布新功能，我点「Sync fork」同步会不会冲突？
如果新版本更新中没改 `config.json`，直接 `Update branch` 一键同步不会有任何冲突；如果新版本也改了 `config.json`（例如新增默认规则字段），GitHub 会提示 `config.json` 合并冲突。推荐处理方式：
- 点冲突文件选择「手动合并/Resolve conflicts」：保留你自己的 `monitor_window`、`routes` 和航线心理价，同时把新版本新增的 `rules` 默认键合并进来；
- 同步前可以先把当前 `config.json` 内容复制存到本地记事本备份，同步冲突时参考备份改回你自己的日期和航线，保留新增的字段即可，代码测试会自动验证格式。

### Q8：心理价设 1000，为什么页面含税总价 1100 它也提醒 / 裸票 980 它没提醒？
云端微信提醒的「心理价」比的是**直飞裸票价**（`it["price"]`，即页面报价上「裸票 ¥xxx」那个数字），不包含机建燃油 `surcharge` 和接驳费 `connect_cost`，且中转航班报价不参与目标价提醒。想看「含税总价低于多少」请按裸票 + 你的机建燃油自行换算后设置 `below_price`。

### Q9：这个工具能直接买机票或查往返套票吗？
不能也不会自动下单（刻意不做抢票/自动下单功能）。抓取的是各日期单程报价；看板上的「往返日期组合热力图」是用去程、返程两段单程含税+接驳总价相加做参考估算，最终购买请以平台实时价格与规则为准。
