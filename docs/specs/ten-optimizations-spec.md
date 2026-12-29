# 10 项进阶优化 Spec 与两轴自审记录

固定点：`HEAD`（上游基线 `ea3c7802c42708a6d6222e2dc0a93eb753606a8b`）+ 未跟踪/已修改文件。
边界：主会话顺序审 Standards 与 Spec 两轴（不伪装并行子代理）；绝不 push 到 `icecode03/flight-watch`。

## 一、Spec（10 项逐项验收口径）

| # | 项目 | 实现接口与位置 | 默认行为与边界 |
|---|---|---|---|
| 1 | 多出发地比价组 | `config.build_compare_group`；`preview_op` `op="compare_group"`（`origins/dest/replace`）；Planner「多出发地比价组」卡 | 中文/三字码混输、逗号/空格分隔、同航线对去重、同目的地保留已有参数；`replace=False` 默认追加合并 |
| 2 | 接驳模板与门到门总价 | `config.DEFAULT_TRANSFER_TEMPLATES`、`normalize_transfer_templates`、`apply_transfer_templates`、`transfer_template_for`；`preview_op` `op="apply_transfer"`；Planner 模板表 | 默认 ZUH 0、CAN 100、SZX 80、MFM 130、HKG 200 元，可在界面/JSON 改；门到门总价 = 裸票 + 机建燃油 + 接驳；新增航线与比价组自动带模板成本 |
| 3 | 抓取防风控节流与退避 | `sources.polite_sleep`、`update_source_cooldown`、`cooldown_remaining_sec`、`source_cooldown_snapshot`；`web_fetch` 主循环读写 `DOCS/source_cooldown.json` | `fetch_policy.polite_min_s=1.5`、`polite_max_s=3.5` 秒随机间隔；某源**整轮全败**记 1 次失败，连续第 2 次整轮全败起冷却 30→60→120 分钟，封顶 240 分钟，成功一次即清零；冷却中自动跳过该源且**不计入 `health.failed` 误报**，写入 `data.json` 的 `cooldown` 并在网页看板/控制台提示；单测设 `FW_DISABLE_THROTTLE=1` 免等待 |
| 4 | 历史价格分位与低分位提醒 | `rules.price_percentile`、`rules.match_low_percentile`；`web_fetch` 给每天写入 `pct_rank/hist_low/diff_low` 与航线 `pct_min`；新增提醒 kind `low_pct`；`docs/index.html` 标签/文案/买入建议理由 | 分位 = 历史快照报价中严格低于当前价的比例(%)，**0% 最便宜**；少于 5 个样本返回 None 不误导；`rules.alert_percentile` 默认 20；沿用 `low_min_cover_days`（默认 7 天覆盖）与 `(route,date,kind)` 去重 |
| 5 | 往返日期组合热力图 | `FlightService.roundtrip_matrix`；`GET /api/matrix?o=&d=`；Overview「往返日期组合热力图」卡 | 行列取已抓取的 `O→D`、`D→O` 日期，仅 `返程日期 >= 去程日期` 计算门到门往返总价相加；高亮最优 `best`；缺航线时给「补齐往返航线 → 保存 → 立即抓取」一键链路（`ensure_roundtrip`）；可把选中的日期对直接写入草稿监控窗口并同步 `query.end_date` |
| 6 | Profiles 方案切换 | `FlightService.list_profiles/save_profile/load_profile/delete_profile`；`profiles/<name>.json`；`/api/profiles/save\|load\|delete`；顶栏下拉 + 原生 `<dialog>` | 方案名 1~40 字符且禁点号/路径符/控制符，解析后 `is_relative_to` 校验；保存方案同时把内容写入当前 `config.json` 并设 `active_profile`；有未保存草稿时切换弹确认；`profiles/` 加入 `.gitignore` 不随 git 上传；删除方案不影响当前生效配置 |
| 7 | 按抓取时间看走势 | `FlightService.chart_series(mode)`（`by_date` / `by_fetch`）；`GET /api/chart?mode=`；Overview 分段切换按钮 | `by_fetch` 读 `history.jsonl` 中窗口内直飞记录，按抓取自然日取当日最低门到门总价，最多展示近 30 个抓取日、最多 6 条航线；口径与 `by_date` 一致并附文字摘要 |
| 8 | 推送卡片化与降噪 | `notify.push_pushplus` 按内容自动选 `markdown/html/txt` 模板（保持 3 参数签名）；`web_fetch` 提醒与每日摘要输出 Markdown 表格；`rules.push_min_interval_min` | 表格含航线/日期/价格/说明与历史分位，超 10 条合并提示，`site_url` 非空附链接；`push_min_interval_min` 默认 **0（不开启）**，>0 时非每日摘要提醒在间隔内只记看板不发微信；免打扰与每日摘要原有语义不变 |
| 9 | Actions 频率优化 | `.github/workflows/update.yml` | cron `"9,39 0-15 * * *"`（UTC），即北京时间 **08:09~23:39 每 30 分钟**，夜间停跑降风控，避开整点 GitHub 高负载；提交阶段追加提交 `docs/source_cooldown.json`（存在才 add，避免误提交大文件 `local.html`）；`Run tests` 与 `workflow_dispatch` 四参数保留 |
| 10 | 旧报表代码瘦身 | `watch.py` | 删除旧版 `report.html` 独立样式与 HTML 拼装（`CSS/KIND_LABEL/esc/_svg_chart/_route_section/_alerts_section/build_report/write_report`），保留 SQLite 历史库、文本汇总和测试依赖的 `render_inline_board` 薄包装；`cmd_once`/`cmd_report` 改为统一刷新 `docs/local.html`（无 `data.json` 时提示并安全返回 None）；`watch.py` 由 815 行降至约 576 行 |

**明确不做（保持边界）**：自动下单/抢票、打码平台绕过验证码、React/Docker 等重框架引入。

## 二、Standards 轴自审（Fowler 基线 + 深模块/边界纪律）

发现并当场修复：
1. **`ensure_roundtrip` 潜在 `KeyError`（被新增单测捕获的真实 bug）**：`build_route` 仅在显式传入时写 `connect_cost`，原 `preview_op` 在 `normalize_config` 前直接索引 `nr['connect_cost']`。已补默认 0 兜底，并由测试钉住。
2. **重复 I/O 读取**：`overview()` 连续两次调用 `_load_local()`，已改为局部变量 `loc` 一次读取复用。
3. **死存储（Dead Store）**：`console.html` 热力图窗口设置里的无意义自赋值行与 Profile 弹窗未使用的 `np` 变量已删除。
4. **注释残留草稿语 / 导入顺序**：`rules.price_percentile` 注释改为精确定义；`web_fetch.py` `import time` 归入标准库导入块。
5. **测试清理顺序**：HTTP 测试服务 `shutdown()` 与 `server_close()` 合并为单个 cleanup，消除 Windows 套接字关闭顺序竞态噪音。
6. **既有深模块边界未破坏**：纯逻辑（分位、冷却状态迁移、模板校验、比价组构造）留在无 I/O 的纯函数层；文件/网络/子进程仅在 `FlightService` / `web_fetch` / `sources` / `notify` 边界发生；`watch.push_pushplus` 三参数 mock 接缝与 `watch.load_config`/`fetch_tongcheng`/`fetch_ctrip` 均未破坏（58 个原测试零改动断言逻辑全部通过）。
7. **安全防护回归**：新增 `/api/profiles/*` 自动经过既有 `_guard_post`（Origin 本机同源 + `application/json` 校验 + 2MB 上限），单测断言 `text/plain` 返回 415；E2E 中一次无 JSON 头探测同样收到 415。

## 三、Spec 轴自审结论

- 10 项全部有对应界面入口与自动化测试断言，默认参数不破坏老用户习惯（推送最小间隔默认 0、比价组默认追加合并而非替换、低分位提醒复用 7 天覆盖门槛）。
- 历史分位与热力图口径均在界面上写明「0% 最低 / 越低越便宜」「门到门往返总价相加」，消除数字歧义。

## 四、验证证据

- `python -m unittest discover -s tests`：Python 3.13 与官方 Python 3.15 在第 5 轮扩展后均为 **92 tests OK**（58 原测试 + 19 新增测试，新增于 `tests/test_new_features.py`）。
- `node --check`：`web/console.html` 与 `docs/index.html` 提取的全部 `<script>` 内容语法通过。
- `docs/local.html` 已重新内联生成。
- 浏览器 E2E（`%TEMP%` 隔离沙箱，端口 50602，未触碰正式 `config.json` 与密钥）：
  - 热力图渲染 45 个有效格子，点击最优格后可启用「设为监控窗口」；
  - 切换到「按抓取日期」后 SVG 折线图与涨跌摘要正确渲染；
  - `<dialog>` 保存方案 `E2E春节比价` 成功并自动设为当前方案、草稿干净；
  - 「生成比价组」追加 `ZUH/CAN/SZX` 三条去成都航线，「套用模板」写入接驳成本 0/100/80；
  - 规则页设置 `推送最小间隔=45` 后点「保存全部修改」，磁盘 `config.json` 与接口 `/api/state` 均变为 45 且草稿恢复未脏状态；
  - 网页看板 `/board/` 渲染正常，注入 `low_pct` 提醒后 DOM 中正确显示「历史低分位」标签；测试标签页、沙箱进程与临时目录已全部清理。
