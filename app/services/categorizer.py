"""导入时的自动归类。

顺序：
  ① 关键词规则（子串匹配 counter_party / product_desc）
  ② 未分类兜底

AI 推理（见 ai_inference.py）独立触发，不在导入时实时跑。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Category, CategoryRule


@dataclass
class _Rule:
    keyword: str
    match_field: str  # 'counter_party' | 'product_desc' | 'any'
    target_category_id: int
    priority: int


class Categorizer:
    """一次导入内复用的归类器。"""

    def __init__(self, session: Session) -> None:
        self.session = session

        # 关键词规则：按 priority DESC、然后 keyword 长度 DESC（长的更精确优先）
        rules_raw = session.scalars(select(CategoryRule)).all()
        self._rules: list[_Rule] = sorted(
            (
                _Rule(
                    keyword=r.keyword,
                    match_field=r.match_field,
                    target_category_id=r.target_category_id,
                    priority=r.priority,
                )
                for r in rules_raw
            ),
            key=lambda r: (-r.priority, -len(r.keyword)),
        )

        # 兜底类目
        self.unclassified_id: int = self._system_category_id("未分类")
        self.unmatched_refund_id: int = self._system_category_id(
            "未匹配退款（待复核）"
        )

    def _system_category_id(self, name: str) -> int:
        cat_id = self.session.scalars(
            select(Category.id).where(
                Category.name == name, Category.is_system.is_(True)
            )
        ).first()
        if cat_id is None:
            raise RuntimeError(f"系统类目缺失：{name}，请先运行 init_db")
        return cat_id

    def categorize(
        self,
        counter_party: str | None,
        product_desc: str | None = None,
    ) -> tuple[int, str]:
        """返回 (category_id, 命中来源)。

        命中来源 ∈ {'rule:<keyword>', 'unclassified'}。
        """
        for rule in self._rules:
            if self._rule_matches(rule, counter_party, product_desc):
                return rule.target_category_id, f"rule:{rule.keyword}"
        return self.unclassified_id, "unclassified"

    @staticmethod
    def _rule_matches(
        rule: _Rule, counter_party: str | None, product_desc: str | None
    ) -> bool:
        kw = _normalize_match_text(rule.keyword)
        counter_party_norm = _normalize_match_text(counter_party)
        product_desc_norm = _normalize_match_text(product_desc)
        if rule.match_field == "counter_party":
            return bool(counter_party_norm and kw in counter_party_norm)
        if rule.match_field == "product_desc":
            return bool(product_desc_norm and kw in product_desc_norm)
        # 'any'
        return bool(
            (counter_party_norm and kw in counter_party_norm)
            or (product_desc_norm and kw in product_desc_norm)
        )


_CHANNEL_PREFIX_RE = re.compile(
    r"^(支付宝|财付通|微信支付|京东支付)[,，\\-－:：、\\s]*"
)


def _normalize_match_text(value: str | None) -> str:
    """归类匹配用文本清洗。

    第三方支付和信用卡 PDF 常把真实商户包装成
    "支付宝，支付宝-消费-上海盒马..."、"财付通，微信支付-..."。
    这里只清理渠道前缀和 PDF 断行空格，不改变入库原文。
    """
    if not value:
        return ""
    text = str(value).strip()
    previous = None
    while previous != text:
        previous = text
        text = _CHANNEL_PREFIX_RE.sub("", text)
    text = text.replace("消费-", "").replace("消费－", "")
    return re.sub(r"\s+", "", text)
