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
                name="未知支付方式",
                account_type="asset",
                sub_type="other",
                currency="CNY",
                match_keys='["未知支付方式"]',
            ),
        ]
    )
    session.flush()


def test_repayment_transfer_dedup_fills_unknown_source_account() -> None:
    session = _session()
    _seed_minimum(session)

    savings = session.scalars(select(Account).where(Account.name == "招商银行")).one()
    credit = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()
    unknown = session.scalars(select(Account).where(Account.name == "未知支付方式")).one()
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


def test_unknown_source_repayment_dedup_does_not_create_unknown_account() -> None:
    session = _session()
    _seed_minimum(session)

    savings = session.scalars(select(Account).where(Account.name == "招商银行")).one()
    credit = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()
    unknown = session.scalars(select(Account).where(Account.name == "未知支付方式")).one()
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
        session.scalars(select(Account).where(Account.name == "未知支付方式")).first()
        is None
    )
