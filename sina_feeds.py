"""新浪财经「重要指标」数据源（2026-12-13，见 docs/sina_column.md）。

契约（2026-12-13 探针实测，Actions 真实出网，jin10 同款打法）：
  - ``GET https://hq.sinajs.cn/list=<codes>``：**必须带
    ``Referer: https://finance.sina.com.cn``**（否则 403 Forbidden）；返回
    GBK 编码的 ``var hq_str_<code>="...";`` 行，多种代码可逗号批量。
  - ``s_`` 简略指数：``名称,当前价,涨跌额,涨跌幅,成交量,成交额``
    （上证 3629.0979 与日 K 昨收 3652.708 交叉验证：-23.61 / -0.65% 一致）。
  - ``int_`` 全球指数：``名称,数值,涨跌额,涨跌幅``。
  - 汇率 / 美元指数（DINIW / USDCNY / USDHKD）：11 字段，名称=下标 9、
    当前=下标 8、时间=下标 0、日期=下标 10；**涨跌字段未验证 → 只报当前值，
    不算涨跌**（不编造）。
  - ``SINA_TOKEN``（GitHub secret ``sina_token``，32 位）：探针实测公开端点
    **不校验**（Bearer / X-Token / query 三种带法均放行同数据）——仍随请求
    携带 ``Authorization: Bearer`` 头，留作新浪接口收紧时的鉴权位，不编造用途。

降级：请求失败 / 解析为空 → ``{ok: False}`` 如实报错，栏目整段省略（永不阻塞）。
"""
import os
import re
import time
from urllib.request import Request, urlopen

HQ_URL = "https://hq.sinajs.cn/list="
TOKEN_ENV = "SINA_TOKEN"
SOURCE = "新浪财经"
TIMEOUT = 8.0
MAX_RETRY = 2
CACHE_TTL = 300.0
REFERER = "https://finance.sina.com.cn"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 重要指标目录（探针实测在列）：A 股四指数 / 全球五指数 / 美元指数与汇率
ASHARE_CODES = ("s_sh000001", "s_sz399001", "s_sz399300", "s_sz399006")
GLOBAL_CODES = ("int_hangseng", "int_dji", "int_nasdaq", "int_sp500", "int_nikkei")
FX_CODES = ("DINIW", "USDCNY", "USDHKD")
ALL_CODES = ASHARE_CODES + GLOBAL_CODES + FX_CODES


# ---------------------------------------------------------------- 网络出口（可注入）
def _http_get_text(url: str, headers: dict, timeout: float = TIMEOUT) -> str:
    """GET → 文本；新浪回 GBK，按 Content-Type 与字节兑底双保险。"""
    req = Request(url, headers=headers, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "gb" in ctype:
            return raw.decode("gbk", "replace")
        text = raw.decode("utf-8", "replace")
        return raw.decode("gbk", "replace") if text.count("\ufffd") > 20 else text


GET_TEXT = _http_get_text           # 测试注入点


def _token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def _headers() -> dict:
    headers = {"User-Agent": UA, "Referer": REFERER}   # Referer 缺失 → 403
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"   # 实测不校验，留作鉴权位
    return headers


# ---------------------------------------------------------------- 解析
_LINE = re.compile(r'var\s+hq_str_([A-Za-z0-9_]+)="([^"]*)"\s*;')


def _f(value: str):
    """数值解析：空串 / 非数 → None（不补零）。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_lines(text: str) -> dict:
    """hq.sinajs 正文 → ``{code: fields_list}``（重复代码后者覆盖）。"""
    out: dict = {}
    for m in _LINE.finditer(text or ""):
        code = m.group(1)
        out[code] = m.group(2).split(",")
    return out


def _norm(code: str, fields: list) -> dict | None:
    """单条 → 按前缀归一为指标行；字段不足 / 名称空 → None。"""
    if code.startswith("s_") and len(fields) >= 6:
        # 名称,当前价,涨跌额,涨跌幅,成交量,成交额
        name = fields[0].strip()
        if not name:
            return None
        return {"code": code, "name": name, "price": _f(fields[1]),
                "change": _f(fields[2]), "pct": _f(fields[3]),
                "volume": _f(fields[4]), "amount": _f(fields[5])}
    if code.startswith("int_") and len(fields) >= 4:
        # 名称,数值,涨跌额,涨跌幅
        name = fields[0].strip()
        if not name:
            return None
        return {"code": code, "name": name, "value": _f(fields[1]),
                "change": _f(fields[2]), "pct": _f(fields[3])}
    if len(fields) >= 11:
        # 时间(0) … 名称(9) 日期(10)；当前值 = 下标 8（涨跌字段未验证不算）
        name = fields[9].strip()
        if not name:
            return None
        return {"code": code, "name": name, "value": _f(fields[8]),
                "time": fields[0].strip(), "date": fields[10].strip()}
    return None


# ---------------------------------------------------------------- 取数
def indicators() -> dict:
    """拉取重要指标：``{ok, source, ashare, global, fx, n, pulled_at, error}``。

    单次批量请求全部 12 个代码（逗号拼接）；分组透传，数值缺失保持 None。
    """
    url = HQ_URL + ",".join(ALL_CODES)
    last_error = "unknown"
    text = None
    for attempt in range(MAX_RETRY):
        try:
            text = GET_TEXT(url, _headers(), TIMEOUT)
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < MAX_RETRY - 1:
                time.sleep(0.5)
            continue
        break
    if text is None:
        return {"ok": False, "source": SOURCE, "ashare": [], "global": [],
                "fx": [], "n": 0, "pulled_at": "", "error": last_error}

    parsed = parse_lines(text)
    if not parsed:
        return {"ok": False, "source": SOURCE, "ashare": [], "global": [],
                "fx": [], "n": 0, "pulled_at": "",
                "error": "empty hq payload (检查 Referer / 代码格式)"}

    rows = {code: _norm(code, fields)
            for code, fields in parsed.items()}
    ashare = [rows[c] for c in ASHARE_CODES if rows.get(c)]
    glob = [rows[c] for c in GLOBAL_CODES if rows.get(c)]
    fx = [rows[c] for c in FX_CODES if rows.get(c)]
    if not (ashare or glob or fx):
        return {"ok": False, "source": SOURCE, "ashare": [], "global": [],
                "fx": [], "n": 0, "pulled_at": "",
                "error": "no recognizable indicators"}
    return {"ok": True, "source": SOURCE, "ashare": ashare, "global": glob,
            "fx": fx, "n": len(ashare) + len(glob) + len(fx),
            "pulled_at": time.strftime("%H:%M"), "error": ""}


# ---------------------------------------------------------------- 缓存 + CLI
_CACHE: dict = {"at": 0.0, "done": False, "report": None}


def indicators_report(force: bool = False) -> dict:
    """带缓存的 ``indicators()``：结果（含失败）进程内 300s；``force`` 绕过。"""
    if not force and _CACHE.get("done") and \
            time.time() - _CACHE.get("at", 0.0) < CACHE_TTL:
        return _CACHE.get("report") or {"ok": False, "source": SOURCE,
                                        "ashare": [], "global": [], "fx": [],
                                        "n": 0, "pulled_at": "",
                                        "error": "cache empty"}
    try:
        report = indicators()
    except Exception as exc:                        # 永不抛异常
        report = {"ok": False, "source": SOURCE, "ashare": [], "global": [],
                  "fx": [], "n": 0, "pulled_at": "",
                  "error": f"{type(exc).__name__}: {exc}"}
    _CACHE.update({"done": True, "report": report, "at": time.time()})
    return report


def clear_cache() -> None:
    _CACHE.update({"done": False, "report": None, "at": 0.0})


def main(argv=None) -> int:
    """命令行：``python3 sina_feeds.py --check [--json]``。"""
    import argparse
    parser = argparse.ArgumentParser(description="新浪财经重要指标自检")
    parser.add_argument("--check", action="store_true", help="拉一次指标并报告")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0
    report = indicators_report(force=True)
    if args.json:
        import json
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"新浪重要指标：{'OK' if report['ok'] else 'FAIL'} "
              f"n={report['n']} pulled_at={report['pulled_at'] or '-'}"
              + (f" error={report['error']}" if report["error"] else ""))
        for row in report["ashare"] + report["global"]:
            pct = row.get("pct")
            print(f"  {row['name']}: {row.get('price') or row.get('value')}"
                  + (f" ({pct:+.2f}%)" if isinstance(pct, float) else ""))
        for row in report["fx"]:
            print(f"  {row['name']}: {row.get('value')}（{row.get('date')}）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
