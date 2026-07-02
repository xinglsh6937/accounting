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


def test_proxy_payment_is_expense_and_enriched_by_bank_statement() -> None:
    """亲友代付记为付款卡上的支出（代付老婆类目），不进代付资产账户；
    后续银行账单的同额行为其补上商户详情并去重。"""
    session = _session()
    _seed_minimum(session)
    agri = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()

    # 1) 支付宝亲友代付 → 农行卡上的支出（无商户详情）
    proxy_row = ParsedRow(
        row_index=0,
        occurred_at=datetime(2026, 3, 15, 12, 0, 0),
        amount=Decimal("468.99"),
        direction="expense",
        counter_party="老婆",
        product_desc="亲友银行卡",
        payment_method="农行精粹白",
        source_category="亲友代付",
        source_order_id="ali-proxy-1",
        raw={},
    )
    ali = ParseResult(channel="alipay", period_start=date(2026, 3, 1),
                      period_end=date(2026, 3, 31), rows=[proxy_row])
    _ImportRunner(session, "alipay", "ali.csv", ali).run()

    unclassified = session.scalars(
        select(Category).where(Category.name == "未分类")
    ).one()
    daifu = session.scalars(
        select(Transaction).where(Transaction.note == "亲友代付")
    ).one()
    assert daifu.type == "expense"
    assert daifu.account_id == agri.id
    # 方案 B：代付不占类目——"老婆/亲友银行卡"无规则命中 → 落未分类（正常归类）
    assert daifu.category_id == unclassified.id
    # 代付已不是一个类目
    assert session.scalars(
        select(Category).where(Category.name == "代付（老婆）")
    ).first() is None
    # 无代付资产账户
    assert session.scalars(
        select(Account).where(Account.sub_type == "proxy_payment")
    ).first() is None

    # 2) 农行账单同额行（记账日差 1 天）→ 补商户详情 + 去重，不新建
    bank_row = ParsedRow(
        row_index=0,
        occurred_at=datetime(2026, 3, 16, 0, 0, 0),
        amount=Decimal("468.99"),
        direction="expense",
        counter_party="支付宝，上海波司登电子商务有限公司",
        product_desc="网上消费",
        payment_method="农行精粹白",
        source_order_id="abc-1",
        raw={},
    )
    abc = ParseResult(channel="abc_creditcard", period_start=date(2026, 3, 1),
                      period_end=date(2026, 3, 31), rows=[bank_row])
    res = _ImportRunner(session, "abc_creditcard", "abc.pdf", abc).run()

    assert res.created == 0
    assert res.deduplicated == 1
    enriched = session.get(Transaction, daifu.id)
    assert "波司登" in enriched.counter_party  # 补上了真实商户
    assert enriched.note == "亲友代付"          # 仍带代付标记
    assert enriched.category_id == unclassified.id  # 商户无规则命中 → 仍未分类
    # 全表只有这一笔支出（没有因未匹配而重复新建）
    assert len(session.scalars(select(Transaction).where(Transaction.type == "expense")).all()) == 1


def test_refund_without_order_link_matches_by_account_amount() -> None:
    """微信退款单号无"原单_序号"结构，订单号关联不到时，按账户+金额兜底冲减原支出，
    而不是记成虚增的"未匹配退款"收入。"""
    session = _session()
    _seed_minimum(session)
    agri = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()

    orig = ParsedRow(
        row_index=0, occurred_at=datetime(2026, 3, 10, 0, 0, 0),
        amount=Decimal("88.00"), direction="expense",
        counter_party="某商户", product_desc="消费",
        payment_method="农行精粹白", source_order_id="wx-a", raw={},
    )
    refund = ParsedRow(
        row_index=1, occurred_at=datetime(2026, 3, 13, 0, 0, 0),
        amount=Decimal("88.00"), direction="income",
        counter_party="某商户", product_desc="退款",
        payment_method="农行精粹白", source_status="退款成功",
        source_order_id="wx-b",  # 无 _ 结构，无法提取原单号
        raw={},
    )
    parse = ParseResult(channel="wechat", period_start=date(2026, 3, 1),
                        period_end=date(2026, 3, 31), rows=[orig, refund])
    res = _ImportRunner(session, "wechat", "wx.xlsx", parse).run()

    assert res.refund_merged == 1
    assert res.unmatched_refund == 0
    exp = session.scalars(
        select(Transaction).where(Transaction.type == "expense")
    ).one()
    assert exp.refunded_amount == Decimal("88.00")
    assert exp.status == "fully_refunded"


def test_refund_matches_original_even_when_deduped_to_bank_row() -> None:
    """先导银行账单、后导支付宝：支付宝原始消费被去重到银行行上，
    支付宝退款仍应通过 raw_imports 追回原交易并冲减，不产生虚增收入。"""
    session = _session()
    _seed_minimum(session)
    agri = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()

    # 银行账单先入库：一笔农行消费（原交易）
    bank = Transaction(
        type="expense",
        occurred_at=datetime(2026, 3, 10, 0, 0, 0),
        amount=Decimal("300.00"),
        refunded_amount=Decimal("0"),
        currency="CNY",
        account_id=agri.id,
        counter_party="某商户",
        source_channel="abc_creditcard",
        source_order_id="abc-x",
        status="normal",
    )
    session.add(bank)
    session.commit()

    # 后导支付宝：同一笔消费（去重到银行行）+ 其退款
    orig = ParsedRow(
        row_index=0, occurred_at=datetime(2026, 3, 10, 0, 0, 0),
        amount=Decimal("300.00"), direction="expense",
        counter_party="某商户", product_desc="消费",
        payment_method="农行精粹白", source_order_id="ORD1", raw={},
    )
    refund = ParsedRow(
        row_index=1, occurred_at=datetime(2026, 3, 12, 0, 0, 0),
        amount=Decimal("300.00"), direction="income",
        counter_party="某商户", product_desc="退款",
        payment_method="农行精粹白", source_status="退款成功",
        source_order_id="ORD1_r1", raw={},
    )
    parse = ParseResult(channel="alipay", period_start=date(2026, 3, 1),
                        period_end=date(2026, 3, 31), rows=[orig, refund])
    res = _ImportRunner(session, "alipay", "ali.csv", parse).run()

    assert res.refund_merged == 1          # 退款匹配到了原交易
    assert res.unmatched_refund == 0        # 没有虚增"未匹配退款"收入
    assert session.get(Transaction, bank.id).refunded_amount == Decimal("300.00")


def test_proxy_dedups_and_tags_when_bank_row_imported_first() -> None:
    """先导银行账单、后导支付宝亲友代付：应把已有银行支出标成代付，不重复新建。"""
    session = _session()
    _seed_minimum(session)
    agri = session.scalars(select(Account).where(Account.name == "农行精粹白")).one()

    bank = Transaction(
        type="expense",
        occurred_at=datetime(2026, 3, 15, 0, 0, 0),
        amount=Decimal("128.00"),
        refunded_amount=Decimal("0"),
        currency="CNY",
        account_id=agri.id,
        counter_party="支付宝，北京盒马",
        source_channel="abc_creditcard",
        source_order_id="abc-y",
        status="normal",
    )
    session.add(bank)
    session.commit()

    proxy = ParsedRow(
        row_index=0, occurred_at=datetime(2026, 3, 16, 0, 0, 0),
        amount=Decimal("128.00"), direction="expense",
        counter_party="老婆", product_desc="亲友银行卡",
        payment_method="农行精粹白", source_category="亲友代付",
        source_order_id="ali-proxy-z", raw={},
    )
    parse = ParseResult(channel="alipay", period_start=date(2026, 3, 1),
                        period_end=date(2026, 3, 31), rows=[proxy])
    res = _ImportRunner(session, "alipay", "ali.csv", parse).run()

    assert res.created == 0
    assert res.deduplicated == 1
    # 只有银行那一笔，被补打代付标记，且保留它原有类目（本例银行行无类目）
    exps = session.scalars(select(Transaction).where(Transaction.type == "expense")).all()
    assert len(exps) == 1
    assert exps[0].note == "亲友代付"
    assert exps[0].category_id is None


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
        product_desc="转账汇款",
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
