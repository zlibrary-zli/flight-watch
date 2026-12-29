# -*- coding: utf-8 -*-
"""推送渠道适配器（PushPlus 微信推送、企业微信群机器人）。"""
from __future__ import annotations

import json
import urllib.request


def push_pushplus(token, title, text):
    # 自动识别 Markdown 表格与 HTML 表格模板，同时保持 (token, title, text) 三参数签名兼容测试 mock
    if "<table" in text:
        tmpl = "html"
    elif "|---" in text.replace(" ", ""):
        tmpl = "markdown"
    else:
        tmpl = "txt"
    body = {"token": token, "title": title, "content": text, "template": tmpl}
    req = urllib.request.Request(
        "https://www.pushplus.plus/send",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "replace")


def push_wecom(webhook, text):
    body = {"msgtype": "markdown", "markdown": {"content": text}}
    req = urllib.request.Request(
        webhook, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", "replace")


def push_wecom_markdown(webhook, title_text, body_text):
    """企微 markdown 支持标题与正文，合并后走标准 markdown 消息。"""
    return push_wecom(webhook, f"### {title_text}\n{body_text}")
