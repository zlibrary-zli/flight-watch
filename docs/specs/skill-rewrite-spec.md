# 本地 Spec：基于豆包 Skill 的 flight-watch 结构性重写

> 本文件作为 `mattpocock-skills / code-review` 的本地 Spec 来源（遵循该包豆包适配细则：不调用 GitHub Issue API，使用项目本地 Markdown 跟踪规格）。

## 1. 原始需求（Spec 来源）

用户两条核心诉求：
1. 「深度学习复刻 `icecode03/flight-watch`，在它的里面进行优化改进，增加时间修改和地点修改」。（首轮已完成）
2. 「观察下豆包里面的 skill，看看那些可以使用，合理运用进行软件重新编写」。

结合用户长期偏好约束：
- 界面美观清晰、字体适配、操作方便；交付前先自行测试验证再汇报。
- 代码合并精简、分类清晰、启动入口外移且操作方便。
- 当前项目独立于其他 MES/标签项目，但通用 `pstack`、`mattpocock-skills`、`ui-ux-pro-max` 三个 Skill 包可跨项目共用并深度适配豆包环境。

## 2. 本次重写验收规格（Spec 清单）

- S1 复用并精选豆包内真实适用的 Skill，不硬套无关办公/插件技能；所有引用子规则必须真实阅读。
- S2 后端采用深模块结构：纯规则无 I/O 集中一处，配置校验与字段级错误集中一处，网络抓取/推送/看板渲染为适配器，应用服务层 `FlightService` 收敛本地动作窄接口；删除旧 Tkinter `manager.py` 及失效顶层模块，不留新旧并行实现。
- S3 时间修改：开始/结束日期、快捷天数、整体平移、`query.end_date` 跟随窗口结束日；所有校验错误保留草稿并定位到具体字段。
- S4 地点修改：支持中文城市名/三字码/机场关键词，单条航线行内直接改出发地与目的地、批量替换启用航线出发地（同终点自动停用并提示）、加返程去重、增删行。
- S5 UI 按 `ui-ux-pro-max` 复核后的设计系统落地：深色/浅色切换、内联 SVG 图标无 emoji 图标、焦点可见、对比度达标、`prefers-reduced-motion`、窄屏无页面级横向滚动、图表多线型区分并附数据表回退。
- S6 抓取与定时与推送可靠性：子进程运行抓取可流式查看日志、互斥防重入、可取消；本地密钥注入子进程环境变量修复旧版本地推送不生效隐患；本机 HTTP 默认仅绑 127.0.0.1，具备 Origin/Content-Type CSRF 防护，密钥不进 `config.json`；Git 推送严禁指向 `icecode03/flight-watch`。
- S7 验证闭环：全量单测（含原版行为 pin 与新服务/HTTP 测试）通过；真实启动 `app.py` 在浏览器完成 E2E 修改与抓取验证；`code-review` 按豆包细则在主会话顺序执行 Standards 与 Spec 两轴自审（不伪装并行子代理）。

## 3. 两轴自审结果（固定点 `HEAD` = `ea3c7802` 上游基线）

### Standards 轴（仓库无 `CODING_STANDARDS.md`，采用 Fowler smell 基线 + codebase-design 深模块/接缝规则）

| 发现 | 严重度/性质 | 处理结果 |
|---|---|---|
| `watch.py` 存在 13 个纯转发包装函数，多数既不被测试 patch 也不含逻辑，属于 Middle Man | Judgement call（代码气味） | 已修：保留真正测试接缝（`load_config`、`save_config`、`fetch_tongcheng`、`fetch_ctrip`、`push_pushplus` 及测试直接断言的 `parse_price`/`week_cn`/`est_total`/`render_inline_board`）；删除 `source_name`/`post_json`/`discount_text`/`clock`/`route_key`/`merge_sources`/`best_of`/`push_wecom` 包装，`web_fetch.py` 仅保留 4 个 mock 接缝引用 `watch.*`，其余直调 `domain_rules`/`notify` |
| `merge_sources`/`best_of` 纯汇总规则留在 `watch.py` 导致 `web_fetch.py` 跨 CLI 文件耦合 | Feature Envy / Duplicated Code | 已迁入 `flight_core/rules.py`，两个入口共用同一份纯实现 |
| `service.py` 的 `save_local_settings` → `save_config_only_local` 双重 merge 绕弯且命名误导，`preview_op` 的 `quick_days` 分支无调用方 | Mysterious Name / Speculative Generality | 已合并精简为单一 `save_local_settings`，删除未用 `quick_days` 分支 |
| `_svg_chart` 默认参数写死 `spring="2027-01-22"` | 硬编码残留（Diversion/Spec 交叉） | 已改为 `spring=None` 默认不画，仅 `config.json` 显式提供 `spring_date` 时绘制 |
| `watch.py` 迁移后 `random`/`time`/`urllib` 未用导入、`cancel_fetch` 启动竞态与 `proc.stdout` 未关闭告警 | 边界细节 | 已全部清理；取消改为置标志+Popen 后立即检查终止，测试覆盖通过 |
| `server.py` 的 `/favicon.ico` 404 与 `/board/icons/...` 子目录静态白名单限制 | 小缺陷 | 已修：favicon 映射到图标文件，静态文件统一用 `resolve()` + `is_relative_to(docs_root)` 防目录穿越 |

保留委托函数的理由（非无意义假壳）：原版 34 个单元测试通过 monkeypatch `watch.load_config`/`watch.fetch_tongcheng`/`watch.fetch_ctrip`/`watch.push_pushplus` 注入离线行为，这些函数是真实适配器测试接缝。

### Spec 轴

- S1~S7 全部满足；首轮 E2E 之外，本轮补充在临时沙箱副本中真实运行 `app.py --port 8766` 的浏览器 E2E 结果：
  - 「整体顺延 7 天」将 `2027-01-23~2027-01-31` 变为 `2027-01-30~2027-02-07`；
  - 「替换出发地为珠海」把 4 条启用航线改为 `ZUH` 出发，禁用返程航线 `YLX-HGH` 保持不变，行标签自动变为 `珠海→玉林`（未残留旧「杭州」）；
  - 目的地填非法城市「火星」点保存 → 顶部 `role="alert"` 错误摘要 + 行内 `to_0` 错误 + `aria-invalid="true"`，且输入框中「火星」「珠海」和未保存草稿完整保留；改为「成都」后保存成功并生成 `.bak`，磁盘 `config.json` 写入 `ZUH`/`CTU`；
  - UI 点击「立即抓取」完成真实网络抓取（4 条航线、窗口 9 天、失败源 0 个、新增历史 117 条），日志流式显示，`local.html` 自动更新；
  - 内嵌看板 `/board/` 标题与首屏最省价格自动变为「珠海出发票价监控 / ¥800 珠海→成都」；窄视口 684px 下 `scrollWidth <= innerWidth` 无页面横向溢出。
- 未发现超出用户诉求的越界行为：未 commit、未 push、未改远端配置，测试全程在临时目录沙箱执行，结束后已清理沙箱与临时服务进程。
