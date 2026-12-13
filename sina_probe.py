"""新浪财经接口探针（一次性诊断，跑在 GitHub Actions，token 来自 secrets.sina_token）。

目的：确认 sina_token 对应哪种接入方式，并把「重要指标」数据结构打进结果文件。
候选（按可能性排序）：
  A. 公开行情 hq.sinajs.cn（需 Referer: https://finance.sina.com.cn，GBK 编码）
     —— s_ 简略指数 / int_ 全球指数 / 汇率，即「重要指标数据」本体
  B. token 变体：Bearer / token 查询参数 / X-Token 头（看是否有端点校验 token）
  C. money.finance.sina.com.cn 日 K（公开，JSON）
输出：每步一行 `PROBE:<name> ...` + 截断响应体；完整响应另存 sina_probe_*.txt。
token 本体绝不打印。
"""
import os
import ssl
import urllib.error
import urllib.request

TOKEN = os.environ.get("SINA_TOKEN", "").strip()
CTX = ssl.create_default_context()
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
REFERER = "https://finance.sina.com.cn"
HQ = "https://hq.sinajs.cn/list="


def _req(url, headers=None, timeout=12):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
            # hq.sinajs 返回 GBK；先按 charset，失败再按字节兑底
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read()
            if "gb" in ctype.lower():
                text = raw.decode("gbk", "replace")
            else:
                text = raw.decode("utf-8", "replace")
                if text.count("�") > 20:
                    text = raw.decode("gbk", "replace")
            return resp.status, text
    except urllib.error.HTTPError as exc:
        try:
            text = exc.read().decode("utf-8", "replace")
        except Exception:
            text = ""
        return exc.code, text
    except Exception as exc:
        return -1, f"{type(exc).__name__}: {exc}"


def _cut(text, limit=2400):
    text = text or ""
    return text if len(text) <= limit else text[:limit] + f"...<{len(text)} chars total>"


def probe(name, url, headers=None, save=True):
    status, body = _req(url, headers)
    print(f"PROBE:{name} status={status} len={len(body or '')}", flush=True)
    print(f"PROBE:{name} body={_cut(body)}", flush=True)
    if save:
        with open(f"sina_probe_{name}.txt", "w", encoding="utf-8") as fh:
            fh.write(f"status={status}\n{body}")
    return status, body


def main():
    print(f"PROBE:env token_present={bool(TOKEN)} len={len(TOKEN)}", flush=True)
    hq_headers = {"User-Agent": UA, "Referer": REFERER}

    # A. 公开「重要指标」（Referer 必需）
    probe("hq_indices", HQ + "s_sh000001,s_sz399001,s_sz399300,s_sz399006",
          hq_headers)
    probe("hq_global", HQ + "int_hangseng,int_dji,int_nasdaq,int_sp500,int_nikkei",
          hq_headers)
    probe("hq_fx", HQ + "DINIW,USDCNY,USDHKD", hq_headers)
    # 无 Referer 对照（预期 403，记录约束）
    probe("hq_noref", HQ + "s_sh000001", {"User-Agent": UA}, save=True)

    # B. token 变体：确认是否有端点校验 token
    if TOKEN:
        h_bearer = dict(hq_headers, Authorization=f"Bearer {TOKEN}")
        probe("hq_token_bearer", HQ + "s_sh000001", h_bearer, save=False)
        h_xtoken = dict(hq_headers, **{"X-Token": TOKEN})
        probe("hq_token_xtoken", HQ + "s_sh000001", h_xtoken, save=False)
        probe("hq_token_query",
              HQ + "s_sh000001&access_token=" + TOKEN, hq_headers, save=False)
        # 新浪常见 token 落点：K 线接口的 token= 参数
        probe("kline_token",
              "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
              "CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no"
              "&datalen=3&token=" + TOKEN,
              {"User-Agent": UA, "Referer": REFERER}, save=False)
        # 猜测型：新浪若干常见网关路径带 Bearer（记录状态即可，不做假设）
        for name, url in (
            ("api_gateway", "https://api.sina.cn/finance/indicators"),
            ("hq_api", "https://quotes.sina.cn/hq/api/indicators"),
        ):
            probe(name, url, {"User-Agent": UA, "Authorization": f"Bearer {TOKEN}"},
                  save=False)
    else:
        print("PROBE:env 无 SINA_TOKEN——token 变体探测跳过", flush=True)

    # C. 公开日 K（JSON，指标计算备用）
    probe("kline", "https://money.finance.sina.com.cn/quotes_service/api/"
                   "json_v2.php/CN_MarketData.getKLineData?symbol=sh000001"
                   "&scale=240&ma=no&datalen=5",
          {"User-Agent": UA, "Referer": REFERER})

    print("PROBE:done", flush=True)


if __name__ == "__main__":
    main()
