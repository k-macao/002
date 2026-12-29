"""新浪财经栏目域适配器（按 k-macao/MSML → projects/alpha-lab 结构组织）。

对齐 alpha-lab（`src/alpha_lab/adapter.py`）的契约：**全部域行为参数化，稳定内核不动**。

- ``MetricConfig``：alpha-lab 同名结构（primary_metric / direction / extract_key /
  display_name / secondary_metrics），为本栏目扩展 ``unit`` / ``decimals``——
  页面、推送、API 的**显示内容**（标签、档位、顺序、单位、精度、方向、模板）
  全部由这里声明，渲染层只读配置（对应 alpha-lab dd3d493：MetricConfig 管道到前端）。
- ``ToolSpec``：每个 MCP 工具组的取数与展示声明（工具名 / 实测参数 / 解析器键 /
  卡片归属 / 标签 / 档位 / 取数顺序 / 卡片顺序 / 行模板 / 组 TTL）。
- ``SinaAdapter``：域适配器聚合（domain_name、注册表、周期定义、fetch 预算、
  domain_knowledge 契约摘要、playbook 路径）——engine（sina_mcp_feeds）与渲染
  （sources / app.js 经 /api/sina 的 display_config）只消费本文件。

加载自校验（alpha-lab Phase0 "manifest 存在即 resume" 的对应物）：注册表缺
parser / label / 卡片归属即抛错，坏配置启动即报错而不是运行时才发现。

口径与实测契约见 docs/sina_column.md；跨轮知识见 docs/sina_playbook.jsonl。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

PLAYBOOK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "docs", "sina_playbook.jsonl")


# ---------------------------------------------------------------- alpha-lab 同构
@dataclass
class MetricConfig:
    """单指标展示配置（alpha-lab MetricConfig + 单位/精度扩展）。

    direction：``none``（计数/文本）| ``signed``（带符号，渲染 ↑↓）|
    ``maximize`` / ``minimize``（语义方向，仅展示参考）。
    """

    primary_metric: str = ""
    direction: str = "none"
    extract_key: str = ""
    display_name: str = ""
    unit: str = ""
    decimals: int = 2
    secondary_metrics: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.extract_key:
            self.extract_key = self.primary_metric
        if not self.display_name:
            self.display_name = self.primary_metric.replace("_", " ").title()

    def public(self) -> dict:
        return {"display_name": self.display_name, "unit": self.unit,
                "decimals": self.decimals, "direction": self.direction,
                "extract_key": self.extract_key}


@dataclass
class ToolSpec:
    """一个工具组：取数（tool/args/parser/fetch_order）+ 显示（card/label/
    level/card_order/templates/metrics）。"""

    key: str                                   # 报告组键（如 cn_breadth）
    tool: str                                  # MCP 工具名（实测）
    args: dict                                 # 实测参数（探针二/三轮修正后）
    parser: str                                # sina_mcp_feeds.PARSERS 键
    card: str                                  # "ah" | "mcp"
    label: str                                 # 卡片行标签（原硬编码文案）
    fetch_order: int                           # 取数顺序
    card_order: int                            # 卡内行顺序
    level: int = 0                             # 推送档位下限（0/1/2）
    multi: bool = False                        # 多调用组（ah_vp：N 对 × 2 侧）
    group_ttl: float | None = None             # 组级 TTL（None → 引擎默认）
    templates: dict = field(default_factory=dict)   # 行模板（{key} 占位）
    metrics: dict = field(default_factory=dict)     # {metric: MetricConfig}

    def validate(self) -> None:
        if not (self.key and self.tool and self.parser and self.label):
            raise ValueError(f"ToolSpec 字段缺失: {self.key!r}")
        if self.card not in ("ah", "mcp"):
            raise ValueError(f"非法 card: {self.key}={self.card!r}")
        if not isinstance(self.level, int) or not 0 <= self.level <= 2:
            raise ValueError(f"非法 level: {self.key}={self.level!r}")
        for name, cfg in self.metrics.items():
            if not isinstance(cfg, MetricConfig):
                raise ValueError(f"metrics[{name!r}] 非 MetricConfig")


def _m(primary: str, display: str, direction: str = "none",
       unit: str = "", decimals: int = 2,
       secondary: tuple[str, ...] = ()) -> MetricConfig:
    return MetricConfig(primary_metric=primary, display_name=display,
                        direction=direction, unit=unit, decimals=decimals,
                        secondary_metrics=list(secondary))


# ---------------------------------------------------------------- 注册表（唯一事实源）
# 卡内顺序（mcp 卡）：A股涨跌 → 美股涨跌 → A股热搜 → 港股热度 → 重大事项
# → 信披考评 → 美股资金（与 2026-12-13 上线版逐字节一致）。
SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        key="cn_breadth", tool="cnMarketUpdownDistribution", args={},
        parser="cn_breadth", card="mcp", label="A股涨跌",
        fetch_order=10, card_order=10, level=0,
        templates={
            "row": "上涨{up} · 平盘{flat} · 下跌{down}（共{total} · {date}）",
            "extreme": " · ≥10%区间{up_extreme}家 / "
                       "≤-10%区间{down_extreme}家",
        },
        metrics={
            "up": _m("up", "上涨", "maximize", "家", 0),
            "flat": _m("flat", "平盘", "none", "家", 0),
            "down": _m("down", "下跌", "minimize", "家", 0),
            "total": _m("total", "总数", "none", "家", 0),
            "up_extreme": _m("up_extreme", "≥10%区间", "none", "家", 0),
            "down_extreme": _m("down_extreme", "≤-10%区间", "none", "家", 0),
        },
    ),
    ToolSpec(
        key="us_breadth", tool="usMarketStatisticsUpdown", args={},
        parser="us_breadth", card="mcp", label="美股涨跌",
        fetch_order=20, card_order=20, level=0,
        templates={
            "row": "涨{rise} · 平{ping} · 跌{fall}（{time}）",
            "extreme": " · ≥10% {up_extreme} / ≤-10% {down_extreme}",
        },
        metrics={
            "rise": _m("rise", "涨", "maximize", "家", 0),
            "ping": _m("ping", "平", "none", "家", 0),
            "fall": _m("fall", "跌", "minimize", "家", 0),
            "up_extreme": _m("up_extreme", "≥10%", "none", "家", 0),
            "down_extreme": _m("down_extreme", "≤-10%", "none", "家", 0),
        },
    ),
    ToolSpec(
        key="hk_hot", tool="hkStockHotBoard", args={},
        parser="hk_hot", card="mcp", label="港股热度",
        fetch_order=30, card_order=40, level=1,
        metrics={"percent": _m("percent", "涨跌幅", "signed", "%", 2),
                 "pv": _m("pv", "热度", "none", "", 0)},
    ),
    ToolSpec(
        key="cn_hot", tool="globalStockHotBoard",
        args={"type": "d", "num": "10"},
        parser="cn_hot", card="mcp", label="A股热搜·热度",
        fetch_order=40, card_order=30, level=1,
        metrics={"pv": _m("pv", "热度", "none", "", 0)},
    ),
    ToolSpec(
        key="events", tool="globalStockMajorEvents",
        args={"market": "0", "symbols": "", "pageSize": "10"},
        parser="events", card="mcp", label="重大事项",
        fetch_order=50, card_order=50, level=2,
        metrics={"date": _m("date", "日期", "none", "", 0)},
    ),
    ToolSpec(
        key="rating", tool="cnStockRatingHistory",
        args={"symbol": "sz000002", "page": "1", "num": "5"},
        parser="rating", card="mcp", label="信披考评",
        fetch_order=60, card_order=60, level=2,
        metrics={"level": _m("level", "考评等级", "none", "", 0)},
    ),
    ToolSpec(
        key="us_flow", tool="usTradingFundFlow1Day", args={"symbol": "AAPL"},
        parser="us_flow", card="mcp", label="美股资金",
        fetch_order=70, card_order=70, level=2,
        templates={"row": "成交额{amount} · 净流入{net} · {transcnt}（{date}）"},
        metrics={
            "amount": _m("amount", "成交额", "none", "", 2),
            "net": _m("net", "净流入", "signed", "", 2),
            "transcnt": _m("transcnt", "成交笔数", "none", "", 1),
        },
    ),
    # A+H 量价：多调用组（ah_pairs.PAIRS 全 30 对 × A/H 两侧日K → 周/月/季）
    ToolSpec(
        key="ah_vp", tool="globalStockKlineDaily",
        args={"num": "140", "fq_type": "qfq"},
        parser="ah_vp", card="ah", label="A+H 量价",
        fetch_order=80, card_order=10, level=0, multi=True,
        group_ttl=3600.0,                    # 日K缓存 TTL 缩短至 1h，避免 as_of 滞后
        templates={"side_row": "{name}·{side}", "bit": "{gran} {pct}"},
        metrics={
            "pct": _m("pct", "涨跌幅", "signed", "%", 2),
            "vol_pct": _m("vol_pct", "量变", "signed", "%", 2),
        },
    ),
)

# 周期定义（ISO 周 / 月 / 季）与档位映射：0=周，1=+月，2=+季（周必保）
PERIODS: tuple[tuple[str, str], ...] = (("week", "周"), ("month", "月"),
                                        ("quarter", "季"))
PERIOD_LEVEL: dict[str, int] = {"week": 0, "month": 1, "quarter": 2}
SIDES: tuple[tuple[str, str], ...] = (("a", "A"), ("h", "H"))


@dataclass
class SinaAdapter:
    """域适配器聚合（alpha-lab DomainAdapter 的栏目级对应物）。"""

    domain_name: str = "sina_mcp"
    domain_description: str = "新浪财经 MCP：A+H 量价（周/月/季）+ 市场透视七组"
    specs: tuple[ToolSpec, ...] = SPECS
    periods: tuple[tuple[str, str], ...] = PERIODS
    period_level: dict[str, int] = field(
        default_factory=lambda: dict(PERIOD_LEVEL))
    sides: tuple[tuple[str, str], ...] = SIDES
    fetch_budget: int = 67                     # 7 单次 + 30 对 × 2 侧日K
    report_ttl: float = 300.0                  # 报告级缓存
    probe_needed_after: int = 2                # 连续失败 N 次 → 建议探针
    playbook_path: str = PLAYBOOK_PATH
    # 契约摘要（domain_knowledge 等价物；详 docs/sina_column.md）
    domain_knowledge: str = (
        "mcp.finance.sina.com.cn/mcp-http；X-Auth-Token + mcp-session-id 会话；"
        "symbol 非 code；type=d|h；日K num=140 倒序；A股分布桶序 up10 首位+对称推断；"
        "美股资金只报 Σin−Σout 合计口径"
    )

    def validate(self) -> None:
        keys = [s.key for s in self.specs]
        if len(keys) != len(set(keys)):
            raise ValueError(f"注册表键重复: {keys}")
        if not self.specs:
            raise ValueError("注册表为空")
        for spec in self.specs:
            spec.validate()
        if sorted(s.fetch_order for s in self.specs) != \
                [s.fetch_order for s in self.specs]:
            raise ValueError("fetch_order 必须唯一且升序声明")
        if self.fetch_budget < len(self.specs):
            raise ValueError("fetch_budget 小于组数")

    @property
    def by_key(self) -> dict[str, ToolSpec]:
        return {s.key: s for s in self.specs}

    def single_specs(self) -> list[ToolSpec]:
        """单次调用组，按取数顺序。"""
        return sorted((s for s in self.specs if not s.multi),
                      key=lambda s: s.fetch_order)

    def multi_specs(self) -> list[ToolSpec]:
        return sorted((s for s in self.specs if s.multi),
                      key=lambda s: s.fetch_order)

    def card_specs(self, card: str) -> list[ToolSpec]:
        """卡内组，按卡片顺序。"""
        return sorted((s for s in self.specs if s.card == card),
                      key=lambda s: s.card_order)

    def display_config(self) -> dict:
        """管道给前端的显示配置（label/level/顺序/模板/指标）——
        app.js 与 /api/sina 按此渲染，不再硬编码。"""
        out = {}
        for spec in self.specs:
            out[spec.key] = {
                "label": spec.label,
                "card": spec.card,
                "level": spec.level,
                "card_order": spec.card_order,
                "templates": dict(spec.templates),
                "metrics": {name: cfg.public()
                            for name, cfg in spec.metrics.items()},
            }
        # 周期与侧标签（AH 卡渲染用；不与组键冲突）
        out["periods"] = self.periods_public()
        out["sides"] = [{"key": key, "label": label}
                        for key, label in self.sides]
        out["ah_target"] = 30
        return out

    def periods_public(self) -> list[dict]:
        return [{"key": key, "label": label, "level": self.period_level[key]}
                for key, label in self.periods]


# ---------------------------------------------------------------- playbook（Phase3 知识累积）
def load_playbook(path: str | None = None) -> list[dict]:
    """读 docs/sina_playbook.jsonl（跨轮已确认/推断契约；缺文件 → []）。"""
    target = path or PLAYBOOK_PATH
    entries = []
    try:
        with open(target, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    entries.append(obj)
    except OSError:
        return []
    return entries


def playbook_covered_groups(path: str | None = None) -> set[str]:
    """playbook 中 status=confirmed 且声明了 applies_to 的组键集合。"""
    covered = set()
    for entry in load_playbook(path):
        if entry.get("status") != "confirmed":
            continue
        for key in entry.get("applies_to") or []:
            if isinstance(key, str):
                covered.add(key)
    return covered


ADAPTER = SinaAdapter()          # 全局唯一实例（加载即自校验）
ADAPTER.validate()
