# -*- coding: utf-8 -*-
"""国内机场/城市三字码库与地点解析工具（纯标准库）。

支持用以下任意一种方式指定出发地 / 目的地：
  - 三字码：ZUH、hgh
  - 城市名：珠海、杭州、玉林
  - 机场名关键词：金湾、萧山、白云、桃仙
  - 拼音首字母：zh（珠海）、hz（杭州）—— 若有多条匹配，返回精确优先的结果
"""
from __future__ import annotations

# code: (城市名, 机场/常用别名, 拼音首字母)
AIRPORTS = {
    # 华北
    "PEK": ("北京", "首都机场", "bj jcg"), "PKX": ("北京", "大兴机场", "bj dxj"),
    "TSN": ("天津", "滨海机场", "tj bhj"),
    "SJW": ("石家庄", "正定机场", "sjz zdj"), "HDG": ("邯郸", "邯郸机场", "hd hd"),
    "TVS": ("唐山", "三女河机场", "ts snh"), "BPE": ("秦皇岛", "北戴河机场", "qhd bdh"),
    "ZQZ": ("张家口", "宁远机场", "zjk nyj"), "CDE": ("承德", "普宁机场", "cd pnj"),
    "TYN": ("太原", "武宿机场", "ty wsj"), "DAT": ("大同", "云冈机场", "dt ygj"),
    "YCU": ("运城", "关公机场", "yc ggj"), "CIH": ("长治", "王村机场", "cz wcj"),
    "LFQ": ("临汾", "尧都机场", "lf ydj"), "LLV": ("吕梁", "大武机场", "ll dwj"),
    "WUT": ("忻州", "五台山机场", "xz wts"),
    "HET": ("呼和浩特", "白塔机场", "hhht btj"), "BAV": ("包头", "东河机场", "bt dhj"),
    "DSN": ("鄂尔多斯", "伊金霍洛机场", "eeds yjlhj"), "HLD": ("呼伦贝尔", "海拉尔机场", "hlbe hlj"),
    "NZH": ("满洲里", "西郊机场", "mzl xj"), "CIF": ("赤峰", "玉龙机场", "cf ylj"),
    "TGO": ("通辽", "机场", "tl"), "HLH": ("乌兰浩特", "义勒力特机场", "wlht ylltj"),
    "XIL": ("锡林浩特", "机场", "xlht"), "WUA": ("乌海", "机场", "wh"),
    "RLK": ("巴彦淖尔", "天吉泰机场", "bynr tjt"),
    # 东北
    "SHE": ("沈阳", "桃仙机场", "sy txj"), "DLC": ("大连", "周水子机场", "dl zszj"),
    "CGQ": ("长春", "龙嘉机场", "cc ljj"), "HRB": ("哈尔滨", "太平机场", "heb tpj"),
    "YNJ": ("延吉", "朝阳川机场", "yj cycj"), "MDG": ("牡丹江", "海浪机场", "mdj hlj"),
    "JMU": ("佳木斯", "机场", "jms"), "NDG": ("齐齐哈尔", "三家子机场", "qqhe szj"),
    "DQA": ("大庆", "萨尔图机场", "dq setj"), "JXA": ("鸡西", "兴凯湖机场", "jx xkhj"),
    "HEK": ("黑河", "瑷珲机场", "hh ahj"), "OHE": ("漠河", "古莲机场", "mh glj"),
    "DDG": ("丹东", "浪头机场", "dd ltj"), "JNZ": ("锦州", "锦州湾机场", "jz jzwj"),
    "NBS": ("白山", "长白山机场", "bs cbsj"),
    # 华东
    "HGH": ("杭州", "萧山机场", "hz xsj"), "NGB": ("宁波", "栎社机场", "nb lsj"),
    "WNZ": ("温州", "龙湾机场", "wz lwj"), "YIW": ("义乌", "机场", "yw"),
    "HSN": ("舟山", "普陀山机场", "zs ptsj"), "HYN": ("台州", "路桥机场", "tz lqj"),
    "JUZ": ("衢州", "机场", "qz"),
    "SHA": ("上海", "虹桥机场", "sh hq"), "PVG": ("上海", "浦东机场", "sh pdj"),
    "NKG": ("南京", "禄口机场", "nj lkj"), "WUX": ("无锡", "硕放机场", "wx sfj"),
    "CZX": ("常州", "奔牛机场", "cz bnj"), "NTG": ("南通", "兴东机场", "nt xdj"),
    "XUZ": ("徐州", "观音机场", "xz gyj"), "YTY": ("扬州", "泰州扬泰机场", "yz tz yt"),
    "YNZ": ("盐城", "南洋机场", "yc nyj"), "HIA": ("淮安", "涟水机场", "ha lsj"),
    "LYG": ("连云港", "花果山机场", "lyg hgs"),
    "HFE": ("合肥", "新桥机场", "hf xqj"), "TXN": ("黄山", "屯溪机场", "hs txj"),
    "FUG": ("阜阳", "西关机场", "fy xgj"), "AQG": ("安庆", "天柱山机场", "aq tzsj"),
    "WHA": ("芜湖", "宣州机场", "wh xzj"), "BFU": ("蚌埠", "滕湖机场", "bb thj"),
    "KHN": ("南昌", "昌北机场", "nc cbj"), "KOW": ("赣州", "黄金机场", "gz hjj"),
    "JIU": ("九江", "庐山机场", "jj lsj"), "JDZ": ("景德镇", "罗家机场", "jdz ljj"),
    "JGS": ("吉安", "井冈山机场", "ja jgsj"), "SQD": ("上饶", "三清山机场", "sr sqsj"),
    "FOC": ("福州", "长乐机场", "fz clj"), "XMN": ("厦门", "高崎机场", "xm gqj"),
    "JJN": ("泉州", "晋江机场", "qz jjj"), "WUS": ("武夷山", "机场", "wys"),
    "LCX": ("龙岩", "连城机场", "ly lcj"),
    "TNA": ("济南", "遥墙机场", "jn yqj"), "TAO": ("青岛", "胶东机场", "qd jdj"),
    "YNT": ("烟台", "蓬莱机场", "yt plj"), "WEH": ("威海", "大水泊机场", "wh dsbp"),
    "LYI": ("临沂", "启阳机场", "ly qyj"), "RIZ": ("日照", "山字河机场", "rz szhj"),
    "WEF": ("潍坊", "机场", "wf"), "DOY": ("东营", "胜利机场", "dy slj"),
    "JNG": ("济宁", "曲阜机场", "jn qfj"),
    # 华中 / 华南
    "CGO": ("郑州", "新郑机场", "zz xzj"), "LYA": ("洛阳", "北郊机场", "ly bjj"),
    "NNY": ("南阳", "姜营机场", "ny jyj"), "XYN": ("信阳", "明港机场", "xy mgj"),
    "WUH": ("武汉", "天河机场", "wh thj"), "YIH": ("宜昌", "三峡机场", "yc sxj"),
    "XFN": ("襄阳", "刘集机场", "xy ljj"), "WDS": ("十堰", "武当山机场", "sy wdsj"),
    "ENH": ("恩施", "许家坪机场", "es xjp"), "SHS": ("荆州", "沙市机场", "jz ssj"),
    "CSX": ("长沙", "黄花机场", "cs hhj"), "DYG": ("张家界", "荷花机场", "zjj hhj"),
    "CGD": ("常德", "桃花源机场", "cd thy"), "HJJ": ("怀化", "芷江机场", "hh zjj"),
    "LLF": ("永州", "零陵机场", "yz llj"), "HNY": ("衡阳", "南岳机场", "hy nyj"),
    "CAN": ("广州", "白云机场", "gz byj"), "SZX": ("深圳", "宝安机场", "sz baj"),
    "ZUH": ("珠海", "金湾机场", "zh jwj"), "SWA": ("揭阳", "潮汕机场", "jy csj"),
    "FUO": ("佛山", "沙堤机场", "fs sdj"), "HUZ": ("惠州", "平潭机场", "hz ptj"),
    "ZHA": ("湛江", "吴川机场", "zj wcj"), "MXZ": ("梅州", "梅县机场", "mz mxj"),
    "NNG": ("南宁", "吴圩机场", "nn wxj"), "KWL": ("桂林", "两江机场", "gl ljj"),
    "BHY": ("北海", "福成机场", "bh fcj"), "LZH": ("柳州", "白莲机场", "lz blj"),
    "WUZ": ("梧州", "西江机场", "wz xjj"), "YLX": ("玉林", "福绵机场", "yl fmj"),
    "AEB": ("百色", "巴马机场", "bs bmj"), "HCJ": ("河池", "金城江机场", "hc jcjj"),
    "HAK": ("海口", "美兰机场", "hk mlj"), "SYX": ("三亚", "凤凰机场", "sy fhj"),
    "BAR": ("琼海", "博鳌机场", "qh baj"),
    # 西南
    "CKG": ("重庆", "江北机场", "cq jbj"), "WXN": ("万州", "五桥机场", "wz wqj"),
    "JIQ": ("黔江", "武陵山机场", "qj wlsj"),
    "CTU": ("成都", "双流机场", "cd slj"), "TFU": ("成都", "天府机场", "cd tfj"),
    "MIG": ("绵阳", "南郊机场", "my njj"), "NAO": ("南充", "高坪机场", "nc gpj"),
    "YBP": ("宜宾", "五粮液机场", "yb wlyj"), "LZO": ("泸州", "云龙机场", "lz ylj"),
    "DAX": ("达州", "金垭机场", "dz jyj"), "GYS": ("广元", "盘龙机场", "gy plj"),
    "PZI": ("攀枝花", "保安营机场", "pzh bayj"), "JZH": ("九寨沟", "黄龙机场", "jzg hlj"),
    "KGT": ("康定", "机场", "kd"), "XIC": ("西昌", "青山机场", "xc qsj"),
    "KWE": ("贵阳", "龙洞堡机场", "gy ldpj"), "ZYI": ("遵义", "新舟机场", "zy xzj"),
    "WMT": ("遵义", "茅台机场", "zy mtj"), "AVA": ("安顺", "黄果树机场", "as hgsj"),
    "BFJ": ("毕节", "飞雄机场", "bj fxj"), "TEN": ("铜仁", "凤凰机场", "tr fhj"),
    "ACX": ("兴义", "万峰林机场", "xy wflj"), "KJH": ("凯里", "黄平机场", "kl hpj"),
    "LPZ": ("六盘水", "月照机场", "lps yzj"),
    "KMG": ("昆明", "长水机场", "km csj"), "LJG": ("丽江", "三义机场", "lj syj"),
    "DLU": ("大理", "荒草坝机场", "dl hcbj"), "JHG": ("西双版纳", "嘎洒机场", "xsbn gsj"),
    "LUM": ("芒市", "德宏机场", "ms dhj"), "TCZ": ("腾冲", "驼峰机场", "tc tfj"),
    "BSD": ("保山", "云瑞机场", "bs yrj"), "SYM": ("普洱", "思茅机场", "pe smj"),
    "LNJ": ("临沧", "博尚机场", "lc bsj"), "WNH": ("文山", "砚山机场", "ws ysj"),
    "DIG": ("香格里拉", "迪庆机场", "xgll dqj"),
    "LXA": ("拉萨", "贡嘎机场", "ls ggj"), "LZY": ("林芝", "米林机场", "lz mlj"),
    "RKZ": ("日喀则", "和平机场", "rkz hpj"), "BPX": ("昌都", "邦达机场", "cd bdj"),
    # 西北
    "XIY": ("西安", "咸阳机场", "xa xyj"), "ENY": ("延安", "南泥湾机场", "ya nnwj"),
    "UYN": ("榆林", "榆阳机场", "yl yyj"), "HZG": ("汉中", "城固机场", "hz cgj"),
    "AKA": ("安康", "富强机场", "ak fqj"),
    "LHW": ("兰州", "中川机场", "lz zcj"), "DNH": ("敦煌", "莫高机场", "dh mgj"),
    "JGN": ("嘉峪关", "机场", "jyg"), "YZY": ("张掖", "甘州机场", "zy gzj"),
    "IQN": ("庆阳", "机场", "qy"), "XNN": ("西宁", "曹家堡机场", "xn cjbj"),
    "GOQ": ("格尔木", "机场", "gem"), "YUS": ("玉树", "巴塘机场", "ys btj"),
    "INC": ("银川", "河东机场", "yc hdj"), "ZHY": ("中卫", "沙坡头机场", "zw sptj"),
    "URC": ("乌鲁木齐", "地窝堡机场", "wlmq dwbj"), "KHG": ("喀什", "徕宁机场", "ks lnj"),
    "YIN": ("伊宁", "机场", "yn"), "KRL": ("库尔勒", "梨城机场", "kel lcj"),
    "AKU": ("阿克苏", "红旗坡机场", "aks hqpj"), "HTN": ("和田", "昆冈机场", "ht kgj"),
    "TLQ": ("吐鲁番", "交河机场", "tlf jhj"), "KRY": ("克拉玛依", "机场", "klmy"),
    "AAT": ("阿勒泰", "雪都机场", "alt xdj"), "HMI": ("哈密", "机场", "hm"),
    "KCA": ("库车", "龟兹机场", "kc qcj"),
    # 港澳台（常用出境点）
    "HKG": ("香港", "国际机场", "xg gjj"), "MFM": ("澳门", "国际机场", "am gjj"),
    "TPE": ("台北", "桃园机场", "tb tyj"), "TSA": ("台北", "松山机场", "tb ssj"),
    "KHH": ("高雄", "小港机场", "gx xgj"),
}

# 城市名 -> 默认代码（同城多机场时指定默认查询码；SHA/PEK 等城市码本身会聚合两场）
_CITY_DEFAULT = {
    "北京": "PEK", "上海": "SHA", "成都": "CTU", "遵义": "ZYI", "台北": "TPE",
}
# 常见别名
_ALIAS = {
    "海拉尔": "HLD", "满洲里": "NZH", "潮汕": "SWA", "汕头": "SWA",
    "博鳌": "BAR", "版纳": "JHG", "景洪": "JHG", "德宏": "LUM",
    "香格里拉": "DIG", "迪庆": "DIG", "张家界": "DYG", "九寨沟": "JZH",
    "扬泰": "YTY", "泰州": "YTY", "义乌": "YIW", "晋江": "JJN",
}


def city_name(code):
    """三字码 -> 中文城市名；未知代码原样返回。"""
    c = (code or "").strip().upper()
    item = AIRPORTS.get(c)
    return item[0] if item else (c or "")


def airport_name(code):
    item = AIRPORTS.get((code or "").strip().upper())
    return item[1] if item else ""


def resolve_code(text):
    """把用户输入解析成三字码。识别不了时抛 ValueError（附相近候选）。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("地点不能为空")
    up = raw.upper()
    if up in AIRPORTS:
        return up
    if len(up) == 3 and up.isascii() and up.isalpha():
        # 仅 ASCII 三个英文字母才是 IATA 三字码；中文字符 isalpha() 也为 True，
        # 不限制 isascii 会把“石家庄”“哈尔滨”等三字中文城市误判为代码。
        return up
    if raw in _CITY_DEFAULT:
        return _CITY_DEFAULT[raw]
    if raw in _ALIAS:
        return _ALIAS[raw]
    # 精确匹配城市名
    exact_city = [code for code, (city, _ap, _py) in AIRPORTS.items() if city == raw]
    if exact_city:
        return exact_city[0]
    # 机场名包含关键词（如“金湾”“萧山”“白云”）
    kw_matches = [code for code, (_c, ap, _py) in AIRPORTS.items() if raw in ap or raw in f"{_c}{ap}"]
    if len(kw_matches) == 1:
        return kw_matches[0]
    # 拼音首字母精确匹配
    py_matches = [code for code, (_c, _ap, py) in AIRPORTS.items()
                  if raw.lower() in py.lower().split()]
    if len(py_matches) == 1:
        return py_matches[0]
    cands = kw_matches or py_matches
    if cands:
        names = "、".join(f"{city_name(c)}({c})" for c in cands[:5])
        raise ValueError(f"地点“{raw}”有多个匹配：{names}，请写具体城市名或三字码")
    sug = search(raw, 4)
    tip = f"，你是不是想找：{'、'.join(city_name(c) + '(' + c + ')' for c in sug)}？" if sug else "，请用三字码（如 ZUH）或常见城市名"
    raise ValueError(f"未识别的地点“{raw}”{tip}")


def search(text, limit=30):
    """按城市名 / 三字码 / 机场名 / 拼音首字母做模糊联想，返回代码列表。"""
    q = (text or "").strip().lower()
    if not q:
        return sorted(AIRPORTS.keys(), key=lambda c: (_CITY_DEFAULT.get(AIRPORTS[c][0], c) != c, c))[:limit]
    scored = []
    for code, (city, ap, py) in AIRPORTS.items():
        pys = py.lower().split()
        s = 999
        if code.lower() == q or code.lower().startswith(q):
            s = 0 if code.lower() == q else 1
        elif city == text.strip():
            s = 2
        elif city.startswith(text.strip()):
            s = 3
        elif q in pys:
            s = 4
        elif any(p.startswith(q) for p in pys):
            s = 5
        elif q in ap.lower() or text.strip() in city:
            s = 6
        if s < 999:
            scored.append((s, code))
    scored.sort()
    out, seen_city = [], set()
    for _s, code in scored:
        cname = AIRPORTS[code][0]
        # 同城多机场默认只展示主码，减少候选噪音（除非用户直接搜机场名）
        if cname in seen_city and text.strip() not in AIRPORTS[code][1]:
            continue
        seen_city.add(cname)
        out.append(code)
        if len(out) >= limit:
            break
    return out


def all_city_map():
    """返回 {三字码: 城市名}，供前端深链与展示使用。"""
    return {code: item[0] for code, item in AIRPORTS.items()}
