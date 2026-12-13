"""新浪财经重要指标数据源（sina_feeds）测试——契约来自 2026-12-13 探针实测样本。"""
import os
import unittest

import sina_feeds as sf


FIXTURE = (
    'var hq_str_s_sh000001="上证指数,3629.0979,-23.6099,-0.65,5584035,85187848";\n'
    'var hq_str_s_sz399001="深证成指,10684.36,-110.742,-1.03,613735966,86233478";\n'
    'var hq_str_s_sz399300="沪深300,3989.75,-27.197,-0.68,227797541,46991155";\n'
    'var hq_str_s_sz399006="创业板指,2316.96,-22.351,-0.96,35580037,17840593";\n'
    'var hq_str_int_hangseng="恒生指数,22227.41,-197.02,-0.88";\n'
    'var hq_str_int_dji="道琼斯,46247.29,299.97,0.65";\n'
    'var hq_str_int_nasdaq="纳斯达克,22484.07,99.37,0.44";\n'
    'var hq_str_int_sp500="标普指数,6643.70,38.98,0.59";\n'
    'var hq_str_int_nikkei="日经指数,44946.64,-408.35,-0.90";\n'
    'var hq_str_DINIW="06:20:40,105.4948,105.4948,105.6770,7658,105.6844,'
    '105.7132,104.9474,105.4948,美元指数,2026-12-12";\n'
    'var hq_str_USDCNY="03:00:00,6.6815,6.6830,6.6786,80,6.6800,6.6835,'
    '6.6755,6.6829,美元人民币,2026-12-12";\n'
    'var hq_str_USDHKD="05:58:53,7.8297,7.8307,7.8335,52,7.8336,7.8339,'
    '7.8287,7.8297,美元港元,2026-12-12";'
)


class ParseTest(unittest.TestCase):
    def test_parse_lines(self):
        parsed = sf.parse_lines(FIXTURE)
        self.assertEqual(len(parsed), 12)
        self.assertEqual(parsed["s_sh000001"][0], "上证指数")
        self.assertEqual(parsed["int_dji"][1], "46247.29")
        self.assertEqual(parsed["DINIW"][9], "美元指数")

    def test_ashare_norm(self):
        row = sf._norm("s_sh000001",
                       "上证指数,3629.0979,-23.6099,-0.65,5584035,85187848".split(","))
        self.assertEqual(row["name"], "上证指数")
        self.assertEqual(row["price"], 3629.0979)
        self.assertEqual(row["pct"], -0.65)
        self.assertEqual(row["volume"], 5584035.0)

    def test_global_norm(self):
        row = sf._norm("int_dji", "道琼斯,46247.29,299.97,0.65".split(","))
        self.assertEqual(row["value"], 46247.29)
        self.assertEqual(row["change"], 299.97)

    def test_fx_norm(self):
        row = sf._norm("DINIW", FIXTURE.split('hq_str_DINIW="')[1].split('";')[0].split(","))
        self.assertEqual(row["name"], "美元指数")
        self.assertEqual(row["value"], 105.4948)
        self.assertEqual(row["date"], "2026-12-12")
        self.assertNotIn("pct", row)          # 涨跌未验证 → 不算，不给字段

    def test_unknown_code_too_short(self):
        self.assertIsNone(sf._norm("x", ["a", "b"]))


class FetchTest(unittest.TestCase):
    def setUp(self):
        sf.clear_cache()
        self._orig = sf.GET_TEXT
        self.captured = {}
        os.environ.pop(sf.TOKEN_ENV, None)

    def tearDown(self):
        sf.GET_TEXT = self._orig
        sf.clear_cache()
        os.environ.pop(sf.TOKEN_ENV, None)

    def test_ok_and_headers(self):
        def fake(url, headers, timeout=8.0):
            self.captured["url"] = url
            self.captured["headers"] = headers
            return FIXTURE
        sf.GET_TEXT = fake
        report = sf.indicators()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["n"], 12)
        self.assertEqual(report["source"], "新浪财经")
        # Referer 缺失 → 403（探针实测）：必须带
        self.assertEqual(self.captured["headers"]["Referer"],
                         "https://finance.sina.com.cn")
        # 12 个代码一次批量
        codes = self.captured["url"].split("list=")[1].split(",")
        self.assertEqual(len(codes), 12)
        self.assertIn("pulled_at", report)
        # 分组齐全
        self.assertEqual(len(report["ashare"]), 4)
        self.assertEqual(len(report["global"]), 5)
        self.assertEqual(len(report["fx"]), 3)

    def test_token_bearer_passthrough(self):
        def fake(url, headers, timeout=8.0):
            self.captured["headers"] = headers
            return FIXTURE
        sf.GET_TEXT = fake
        os.environ[sf.TOKEN_ENV] = "t" * 32
        report = sf.indicators()
        self.assertTrue(report["ok"])
        self.assertEqual(self.captured["headers"]["Authorization"],
                         "Bearer " + "t" * 32)
        # 无 token → 不带头（Referer 仍在）
        del os.environ[sf.TOKEN_ENV]
        sf.clear_cache()
        sf.indicators()
        self.assertNotIn("Authorization", self.captured["headers"])
        self.assertEqual(self.captured["headers"]["Referer"],
                         "https://finance.sina.com.cn")

    def test_http_error_degrades(self):
        def fake(url, headers, timeout=8.0):
            raise OSError("403 Forbidden")
        sf.GET_TEXT = fake
        report = sf.indicators()
        self.assertFalse(report["ok"])
        self.assertIn("403", report["error"])
        self.assertEqual(report["n"], 0)

    def test_empty_payload_degrades(self):
        sf.GET_TEXT = lambda url, headers, timeout=8.0: ""
        report = sf.indicators()
        self.assertFalse(report["ok"])
        self.assertIn("empty", report["error"])

    def test_cache(self):
        calls = []

        def fake(url, headers, timeout=8.0):
            calls.append(url)
            return FIXTURE
        sf.GET_TEXT = fake
        first = sf.indicators_report()
        second = sf.indicators_report()
        self.assertEqual(len(calls), 1)
        self.assertIs(first, second)
        sf.indicators_report(force=True)
        self.assertEqual(len(calls), 2)


class CliTest(unittest.TestCase):
    def setUp(self):
        sf.clear_cache()
        self._orig = sf.GET_TEXT

    def tearDown(self):
        sf.GET_TEXT = self._orig
        sf.clear_cache()
        os.environ.pop(sf.TOKEN_ENV, None)

    def test_main_check_ok_and_fail(self):
        sf.GET_TEXT = lambda url, headers, timeout=8.0: FIXTURE
        self.assertEqual(sf.main(["--check"]), 0)

        def boom(url, headers, timeout=8.0):
            raise OSError("blocked")
        sf.GET_TEXT = boom
        sf.clear_cache()
        self.assertEqual(sf.main(["--check"]), 1)
        self.assertEqual(sf.main([]), 0)          # 无 --check → help


if __name__ == "__main__":
    unittest.main()
