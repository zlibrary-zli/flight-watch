"""flight_core — 机票监控深模块包。

模块划分（按 codebase-design：小接口、深实现、真实接缝才做适配器）：
- airports  国内机场/城市目录（纯数据 + 解析）
- config    配置规范化与窗口/地点编辑（纯函数 + ConfigError 字段级错误）
- rules     直飞/中转判定、价格解析与涨跌阈值（纯函数，本地与网页抓取共用）
- sources   同程与携程网络抓取适配器（仅边界网络 I/O）
- notify    PushPlus / 企业微信推送适配器
- board     内联数据离线看板生成
- service   本地应用深模块 FlightService（配置、密钥、抓取进程、日志、定时）
- server    本地 HTTP 传输适配器（把 FlightService 暴露给控制台网页）
"""
