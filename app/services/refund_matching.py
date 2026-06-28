"""退款与原交易的配对。

详见 docs/product-design.md §4.4。

支付宝：退款行的 `交易订单号` = `<原订单号>_<退款流水号>`，下划线前缀即原订单号。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Transaction


def extract_original_order_id(refund_order_id: str | None) -> str | None:
    """从支付宝退款订单号取出原订单号（下划线前缀）。"""
    if not refund_order_id:
        return None
    if "_" in refund_order_id:
        return refund_order_id.split("_", 1)[0]
    return None


def find_original_transaction(
    session: Session, channel: str, original_order_id: str | None
) -> Transaction | None:
    """按渠道 + 原订单号找原交易。"""
    if not original_order_id:
        return None
    return session.scalars(
        select(Transaction).where(
            Transaction.source_channel == channel,
            Transaction.source_order_id == original_order_id,
        )
    ).first()
