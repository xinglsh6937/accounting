"""账户匹配与自动创建。

支付宝/微信账单的"支付方式"字段是混合字符串：
- 真账户：农业银行信用卡(0933) / 花呗 / 账户余额 ...
- 优惠叠加：农业银行信用卡(0933)&红包&碰一下立减

本模块负责把它拆出账户部分 + 优惠部分，并把账户部分映射到 Account；
未命中时自动创建一个账户（用户后续在配置页完善）。
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account

_AUTO_CREATE_NOTE = "导入时自动创建，请在配置中完善"

# 支付方式缺失时归入的占位账户（seed 中以 sub_type=pending 预置）。
# 不再凭空创建"未知支付方式"垃圾账户——而是统一挂到这个明确的待确认账户，
# 在预览页一眼可见、由用户指认真实账户。
PENDING_ACCOUNT_NAME = "待确认账户"


def split_payment_method(raw: str | None) -> tuple[str, str | None]:
    """拆分"支付方式"字符串为 (账户部分, 优惠部分)。

    账户部分为空时返回 ""，由调用方归入「待确认账户」。

    >>> split_payment_method("农业银行信用卡(0933)&红包&碰一下立减")
    ('农业银行信用卡(0933)', '红包&碰一下立减')
    """
    if not raw or not raw.strip():
        return "", None
    parts = raw.split("&")
    account_part = parts[0].strip()
    discounts = "&".join(p.strip() for p in parts[1:]) if len(parts) > 1 else None
    return account_part, discounts


def guess_account_kind(name: str, channel: str) -> tuple[str, str]:
    """按账户名猜 (account_type, sub_type)。"""
    if "信用卡" in name:
        return "liability", "credit_card"
    if "花呗" in name:
        return "liability", "huabei"
    if "白条" in name:
        return "liability", "jd_baitiao"
    if "储蓄卡" in name or "借记卡" in name or "储蓄" in name:
        return "asset", "saving_card"
    if name == "账户余额":
        return "asset", "alipay_balance" if channel == "alipay" else "other"
    if name == "零钱" or "零钱" in name:
        return "asset", "wechat_change"
    return "asset", "other"


class AccountResolver:
    """一次导入内复用：把支付方式字符串解析为账户，必要时自动创建。"""

    def __init__(self, session: Session, channel: str) -> None:
        self.session = session
        self.channel = channel
        self._by_key: dict[str, Account] = {}
        self._created: list[Account] = []
        for acc in session.scalars(select(Account)).all():
            for key in self._keys_of(acc):
                self._by_key[key] = acc

    @staticmethod
    def _keys_of(acc: Account) -> list[str]:
        try:
            keys = json.loads(acc.match_keys or "[]")
        except (json.JSONDecodeError, TypeError):
            keys = []
        # 账户名本身也作为一个匹配键
        if acc.name not in keys:
            keys = [*keys, acc.name]
        return keys

    @property
    def created_accounts(self) -> list[Account]:
        """本次导入中自动新建的账户。"""
        return self._created

    def resolve(self, raw_payment_method: str | None) -> tuple[Account, str | None]:
        """返回 (账户, 优惠字符串)。

        支付方式缺失（账户部分为空）时不创建垃圾账户，统一归入「待确认账户」。
        """
        account_part, discounts = split_payment_method(raw_payment_method)
        if not account_part:
            return self.get_pending_account(), discounts
        acc = self._by_key.get(account_part)
        if acc is None:
            acc = self._create(account_part)
        return acc, discounts

    def get_pending_account(self) -> Account:
        """取「待确认账户」——支付方式缺失的行归集于此，待用户指认。"""
        acc = self._by_key.get(PENDING_ACCOUNT_NAME)
        if acc is not None:
            return acc
        acc = self.session.scalars(
            select(Account).where(Account.sub_type == "pending")
        ).first()
        if acc is None:  # 理论上 seed 已创建，兜底
            acc = Account(
                name=PENDING_ACCOUNT_NAME,
                account_type="asset",
                sub_type="pending",
                currency="CNY",
                opening_balance=0,
                status="active",
                match_keys="[]",
                note="支付方式缺失，待人工指认真实账户",
            )
            self.session.add(acc)
            self.session.flush()
        self._by_key[PENDING_ACCOUNT_NAME] = acc
        return acc

    def resolve_by_name(
        self, name: str, *, create_if_missing: bool = True
    ) -> Account | None:
        """按名字直接解析一个账户（用于还款目标账户等场景）。

        create_if_missing=False 时，匹配不到返回 None（调用方决定归入待确认还是其他），
        避免把"广发电话跨行还款"这类对手方字符串当成真实账户凭空创建。
        """
        acc = self._by_key.get(name)
        if acc is None and create_if_missing:
            acc = self._create(name)
        return acc

    def get_proxy_account(self) -> Account:
        """取"代付（老婆）"虚拟账户。"""
        acc = self.session.scalars(
            select(Account).where(Account.sub_type == "proxy_payment")
        ).first()
        if acc is None:  # 理论上 seed 已创建，兜底
            acc = Account(
                name="代付（老婆）",
                account_type="asset",
                sub_type="proxy_payment",
                match_keys="[]",
                note="承接亲属卡 / 亲友代付的 transfer 目的账户",
            )
            self.session.add(acc)
            self.session.flush()
        return acc

    def _create(self, name: str) -> Account:
        atype, subtype = guess_account_kind(name, self.channel)
        acc = Account(
            name=name,
            account_type=atype,
            sub_type=subtype,
            currency="CNY",
            opening_balance=0,
            status="active",
            match_keys=json.dumps([name], ensure_ascii=False),
            note=_AUTO_CREATE_NOTE,
        )
        self.session.add(acc)
        self.session.flush()
        self._by_key[name] = acc
        self._created.append(acc)
        return acc
