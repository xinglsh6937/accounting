from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Account, Base, Category, RawImport, Transaction
from app.parsers.base import ParsedRow, ParseResult
from app.services.import_service import _ImportRunner


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_minimum(session):
    session.add_all(
        [
            Category(name="未分类", applies_to="both", is_system=True),
            Category(name="未匹配退款（待复核）", applies_to="income", is_system=True),
            Account(
                name="招商银行",
                account_type="asset",
                sub_type="saving_card",
                currency="CNY",
                match_keys='["招商银行"]',
            ),
            Account(
                name="农行精粹白",
                account_type="liability",
                sub_type="credit_card",
                currency="CNY",
                match_keys='["农行精粹白"]',
            ),
            Account(
                name="待确认账户",
                account_type="asset",
                sub_type="pending",
                currency="CNY",
                match_keys="[]",
            ),
        ]
    )
    session.flush()


def test_repayment_transfer_dedup_fills_unknown_source_account() -> None:
    session = _session()
    _seed_minimum(session)

    savings = session.scalars(select(Account).where(Account.name == "招商银行")).one()
    credit = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()
    unknown = session.scalars(select(Account).where(Account.name == "待确认账户")).one()
    dt = datetime(2026, 1, 10, 12, 0, 0)

    existing = Transaction(
        type="transfer",
        occurred_at=dt,
        amount=Decimal("42904.95"),
        refunded_amount=Decimal("0"),
        currency="CNY",
        from_account_id=unknown.id,
        to_account_id=credit.id,
        source_channel="abc_creditcard",
        source_order_id="abc-existing",
        status="normal",
    )
    session.add(existing)
    session.flush()

    row = ParsedRow(
        row_index=0,
        occurred_at=dt,
        amount=Decimal("42904.95"),
        direction="expense",
        counter_party="农行精粹白",
        product_desc="银联代收",
        payment_method="招商银行",
        source_category="信用借还",
        source_status="还款成功",
        source_order_id="cmb-saving-repay",
        raw={},
    )
    parse = ParseResult(
        channel="cmb_savingcard",
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        rows=[row],
    )

    result = _ImportRunner(session, "cmb_savingcard", "cmb.pdf", parse).run()

    assert result.created == 0
    assert result.deduplicated == 1
    assert session.get(Transaction, existing.id).from_account_id == savings.id

    raws = session.scalars(select(RawImport)).all()
    assert len(raws) == 1
    assert raws[0].import_action == "deduplicated"
    assert raws[0].linked_transaction_id == existing.id


def test_unknown_source_repayment_matches_saving_card_outflow() -> None:
    """信用卡账单的还款入账来源未知时，若储蓄卡账单里有同额同期的转出，
    应把那笔储蓄卡支出就地转成"储蓄卡→信用卡"转账，而不是新建待确认。
    """
    session = _session()
    _seed_minimum(session)

    savings = session.scalars(select(Account).where(Account.name == "招商银行")).one()
    credit = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()
    unknown = session.scalars(select(Account).where(Account.name == "待确认账户")).one()

    # 储蓄卡账单先入库：招行一笔"转账汇款"支出（即真实还款出账）
    outflow = Transaction(
        type="expense",
        occurred_at=datetime(2026, 1, 9, 0, 0, 0),
        amount=Decimal("35134.34"),
        refunded_amount=Decimal("0"),
        currency="CNY",
        account_id=savings.id,
        counter_party="邢龙胜",
        source_channel="cmb_savingcard",
        source_order_id="cmb-outflow",
        status="normal",
    )
    session.add(outflow)
    session.flush()

    # 农行账单的还款入账：来源账户未知（payment_method 空），日期差 2 天
    row = ParsedRow(
        row_index=0,
        occurred_at=datetime(2026, 1, 11, 0, 0, 0),
        amount=Decimal("35134.34"),
        direction="income",
        counter_party="农行精粹白",
        product_desc="跨行转账",
        payment_method="",
        source_category="信用借还",
        source_status="还款成功",
        source_order_id="abc-repay",
        raw={},
    )
    parse = ParseResult(
        channel="abc_creditcard",
        period_start=date(2026, 1, 1),
        period_end=date(2026, 1, 31),
        rows=[row],
    )

    result = _ImportRunner(session, "abc_creditcard", "abc.pdf", parse).run()

    assert result.created == 0
    assert result.deduplicated == 1
    # 那笔储蓄卡支出被就地转成 招行→农行 转账
    conv = session.get(Transaction, outflow.id)
    assert conv.type == "transfer"
    assert conv.from_account_id == savings.id
    assert conv.to_account_id == credit.id
    assert conv.account_id is None
    # 没有新建指向待确认账户的交易
    pending_txns = session.scalars(
        select(Transaction).where(
            (Transaction.from_account_id == unknown.id)
            | (Transaction.to_account_id == unknown.id)
            | (Transaction.account_id == unknown.id)
        )
    ).all()
    assert pending_txns == []


def test_unknown_source_repayment_dedup_does_not_create_unknown_account() -> None:
    session = _session()
    _seed_minimum(session)

    savings = session.scalars(select(Account).where(Account.name == "招商银行")).one()
    credit = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()
    unknown = session.scalars(select(Account).where(Account.name == "待确认账户")).one()
    session.delete(unknown)
    session.flush()

    dt = datetime(2025, 10, 26, 0, 0, 0)
    existing = Transaction(
        type="transfer",
        occurred_at=dt,
        amount=Decimal("35134.34"),
        refunded_amount=Decimal("0"),
        currency="CNY",
        from_account_id=savings.id,
        to_account_id=credit.id,
        source_channel="suishouji",
        source_order_id="suishouji-existing",
        status="normal",
    )
    session.add(existing)
    session.flush()

    row = ParsedRow(
        row_index=0,
        occurred_at=dt,
        amount=Decimal("35134.34"),
        direction="income",
        counter_party="农行精粹白",
        product_desc="跨行转账（交易附言：转账）",
        payment_method=None,
        source_category="信用借还",
        source_status="还款成功",
        source_order_id="abc-repay",
        raw={},
    )
    parse = ParseResult(
        channel="abc_creditcard",
        period_start=date(2025, 10, 11),
        period_end=date(2025, 11, 10),
        rows=[row],
    )

    result = _ImportRunner(session, "abc_creditcard", "abc.pdf", parse).run()

    assert result.created == 0
    assert result.deduplicated == 1
    assert result.created_accounts == []
    assert (
        session.scalars(select(Account).where(Account.name == "待确认账户")).first()
        is None
    )


def test_blank_payment_method_routes_to_pending_not_junk_account() -> None:
    """空支付方式的普通收支应归入 seed 的「待确认账户」，不再凭空建垃圾账户。"""
    session = _session()
    _seed_minimum(session)
    pending = session.scalars(
        select(Account).where(Account.name == "待确认账户")
    ).one()

    row = ParsedRow(
        row_index=0,
        occurred_at=datetime(2026, 2, 1, 9, 0, 0),
        amount=Decimal("12.50"),
        direction="expense",
        counter_party="某商户",
        product_desc="无支付方式的消费",
        payment_method=None,  # 关键：支付方式缺失
        source_order_id="blank-pay-1",
        raw={},
    )
    parse = ParseResult(channel="alipay", rows=[row])
    result = _ImportRunner(session, "alipay", "a.csv", parse).run()

    assert result.created == 1
    # 没有新建任何账户（待确认账户是 seed 的，不计入 created_accounts）
    assert result.created_accounts == []
    txn = session.scalars(
        select(Transaction).where(Transaction.source_order_id == "blank-pay-1")
    ).one()
    assert txn.account_id == pending.id
    # 不存在旧版"未知支付方式"垃圾账户
    assert (
        session.scalars(
            select(Account).where(Account.name == "未知支付方式")
        ).first()
        is None
    )


def test_date_cutoff_filters_out_of_range_rows() -> None:
    """date_from 之前的行记为 filtered(date_out_of_range)，不入库。"""
    session = _session()
    _seed_minimum(session)

    in_range = ParsedRow(
        row_index=0,
        occurred_at=datetime(2025, 10, 7, 10, 0, 0),
        amount=Decimal("30.00"),
        direction="expense",
        counter_party="范围内",
        payment_method="招商银行",
        source_order_id="in-range",
        raw={},
    )
    out_range = ParsedRow(
        row_index=1,
        occurred_at=datetime(2025, 10, 5, 10, 0, 0),
        amount=Decimal("40.00"),
        direction="expense",
        counter_party="范围外",
        payment_method="招商银行",
        source_order_id="out-range",
        raw={},
    )
    parse = ParseResult(channel="alipay", rows=[in_range, out_range])
    result = _ImportRunner(
        session, "alipay", "a.csv", parse,
        date_from=date(2025, 10, 7),
    ).run()

    assert result.created == 1
    assert result.filtered == 1
    assert (
        session.scalars(
            select(Transaction).where(Transaction.source_order_id == "out-range")
        ).first()
        is None
    )
    out_raw = session.scalars(
        select(RawImport).where(RawImport.source_order_id == "out-range")
    ).one()
    assert out_raw.import_action == "filtered"
    assert out_raw.reason == "date_out_of_range"
