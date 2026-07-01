"""随手记「支出/收入」表负数金额的方向落账测试。

随手记用负数表示退款/冲正/平账/补税等反向流水。历史 bug 里导入对金额取
了绝对值，把负数支出记成又一笔支出（符号翻倍），导致账户余额系统性偏低。
"""

from decimal import Decimal

import openpyxl
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Account, Base, Transaction
from app.services.balance import get_balance
from scripts.import_suishouji import import_transactions

_HEADER = [
    "交易类型", "日期", "一级分类", "二级分类", "账户1", "账户2", "账户币种",
    "金额", "成员", "商家", "项目分类", "项目", "记账人", "备注",
]


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _wb(rows_by_sheet):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet_name, rows in rows_by_sheet.items():
        ws = wb.create_sheet(sheet_name)
        ws.append(_HEADER)
        for r in rows:
            ws.append(r)
    return wb


def _row(kind, dt, acc1, amount, note=None):
    return [kind, dt, None, None, acc1, None, "CNY", amount, None, None, None, None, None, note]


def test_negative_expense_becomes_income_and_positive_expense_stays():
    session = _session()
    session.add(Account(name="招商银行", account_type="asset", sub_type="saving_card", currency="CNY"))
    session.commit()
    acc_id = session.scalar(select(Account.id).where(Account.name == "招商银行"))

    wb = _wb({
        "支出": [
            _row("支出", "2024-01-01 10:00:00", "招商银行", 200.00, "正常消费"),
            _row("支出", "2024-01-02 10:00:00", "招商银行", -150.00, "维意退款"),
        ],
    })
    import_transactions(session, wb, {}, {"招商银行": acc_id}, {}, dry_run=False)
    session.commit()

    txns = {t.note: t for t in session.scalars(select(Transaction))}
    assert txns["正常消费"].type == "expense"
    assert txns["维意退款"].type == "income"  # 负数支出翻转为 income
    # 余额 = -200（支出） + 150（退款回账） = -50
    assert get_balance(session, acc_id) == -50


def test_negative_income_becomes_expense():
    session = _session()
    session.add(Account(name="招商银行", account_type="asset", sub_type="saving_card", currency="CNY"))
    session.commit()
    acc_id = session.scalar(select(Account.id).where(Account.name == "招商银行"))

    wb = _wb({
        "收入": [
            _row("收入", "2024-01-01 10:00:00", "招商银行", 1000.00, "工资"),
            _row("收入", "2024-01-02 10:00:00", "招商银行", -1200.00, "补缴税"),
        ],
    })
    import_transactions(session, wb, {}, {"招商银行": acc_id}, {}, dry_run=False)
    session.commit()

    txns = {t.note: t for t in session.scalars(select(Transaction))}
    assert txns["工资"].type == "income"
    assert txns["补缴税"].type == "expense"  # 负数收入翻转为 expense
    # 余额 = 1000（收入） - 1200（补税支出） = -200
    assert get_balance(session, acc_id) == -200


def test_negative_refund_stays_income():
    """退款表负数仍代表钱回账，保持 income（取绝对值），不受修复影响。"""
    session = _session()
    session.add(Account(name="招商银行", account_type="asset", sub_type="saving_card", currency="CNY"))
    session.commit()
    acc_id = session.scalar(select(Account.id).where(Account.name == "招商银行"))

    wb = _wb({
        "退款": [
            _row("退款", "2024-01-01 10:00:00", "招商银行", -366.12, "平安车险退款"),
        ],
    })
    import_transactions(session, wb, {}, {"招商银行": acc_id}, {}, dry_run=False)
    session.commit()

    txn = session.scalar(select(Transaction))
    assert txn.type == "income"
    assert get_balance(session, acc_id) == Decimal("366.12")
