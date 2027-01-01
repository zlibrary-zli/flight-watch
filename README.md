# 飞比 flight-watch · 个人机票价格监控与比价看板

[![更新工作流](https://github.com/zlibrary-zli/flight-watch/actions/workflows/update.yml/badge.svg)](https://github.com/zlibrary-zli/flight-watch/actions/workflows/update.yml)
![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![依赖](https://img.shields.io/badge/第三方依赖-0-brightgreen)

基于 **同程 + 携程** 双数据源的轻量机票监控工具：**纯 Python 标准库编写、零第三方依赖**。既可以托管在 **GitHub Actions + GitHub Pages** 上 7×24 小时免费自动抓取与推送（电脑关机也能跑），也可以下载到 **Windows / macOS / Linux 本地一键运行**。

> 不自动下单、不抢票、不绕过验证码、不做重型框架。只做安静看票价、到点提醒你、把历史波动画给你看。

---

## 效果预览

- **比价矩阵与长期波动图**：多航线 × 多日期价格矩阵，左侧带 ¥ 价格刻度的裸票价长期波动图（持续累积、不按最近几次截断）。
- **移动端自适应看板**：手机浏览器直接打开，支持白天 / 夜间模式、一键只看直飞或直飞+中转混比。
- **航班详情与参考建议**：同程 / 携程分平台报价对比、起飞时段筛选、近 60 天价格分位与参考建议、历史逐航班快照明细。
- **本地可视化控制台**：四页签管理时间窗口、出发地/目的地航线、接驳成本、提醒规则、推送密钥与本地定时任务。

<!-- 将截图放到 docs/screenshots/ 目录后，去掉下面这段的 <!-- --> 注释即可显示图片：
## 截图

| 比价矩阵与长期波动图 | 单日详情与平台报价 |
| --- | --- |
| ![主看板](docs/screenshots/board-main.png) | ![航班详情](docs/screenshots/day-detail.png) |

![本地控制台](docs/screenshots/local-console.png)
-->

---

## 核心功能

| 模块 | 功能说明 |
|---|---|
| 双源比价 | 同程 + 携程双数据源；支持「只看直飞 / 直飞·中转都可」切换；携程推断直飞自动标「直飞待核」提醒核对 |
| 时间 / 地点灵活改 | 中文城市名或三字码直接输入；支持新增/停用/删除航线、加返程、窗口顺延/改未来 N 天；支持网页在线提交到 GitHub 自动重抓 |
| 多出发地门到门比价 | 支持比较异地机场出发（如广州/深圳） vs 本地机场，计入接驳路费与接驳说明，算真实门到门总价 |
| 起飞时段筛选 | 全部 / 舒适（7–20:30 出发）/ 白天（6–18 点）/ 自定义时段（含跨零点），矩阵、详情、波动图、CSV 同步过滤 |
| 价格历史与波动 | 裸票价长期波动图（左侧 ¥ 轴、不限次数）、逐航班历史快照、60 天价格分位与周低参考、往返日期组合热力图 |
| 微信提醒闭环 | PushPlus（个人微信）与企业微信群机器人双通道；低于目标裸票价、临近心理价预提醒（默认 5%）、较上次降价/涨幅、恢复有票提醒、抓取失联健康告警、晨报/周报 |
| 推送体验 | 单次运行最多合并发 1 条微信（降噪）；每条提醒附 `?open=` 直达链接，点开直接弹出对应航线那天详情；23:00–07:00 夜间免打扰 |
| 导出与体验 | 21 列增强 CSV 导出（UTF-8 BOM 防乱码、附深链）、暗色模式记忆、航线专属心理价云端同步、历史库移出 Pages 目录加速手机加载 |

---

## 两种使用方式（任选其一，也可同时用）

| 方式 | 适合谁 | 优点 | 成本 |
|---|---|---|---|
| **A. GitHub 云端挂机版**（推荐） | 想手机随时看、希望自动定时抓取推送 | Fork 后 5 分钟搭好；电脑关机也定时抓；自带 HTTPS 网址 | 完全免费（公开仓库） |
| **B. 本地电脑运行版** | 想在本机可视化改配置、即时抓取、看详细 SQLite 明细 | 双击启动控制台、改完立即本地抓取、可配 Windows 计划任务 | 免费，需电脑开着才定时 |

---

## 方式 A：5 分钟部署到你的 GitHub（Fork 挂机版）

> 首次Fork后最重要的一件事：**GitHub 上 Fork 出来的仓库默认会停用「定时任务」**，并且需要手动开启 Pages 和写权限。按下面 6 步走就能跑通：

### 第 1 步：Fork 本仓库
点本页右上角 **Fork** 按钮，创建一个属于你的公开仓库（名字保持 `flight-watch` 最省事，也可自定义）。

### 第 2 步：开启 GitHub Pages
进入你 Fork 后的仓库 → **Settings → Pages**：
- **Source** 选 **Deploy from a branch**；
- **Branch** 选 **`main`**，右侧文件夹选 **`/docs`** → 点 **Save**。

等 1~2 分钟，你的看板网址就是 `https://<你的用户名>.github.io/<仓库名>/`。

### 第 3 步：允许 Actions 写回仓库数据
进入 **Settings → Actions → General**，拉到最下面 **Workflow permissions**：
- 选 **Read and write permissions** → 点 **Save**。

（不开这一步，机器人抓完数据无法提交 `docs/data.json` 回仓库。）

### 第 4 步：改两处属于你的配置
打开仓库根目录的 `config.json`，点右上角铅笔编辑：
1. 把 `"site_url"` 改成你刚开启的 Pages 地址（微信推送里「查看完整看板」按钮跳转用）：
   ```json
   "site_url": "https://<你的用户名>.github.io/<仓库名>/"
   ```
2. 把 `monitor_window` 和 `routes` 改成你想监控的日期和航线（支持直接填中文城市名，如 `"from": "北京"`、`"to": "成都"`，会自动解析成三字码）：
   ```json
   "monitor_window": { "begin": "2027-05-01", "end": "2027-05-05" }
   ```
   修改完成后点 **Commit changes**。推送 `config.json` 会自动触发一次抓取。

### 第 5 步：启用并手动触发一次 Actions
1. 点仓库顶部 **Actions** 标签 → 若提示工作流未启用，点击启用；左侧选择 **`update-prices`**。
2. 点右侧 **Run workflow** → 直接点绿色 **Run workflow**（也可临时填日期/出发地参数试跑，详见 [DEPLOY.md](DEPLOY.md#手动-run-workflow-临时试抓参数)）。
3. 等 2~5 分钟，该运行变成绿色勾后，再打开你的 Pages 网址，看到右上角数据更新时间即为成功。

### 第 6 步：配置微信推送（可选，不配则只更新网页）
仓库 **Settings → Secrets and variables → Actions → New repository secret** 添加：

| Secret 名称 | 内容 | 获取方式 |
|---|---|---|
| `PUSHPLUS_TOKEN` | PushPlus 令牌 | 打开 [pushplus.plus](https://www.pushplus.plus) 微信扫码登录，复制个人 Token |
| `WECOM_WEBHOOK` | 企业微信机器人 Webhook | 企业微信群 → 添加群机器人 → 复制完整 Webhook 地址（可选） |

两个可只配一个，也可都配。配好后下一次抓取自动生效，无需重启。

> **更多进阶内容**：Cron 频率自定义、`workflow_dispatch` 临时试抓、Token 在线改配置、Fork 后如何同步新版本而不丢自己的配置、常见报错对照表，全部见 **[详细部署与配置手册 DEPLOY.md](DEPLOY.md)**。

---

## 方式 B：在本地电脑一键运行

**环境要求**：Python **3.10 及以上**（只用标准库，无需 `pip install` 任何东西）。

### Windows（一键）
1. 下载 ZIP 解压或 `git clone` 本仓库。
2. 双击根目录的 **`启动机票监控.bat`**，自动启动本地控制台并打开浏览器（默认 `http://127.0.0.1:8765`）。
   - 其余小脚本：`run_watch.bat` 手动抓一次、`open_report.bat` 打开本地报告页。

### macOS / Linux（或任意系统命令行）
```bash
# 启动本地 Web 控制台（--port 可换端口，--no-browser 不自动开浏览器）
python3 app.py

# 或不启动界面，直接命令行抓一次并刷新 docs/data.json 与本地历史
python3 web_fetch.py
```

### 本地使用小贴士
- **改配置立即生效**：本地控制台「时间与地点」页改航线、接驳成本、方案 → 点「保存全部修改」写入本地 `config.json` → 点「立即抓取最新票价」。本地修改**不会自动同步到 GitHub**。
- **本地推送密钥与云端分开**：本地密钥存在项目根目录的 `.local_secrets.json`（已被 `.gitignore` 忽略，不会上传），也可用环境变量 `PUSHPLUS_TOKEN` / `WECOM_WEBHOOK`。
- **本地定时抓取**：Windows 可在控制台「运行与部署」开启系统计划任务（基于 `scheduled_fetch.py`），或由系统计划任务定时调用 `python web_fetch.py`。
- **本地数据位置**：结构化 SQLite 明细库在 `data/prices.db`，长历史在 `data/history.jsonl`（只保留当前配置启用的航线）。

---

## 常用配置速查

核心配置集中在根目录 `config.json`，完整字段字典见 [DEPLOY.md · 配置参数表](DEPLOY.md#3-configjson-完整字段说明)。

- **日期窗口**：`monitor_window.begin` / `monitor_window.end`（`YYYY-MM-DD`，跨度最长 366 天，过去的日期自动对齐到今天）。`query.end_date` 可填 `"auto"` 自动跟随窗口结束日。
- **航线列表**：`routes` 数组。每条支持：
  - `from` / `to`：三字码（`ZUH`）或中文城市名（`珠海`）；`enabled: true/false` 控制是否抓取；
  - `surcharge`：机建燃油参考费用（默认 `200`，用于换算含税总价）；`connect_cost` / `connect_note`：接驳路费与说明；
  - `below_price`：该航线专属目标裸票价（留空继承 `rules.below_price`）。
- **提醒规则**：`rules` 对象，常用字段：
  - `below_price`（默认 `1000`）：全局目标**裸票价**阈值，中转价不参与提醒；
  - `flight_mode`：`direct`（默认只看直飞）或 `all`（含中转）；
  - `near_target_pct`（默认 `0.05`）：高于心理价多少比例内预提醒，`0` 关闭；
  - `daily_digest_time`（默认 `"08:00"`，留空 `""` 为非免打扰首次抓取即晨报）、`weekly_digest`（默认 `true`）、`weekly_digest_day`（1=周一，默认 `1`）、`weekly_digest_time`（默认 `"09:00"`）；
  - `stale_alert_hours`（默认 `3` 小时）与 `stale_alert_interval_hours`（默认 `6` 小时）：抓取失联健康告警与最小间隔；
  - `push_min_interval_min`（0~720 分钟，普通提醒最小推送间隔；晨报/周报/失联告警不受此间隔压制）。
- **免打扰**：`quiet_hours: [23, 7]` 表示 23:00 至次日 07:00 不推送普通提醒与晨报周报。

---

## 改监控时间与地点的 4 个入口（部署后）

1. **线上网页看板直接改**：Pages 右上角「设置 → 监控时间与地点」→ 填 GitHub Token 点「提交时间与地点并立即抓取」（需 Token 有 `Contents` 和 `Actions` 读写权限），1~3 分钟生效。
2. **本地控制台改**：「时间与地点」页可视化编辑保存到本地 `config.json` 并立即抓取。
3. **GitHub 手动 Run workflow 临时试抓**：支持 `begin_date` / `end_date` / `from_city` / `pairs` 临时参数，不改 `config.json`（下一轮定时抓取恢复正式配置）。
4. **直接编辑 `config.json`**：在 GitHub 网页改完提交，自动触发重新抓取。

---

## 项目目录结构

```text
flight-watch/
├── app.py                      # 本地 HTTP 控制台服务入口（纯标准库 http.server）
├── web_fetch.py                # 抓取主程序：请求、防风控节流退避、落盘、历史迁移、提醒与推送
├── scheduled_fetch.py          # 本地计划任务调用封装
├── config.json                 # 监控窗口、航线、提醒规则等全部配置
├── flight_core/                # 核心业务深模块（与入口解耦，便于测试与复用）
│   ├── config.py               #   配置规范化、城市名→三字码、校验与提示
│   ├── rules.py                #   价格分类、心理价/临近心理价、晨报周报、深链等纯函数规则
│   ├── service.py              #   本地历史、趋势、航班明细查询服务
│   └── airports.py             #   内置城市/机场代码库与解析
├── web/
│   └── console.html            # 本地控制台前端（四页签 SPA）
├── docs/                       # GitHub Pages 发布目录（建议仓库内只保留轻量网页与当日数据）
│   ├── index.html              #   线上看板单文件前端（自适应桌面/手机，内嵌 SVG 图表）
│   ├── sw.js / manifest.webmanifest
│   ├── data.json / alerts.json #   Actions 自动生成的最新票价与提醒（勿手改）
│   └── history.jsonl           #   运行时首跑会自动迁移到 data/ 并删除
├── data/                       # 运行期数据目录（history.jsonl 入库跟踪，其余忽略）
├── .github/workflows/update.yml# GitHub Actions 定时抓取与自动提交工作流
├── tests/                      # 单元与集成测试（标准库 unittest）
└── 启动机票监控.bat             # Windows 一键启动脚本
```

### 测试与自检
拉下代码后可随时运行测试套件（无需联网，全部 mock 接口）：

```bash
python -m unittest discover -s tests
```

---

## 技术特点与安全设计

- **零依赖纯标准库**：不用装第三方包、不需要 Docker、不需要数据库服务，本地或 GitHub Ubuntu Runner 上开箱即跑。
- **防风控礼貌抓取**：内置随机间隔节流（默认 1.5~3.5 秒）、限流/异常自动指数退避冷却，被风控时优先使用另一可用数据源。
- **测试不污染真实数据**：测试自动隔离历史库与输出目录；云端抓取前自动跑全量单元测试，配置格式错误不会写坏线上数据。
- **历史库瘦身与迁移**：历史记录存到仓库 `data/history.jsonl`（移出 Pages 发布目录），只保留当前配置启用的航线，手机打开 Pages 更快。
- **密钥隔离**：`.local_secrets.json`、个人方案目录 `profiles/`、`config.json.bak` 均已列入 `.gitignore`。

---

## 许可与品牌说明

- 「飞比（FlightWatch）」为本项目的独立品牌与产品名称，仓库代码、网页看板与本地控制台采用统一的设计系统与交互规范。


## 免责声明

- 本项目仅用于个人学习与票价信息聚合展示。机票价格与余票随时变动，**所有价格、税费与退改签规则以购票平台实时页面为准**，不构成任何购票、投资或消费建议。
- 请勿将抓取频率调得过高以免对数据源造成压力或触发风控；建议同时启用航线控制在合理数量内。
- 作者不对因网络波动、接口变更、风控限流导致的漏抓、误提醒或价格差异承担责任。
