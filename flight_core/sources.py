# -*- coding: utf-8 -*-
"""同程 + 携程网络抓取适配器。只在边界处做 HTTP 请求与 JSON 解析。"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.request
from datetime import date

from .rules import parse_price, week_cn, ctrip_date_ms

TONGCHENG_API = "https://www.ly.com/flights/api/getpricecalendar"
CTRIP_API = ("https://m.ctrip.com/restapi/soa2/15380/bjjson/"
             "FlightIntlAndInlandLowestPriceSearch")
# 携程 H5 会话参数：从真实页面请求中抓取；若失效，脚本会明确报"抓取失败"
CTRIP_CID = "09031067315704423432"
CTRIP_SESSION = "b8e5fed-8a5b-436b-825a-199debca49ce"
CTRIP_VID = "1795746728273.b458PdcktgR9"
CTRIP_VERSION = "2026.11.26"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def polite_sleep(min_s=1.5, max_s=3.5):
    """航线/接口请求之间的随机礼貌间隔，降低同程/携程手机接口风控概率。

    单元测试可设环境变量 FW_DISABLE_THROTTLE=1 跳过真实等待；返回实际休眠秒数。
    """
    if os.environ.get("FW_DISABLE_THROTTLE") == "1":
        return 0.0
    lo = max(0.0, float(min_s or 0))
    hi = max(lo, float(max_s if max_s is not None else lo))
    delay = random.uniform(lo, hi) if hi > lo else lo
    if delay > 0:
        time.sleep(delay)
    return delay


def cooldown_remaining_sec(state, source, now_ts):
    entry = (state or {}).get(source) or {}
    try:
        until = float(entry.get("cooldown_until") or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, until - now_ts)


def source_cooldown_snapshot(state, now_ts):
    """返回当前仍在冷却中的 {source: 剩余分钟数(向上取整)}。"""
    import math
    out = {}
    for source in ("tongcheng", "ctrip"):
        rem = cooldown_remaining_sec(state, source, now_ts)
        if rem > 0:
            out[source] = max(1, math.ceil(rem / 60.0))
    return out


def update_source_cooldown(state, source, ok, now_ts, base_min=30, max_min=240):
    """根据一次抓取运行中某数据源的总体成败更新退避状态（纯函数返回新 state，不改入参）。

    规则：整体失败（该源本次所有尝试均失败）记 consec_fail+1；连续失败满 2 次起进入冷却，
    冷却时长 base_min * 2^(n-2) 分钟、封顶 max_min；只要本次成功就清零退避。
    """
    import copy as _copy
    s = _copy.deepcopy(state or {})
    entry = dict(s.get(source) or {})
    if ok:
        s[source] = {"consec_fail": 0, "cooldown_until": 0}
        return s
    n = int(entry.get("consec_fail") or 0) + 1
    cooldown_min = 0
    if n >= 2:
        cooldown_min = min(base_min * (2 ** (n - 2)), max_min)
    s[source] = {
        "consec_fail": n,
        "cooldown_until": (now_ts + cooldown_min * 60) if cooldown_min else 0,
    }
    return s


def post_json(url, payload, headers=None, timeout=25):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    h = {"Content-Type": "application/json;charset=utf-8", "User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_tongcheng(route, cfg):
    payload = {
        "StartPort": route["from"],
        "EndPort": route["to"],
        "QueryBegDate": date.today().isoformat(),
        "QueryEndDate": cfg["query"]["end_date"],
        "QueryType": 1,
        "travelTypes": [1],
        "flat": 1,
        "plat": 1,
        "isFromKylin": 1,
        "refid": "0",
    }
    headers = {"Origin": "https://www.ly.com", "Referer": "https://www.ly.com/flights/"}
    last_err = None
    for attempt in range(1, 4):
        try:
            data = post_json(TONGCHENG_API, payload, headers)
            if data.get("resCode") != 0:
                raise RuntimeError(f"resCode={data.get('resCode')} {data.get('resDesc')}")
            rows = (data.get("body") or {}).get("fzpriceinfos") or []
            print(f"  {route['label']} / 同程：返回 {len(rows)} 个有航班的日期", flush=True)
            return rows
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"  同程第 {attempt} 次请求失败：{e}", flush=True)
            time.sleep(2 * attempt)
    raise RuntimeError(f"{route['label']} / 同程抓取失败：{last_err}")


def _ctrip_head(cid=None):
    cid = cid or CTRIP_CID
    return {
        "cid": cid, "ctok": "", "cver": "", "lang": "01", "sid": "8888",
        "syscode": "09", "auth": "", "xsid": "",
        "extension": [
            {"name": "Flt_SubChannel", "value": ""},
            {"name": "mystery", "value": "MDkwMzEwNjczMTU3MDQ0MjM0MzIu"},
            {"name": "sessionId", "value": CTRIP_SESSION},
            {"name": "Flt_SessionId", "value": "1"},
            {"name": "vid", "value": CTRIP_VID},
            {"name": "pageName", "value": "FIRST"},
            {"name": "aId", "value": ""},
            {"name": "sId", "value": ""},
            {"name": "ouId", "value": ""},
            {"name": "sourceId", "value": ""},
            {"name": "exmktID", "value": ""},
            {"name": "env", "value": "h5"},
            {"name": "version", "value": CTRIP_VERSION},
            {"name": "platform.source", "value": "H5"},
            {"name": "aid"},
            {"name": "sid"},
            {"name": "protocal", "value": "https"},
            {"name": "flt_app_session_transactionId", "value": ""},
        ],
    }


def extract_ctrip_cid(set_cookie_headers):
    """从 Set-Cookie 头列表里提取携程会话参数 _fxpcqlniredt（cid）值（纯函数）。"""
    import re
    for raw in set_cookie_headers or []:
        m = re.search(r"(?:^|[;\s])_fxpcqlniredt=([^;\s,]+)", str(raw))
        if m:
            val = m.group(1).strip('"')
            if len(val) >= 8:
                return val
    return ""


def refresh_ctrip_cid(timeout=8):
    """会话参数失效时轻量访问携程移动首页，读取响应 Set-Cookie 里的新 cid；失败返回空串。"""
    req = urllib.request.Request("https://m.ctrip.com/", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_cookies = []
            if hasattr(resp.headers, "get_all"):
                raw_cookies = resp.headers.get_all("Set-Cookie") or []
            if not raw_cookies:
                raw_cookies = [v for k, v in resp.headers.items() if k.lower() == "set-cookie"]
            return extract_ctrip_cid(raw_cookies)
    except Exception:  # noqa: BLE001
        return ""


def fetch_ctrip(route, cfg):
    cid = os.environ.get("FW_CTRIP_CID", "").strip() or CTRIP_CID
    payload = {
        "searchType": 1,
        "departNewCityCode": route["from"],
        "arriveNewCityCode": route["to"],
        "passengerList": [{"passengerCount": 1, "passengerType": "Adult"}],
        "grade": 1,
        "calendarSelections": [{"selectionType": 8, "selectionContent": ["1"]}],
        "startDate": date.today().isoformat(),
        "flag": 0,
        "channelName": "MobileH5",
        "lowPriceExtendInfo": [],
        "head": _ctrip_head(cid),
    }
    headers = {"Origin": "https://m.ctrip.com",
               "Referer": "https://m.ctrip.com/html5/flight/taro/first"}
    last_err = None
    refreshed = False
    for attempt in range(1, 4):
        url = (f"{CTRIP_API}?_fxpcqlniredt={cid}"
               f"&x-traceID={cid}-{int(time.time() * 1000)}-{random.randint(100000, 999999)}")
        payload["head"] = _ctrip_head(cid)
        try:
            data = post_json(url, payload, headers)
            ack = (data.get("responseStatus") or {}).get("Ack")
            if ack != "Success":
                raise RuntimeError(f"Ack={ack}")
            rows = []
            for item in data.get("priceList") or []:
                d = ctrip_date_ms(item.get("departDate"))
                p = parse_price(item.get("price"))
                if not d or p is None:
                    continue
                rows.append({
                    "flydate": d, "week": week_cn(d), "price": p,
                    "flightno": "", "flytime": "", "arrtime": "", "discount": None,
                })
            print(f"  {route['label']} / 携程：返回 {len(rows)} 天价格", flush=True)
            return rows
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"  携程第 {attempt} 次请求失败：{e}", flush=True)
            if attempt < 3 and not refreshed:
                refreshed = True
                new_cid = refresh_ctrip_cid()
                if new_cid and new_cid != cid:
                    cid = new_cid
                    print("  携程：已自动从移动首页刷新会话参数 cid 并重试", flush=True)
            time.sleep(2 * attempt)
    raise RuntimeError(f"{route['label']} / 携程抓取失败：{last_err}")
