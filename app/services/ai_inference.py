"""AI 归类（四段式中的第③段）。

用户在 UI 手动触发：对所有 category=未分类 的交易批量做 AI 推理。
无 ANTHROPIC_API_KEY 时优雅降级——不报错，直接返回未处理。

详见 docs/product-design.md §6。
"""

from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Category, Transaction

logger = logging.getLogger(__name__)

# 单批送给模型的交易数
_BATCH_SIZE = 30

_SYSTEM_PROMPT = """你是个人记账系统的交易归类助手。
用户会给你一批交易记录，你要为每一笔从给定的类目表里选出最合适的类目。

规则：
- 只能选类目表里列出的 category_id。
- 完全无法判断时，category_id 用 null。
- confidence 取 0~1，表示你对该归类的把握。
- 只输出 JSON，不要任何解释文字。

输出格式：
{"results": [{"index": 0, "category_id": 12, "confidence": 0.9}, ...]}
"""


def is_available() -> bool:
    """AI 归类是否可用（是否配置了 API Key）。"""
    return bool(settings.anthropic_api_key)


def _build_catalog(session: Session) -> dict[str, list[dict]]:
    """构建可选类目表，按 applies_to 分 expense / income 两组（仅二级叶子类目）。"""
    cats = session.scalars(
        select(Category).where(Category.is_system.is_(False))
    ).all()
    by_id = {c.id: c for c in cats}
    catalog: dict[str, list[dict]] = {"expense": [], "income": []}
    for c in cats:
        if c.parent_id is None:
            continue  # 只用二级叶子
        parent = by_id.get(c.parent_id)
        if parent is None:
            continue
        entry = {"id": c.id, "label": f"{parent.name} / {c.name}"}
        group = "expense" if parent.applies_to == "expense" else "income"
        catalog[group].append(entry)
    return catalog


def _call_claude(
    items: list[dict], catalog_text: str
) -> dict[int, tuple[int, float]]:
    """调用 Claude，返回 {item_index: (category_id, confidence)}。"""
    from anthropic import Anthropic

    client = Anthropic(api_key=settings.anthropic_api_key)
    response = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=4000,
        system=[
            {
                "type": "text",
                "text": _SYSTEM_PROMPT,
            },
            {
                "type": "text",
                "text": "可选类目表：\n" + catalog_text,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        messages=[
            {
                "role": "user",
                "content": "待归类交易：\n" + json.dumps(items, ensure_ascii=False),
            }
        ],
    )
    text = "".join(
        block.text for block in response.content if block.type == "text"
    ).strip()
    # 去掉可能的 ```json 包裹
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    parsed = json.loads(text)

    out: dict[int, tuple[int, float]] = {}
    for r in parsed.get("results", []):
        idx = r.get("index")
        cat_id = r.get("category_id")
        conf = float(r.get("confidence", 0))
        if idx is not None and cat_id is not None:
            out[int(idx)] = (int(cat_id), conf)
    return out


def ai_categorize_pending(
    session: Session, confidence_threshold: float = 0.6
) -> dict:
    """对所有"未分类"交易做 AI 推理归类。调用方负责 commit。

    返回统计字典。
    """
    if not is_available():
        return {
            "available": False,
            "processed": 0,
            "updated": 0,
            "message": "未配置 ANTHROPIC_API_KEY，AI 归类不可用",
        }

    unclassified_id = session.scalars(
        select(Category.id).where(
            Category.name == "未分类", Category.is_system.is_(True)
        )
    ).first()

    txns = list(
        session.scalars(
            select(Transaction).where(
                Transaction.category_id == unclassified_id,
                Transaction.type.in_(["expense", "income"]),
            )
        ).all()
    )
    if not txns:
        return {"available": True, "processed": 0, "updated": 0}

    catalog = _build_catalog(session)
    valid_ids = {
        e["id"] for group in catalog.values() for e in group
    }

    updated = 0
    for start in range(0, len(txns), _BATCH_SIZE):
        batch = txns[start : start + _BATCH_SIZE]
        # 按方向选类目表
        group = "expense" if batch[0].type == "expense" else "income"
        # 同批可能混方向，干脆给全表
        catalog_text = json.dumps(catalog, ensure_ascii=False, indent=1)
        items = [
            {
                "index": i,
                "direction": t.type,
                "counter_party": t.counter_party,
                "product_desc": t.product_desc,
                "amount": float(t.amount),
                "source_category": None,
            }
            for i, t in enumerate(batch)
        ]
        try:
            suggestions = _call_claude(items, catalog_text)
        except Exception as exc:  # noqa: BLE001 — 优雅降级
            logger.warning("AI 归类调用失败：%s", exc)
            return {
                "available": True,
                "processed": start,
                "updated": updated,
                "message": f"AI 调用出错，已处理 {updated} 笔后中止：{exc}",
            }

        for i, txn in enumerate(batch):
            sugg = suggestions.get(i)
            if sugg is None:
                continue
            cat_id, conf = sugg
            if conf < confidence_threshold or cat_id not in valid_ids:
                continue
            txn.category_id = cat_id
            updated += 1

    return {
        "available": True,
        "processed": len(txns),
        "updated": updated,
    }


