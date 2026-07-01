"""退款与原交易的配对。

详见 docs/product-design.md §4.4。

支付宝：退款行的 `交易订单号` = `<原订单号>_<退款流水号>`，下划线前缀即原订单号。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import RawImport, Transaction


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
    """按渠道 + 原订单号找原交易。

    与导入顺序无关：即使原交易因跨渠道去重被并到了别的渠道的行上（例如先导入
    银行账单、再导入支付宝，支付宝原始消费被去重、没有独立入库），也能通过
    raw_imports 里本渠道该订单号记录的 linked_transaction_id 追回真正的原交易，
    保证退款仍能正确冲减。
    """
    if not original_order_id:
        return None
    # 1) 原交易以本渠道独立入库
    txn = session.scalars(
        select(Transaction).where(
            Transaction.source_channel == channel,
            Transaction.source_order_id == original_order_id,
        )
    ).first()
    if txn is not None:
        return txn
    # 2) 原交易被跨渠道去重 → 顺着 raw_imports 的 linked_transaction_id 找回
    linked_id = session.scalars(
        select(RawImport.linked_transaction_id)
        .where(
            RawImport.source_channel == channel,
            RawImport.source_order_id == original_order_id,
            RawImport.linked_transaction_id.isnot(None),
        )
        .order_by(RawImport.id)
    ).first()
    if linked_id is not None:
        return session.get(Transaction, linked_id)
    return None
