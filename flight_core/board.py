# -*- coding: utf-8 -*-
"""把 data.json 内联进看板 HTML，生成双击即可打开的本地离线看板。"""
from __future__ import annotations

import json
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def render_inline_board(data=None, docs_dir=None, out_path=None):
    docs = Path(docs_dir) if docs_dir else (PACKAGE_DIR.parent / "docs")
    if data is None:
        data = json.loads((docs / "data.json").read_text(encoding="utf-8"))
    html = (docs / "index.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    inject = f"<script>window.__INLINE_DATA__ = {payload};</script>\n<script>"
    if "<script>" not in html:
        raise RuntimeError("docs/index.html 中未找到 <script> 入口")
    out_html = html.replace("<script>", inject, 1)
    target = Path(out_path) if out_path else (docs / "local.html")
    target.write_text(out_html, encoding="utf-8")
    return target
