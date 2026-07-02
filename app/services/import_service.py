"""导入服务：编排一次账单导入的完整流程。

流程（详见 docs/product-design.md §8）：
  解析 -> 去重 -> 退款合并 -> 代付支出 -> 自动归类
  -> 写 raw_imports + transactions + import_batches

支持两步式导入：preview_file() 在 savepoint 内模拟，confirm_import() 正式提交。
"""

from __future__ import annotations

import json
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, Category, ImportBatch, RawImport, Transaction
from app.parsers import ParsedRow, ParseResult, detect_channel, get_parser
from app.services.accounts import PENDING_ACCOUNT_NAME, AccountResolver
from app.services.categorizer import Categorizer
from app.services.refund_matching import (
    extract_original_order_id,
    find_original_transaction,
)

# raw_imports 中"产生了实际效果"的 action（用于去重判断）
_EFFECTIVE_ACTIONS = ("created", "merged_as_refund", "unmatched_refund")

# 信用卡还款"账单入账日"与储蓄卡"实际转出日"常差 1~2 天，
# 按 ±N 天窗口配对收款侧，避免同一笔还款既留待确认又双计。
_REPAYMENT_DATE_WINDOW = 3

# 代付（老婆）：亲友代付记为付款卡上的支出（不计资产）。
# 不再单独归到"代付"类目——按真实商户走正常归类；仅用下面这个备注作为"代付标记"，
# 供筛选/汇总"我替老婆付了多少"。（方案 B：代付是标记，不是类目）
DAIFU_NOTE = "亲友代付"


def _is_transfer_like(product_desc: str | None) -> bool:
    """摘要是否为"转账/汇款"类（用于把储蓄卡转出与还款配对，排除普通商户消费）。"""
    if not product_desc:
        return False
    return any(k in product_desc for k in ("转账", "汇款"))


def _date_offsets(window: int) -> list[int]:
    """按"先同日、再就近"的顺序返回偏移：0, -1, +1, -2, +2, …"""
    out = [0]
    for i in range(1, window + 1):
        out.extend((-i, i))
    return out


def _amount_key(amount: Decimal) -> str:
    """规范化金额为 2 位小数字符串，用作指纹 key。

    避免 Decimal('100') vs Decimal('100.00') 在 str() 后不等的问题。
    """
    return f"{Decimal(amount):.2f}"

# 预览缓存：session_id -> {file_bytes, original_name, cached_at}
_preview_cache: dict[str, dict] = {}


@dataclass
class ImportResult:
    """一次导入的结果摘要。"""

    batch_id: int
    channel: str
    source_file_name: str
    period_start: str | None
    period_end: str | None
    raw_rows: int = 0
    created: int = 0
    deduplicated: int = 0
    filtered: int = 0
    refund_merged: int = 0
    unmatched_refund: int = 0
    created_accounts: list[str] = field(default_factory=list)


@dataclass
class PreviewRow:
    """预览页展示一行已解析行的处理意图。"""

    row_index: int
    action: str          # create | deduplicated | filtered | refund_merged | unmatched_refund
    reason: str | None
    # 本行对既有数据造成的“变更类型”（仅二次导入去重/退款时有意义）：
    #   enriched  = 给既有代付支出补商户/摘要详情
    #   tagged    = 把既有银行支出标记为“代付（老婆）”
    #   refund    = 冲减既有支出（退款）
    #   dedup_leg = 识别为既有转账的转出腿
    #   dedup     = 纯重复，既有数据无变化
    change_kind: str | None
    linked_transaction_id: int | None
    tx_type: str | None  # expense | income | transfer
    occurred_at: str     # ISO date
    amount: str
    counter_party: str | None
    product_desc: str | None
    # expense / income
    account_id: int | None
    account_name: str | None
    # transfer
    from_account_id: int | None
    from_account_name: str | None
    to_account_id: int | None
    to_account_name: str | None
    # 分类
    category_id: int | None
    category_name: str | None
    note: str | None
    discounts: str | None


@dataclass
class PreviewResult:
    """preview_file() 的返回值。"""

    session_id: str
    channel: str
    source_file_name: str
    period_start: str | None
    period_end: str | None
    raw_rows: int
    will_create: int
    will_deduplicate: int
    will_filter: int
    will_refund_merge: int
    will_unmatched_refund: int
    will_change: int          # 对既有数据产生补充/标记/退款冲减等变更的行数
    new_accounts: list[str]
    rows: list[PreviewRow]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def import_file(
    session: Session,
    file_path: Path,
    original_name: str,
    date_from: date | None = None,
    date_to: date | None = None,
) -> ImportResult:
    """导入一个账单文件。自行 commit。

    date_from / date_to：可选的交易日期闭区间过滤（按 occurred_at 的日期）。
    超出区间的行记为 filtered(date_out_of_range)，用于"按账户/按截止日"的
    分段导入策略（如随手记只到 10-06、原始账单只从 10-06 起）。
    """
    channel = detect_channel(file_path, original_name)
    parse_result = get_parser(channel).parse(file_path)
    runner = _ImportRunner(
        session, channel, original_name, parse_result,
        date_from=date_from, date_to=date_to,
    )
    result = runner.run()
    session.commit()
    return result


def preview_file(
    session: Session,
    file_bytes: bytes,
    original_name: str,
    date_from: date | None = None,
    date_to: date | None = None,
) -> PreviewResult:
    """解析文件并在 savepoint 内模拟导入，收集预览数据后回滚。
    file_bytes 与日期过滤参数缓存至 _preview_cache 供 confirm_import 使用，
    保证预览与正式导入用完全一致的过滤条件。
    """
    suffix = Path(original_name).suffix or ".dat"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(file_bytes)
        tmp_path = Path(tmp.name)

    try:
        channel = detect_channel(tmp_path, original_name)
        parse_result = get_parser(channel).parse(tmp_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    # 预先加载类目名称（seed 数据，不受 rollback 影响）
    cat_names: dict[int, str] = {
        c.id: c.name for c in session.scalars(select(Category)).all()
    }

    # 在 savepoint 内模拟运行
    sp = session.begin_nested()
    try:
        runner = _ImportRunner(
            session, channel, original_name, parse_result, collect_preview=True,
            date_from=date_from, date_to=date_to,
        )
        runner.run()
        # rollback 前抓取账户名（含本次新建的）
        acc_names: dict[int, str] = {
            a.id: a.name for a in session.scalars(select(Account)).all()
        }
    finally:
        sp.rollback()
        session.expire_all()

    # 将 name 字段回填到 PreviewRow
    preview_rows: list[PreviewRow] = []
    for pr_dict in runner._preview_rows:
        pr = PreviewRow(**pr_dict)
        if pr.account_id:
            pr.account_name = acc_names.get(pr.account_id)
        if pr.from_account_id:
            pr.from_account_name = acc_names.get(pr.from_account_id)
        if pr.to_account_id:
            pr.to_account_name = acc_names.get(pr.to_account_id)
        if pr.category_id:
            pr.category_name = cat_names.get(pr.category_id)
        preview_rows.append(pr)

    # 缓存 file_bytes 供 confirm 使用
    session_id = str(uuid4())
    _preview_cache[session_id] = {
        "file_bytes": file_bytes,
        "original_name": original_name,
        "date_from": date_from,
        "date_to": date_to,
        "cached_at": datetime.now(),
    }

    pd = parse_result
    return PreviewResult(
        session_id=session_id,
        channel=channel,
        source_file_name=original_name,
        period_start=pd.period_start.isoformat() if pd.period_start else None,
        period_end=pd.period_end.isoformat() if pd.period_end else None,
        raw_rows=len(pd.rows),
        will_create=sum(1 for r in preview_rows if r.action == "create"),
        will_deduplicate=sum(1 for r in preview_rows if r.action == "deduplicated"),
        will_filter=sum(1 for r in preview_rows if r.action == "filtered"),
        will_refund_merge=sum(1 for r in preview_rows if r.action == "refund_merged"),
        will_unmatched_refund=sum(
            1 for r in preview_rows if r.action == "unmatched_refund"
        ),
        will_change=sum(
            1 for r in preview_rows
            if (r.change_kind and r.change_kind != "dedup")
            or r.action == "refund_merged"
        ),
        new_accounts=[a.name for a in runner.resolver.created_accounts],
        rows=preview_rows,
    )


def confirm_import(
    session: Session,
    session_id: str,
    overrides: list[dict],
) -> ImportResult:
    """从预览缓存中取文件，正式执行导入，并应用用户对类目/账户的修改。

    overrides 格式：
      {
        "row_index": int,
        "category_id"?: int | null,
        "account_id"?: int,
        "learn_key"?: str,   # 把 learn_key 加入 account_id 账户的 match_keys
      }

    learn_key：当用户在预览页把某行的账户从自动识别结果改成别的账户时，
    前端传入原始的对手方字符串，后端把它追加到新账户的 match_keys，
    下次导入遇到同样字符串就能直接匹配，不再重复建账户。
    """
    cached = _preview_cache.pop(session_id, None)
    if cached is None:
        raise ValueError(f"预览会话 {session_id} 不存在或已过期，请重新上传文件")

    file_bytes: bytes = cached["file_bytes"]
    original_name: str = cached["original_name"]
    date_from: date | None = cached.get("date_from")
    date_to: date | None = cached.get("date_to")

    suffix = Path(original_name).suffix or ".dat"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(file_bytes)
        tmp_path = Path(tmp.name)

    try:
        result = import_file(
            session, tmp_path, original_name,
            date_from=date_from, date_to=date_to,
        )
    finally:
        tmp_path.unlink(missing_ok=True)

    if overrides:
        override_map: dict[int, dict] = {o["row_index"]: o for o in overrides}
        raws = session.scalars(
            select(RawImport).where(
                RawImport.import_batch_id == result.batch_id,
                RawImport.import_action == "created",
            )
        ).all()
        changed = False
        for ri in raws:
            ov = override_map.get(ri.row_index)
            if ov is None or ri.linked_transaction_id is None:
                continue
            txn = session.get(Transaction, ri.linked_transaction_id)
            if txn is None:
                continue
            if "category_id" in ov:
                txn.category_id = ov["category_id"]
            if "account_id" in ov and txn.type in ("expense", "income"):
                txn.account_id = ov["account_id"]
            # 转账：支持覆盖 from/to 账户
            if "from_account_id" in ov and txn.type == "transfer":
                txn.from_account_id = ov["from_account_id"]
            if "to_account_id" in ov and txn.type == "transfer":
                txn.to_account_id = ov["to_account_id"]
            # 自动学习：把 learn_key 追加到目标账户的 match_keys
            learn_key = ov.get("learn_key")
            target_account_id = ov.get("account_id")
            if learn_key and target_account_id:
                _add_match_key(session, target_account_id, learn_key)
            changed = True
        if changed:
            session.commit()

    return result


def _add_match_key(session: Session, account_id: int, key: str) -> None:
    """把 key 追加到账户的 match_keys（幂等）。"""
    acc = session.get(Account, account_id)
    if acc is None:
        return
    try:
        keys: list[str] = json.loads(acc.match_keys or "[]")
    except (json.JSONDecodeError, TypeError):
        keys = []
    if key not in keys and key != acc.name:
        keys.append(key)
        acc.match_keys = json.dumps(keys, ensure_ascii=False)


def revert_batch(session: Session, batch_id: int) -> dict:
    """回滚整批导入。自行 commit。"""
    batch = session.get(ImportBatch, batch_id)
    if batch is None:
        raise ValueError(f"导入批次 {batch_id} 不存在")
    if batch.status == "reverted":
        raise ValueError(f"导入批次 {batch_id} 已回滚过")

    raws = list(
        session.scalars(
            select(RawImport).where(RawImport.import_batch_id == batch_id)
        ).all()
    )

    # 1. 撤销退款合并
    for ri in raws:
        if (
            ri.import_action == "merged_as_refund"
            and ri.linked_transaction_id is not None
        ):
            original = session.get(Transaction, ri.linked_transaction_id)
            if original is None:
                continue
            restored = original.refunded_amount - Decimal(ri.amount or 0)
            original.refunded_amount = max(Decimal("0"), restored)
            if original.refunded_amount <= Decimal("0"):
                original.status = "normal"
            elif original.refunded_amount >= original.amount:
                original.status = "fully_refunded"
            else:
                original.status = "partial_refunded"

    # 2. 删除本批新建的交易
    deleted = 0
    for ri in raws:
        if (
            ri.import_action in ("created", "unmatched_refund")
            and ri.linked_transaction_id is not None
        ):
            txn = session.get(Transaction, ri.linked_transaction_id)
            if txn is not None:
                session.delete(txn)
                deleted += 1

    batch.status = "reverted"
    batch.reverted_at = datetime.now()
    session.commit()
    return {"batch_id": batch_id, "deleted_transactions": deleted}


# ---------------------------------------------------------------------------
# Internal runner
# ---------------------------------------------------------------------------


class _ImportRunner:
    """单次导入的执行器，持有该次导入的全部状态。"""

    def __init__(
        self,
        session: Session,
        channel: str,
        file_name: str,
        parse_result: ParseResult,
        collect_preview: bool = False,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> None:
        self.session = session
        self.channel = channel
        self.file_name = file_name
        self.parse_result = parse_result
        self.collect_preview = collect_preview
        self.date_from = date_from
        self.date_to = date_to

        self.resolver = AccountResolver(session, channel)
        self.categorizer = Categorizer(session)

        # 预览行（仅 collect_preview=True 时填充）
        self._preview_rows: list[dict] = []

        # 去重：已入库的 source_order_id -> linked_transaction_id
        self._existing: dict[str, int | None] = {}
        for ri in session.scalars(
            select(RawImport).where(
                RawImport.source_channel == channel,
                RawImport.import_action.in_(_EFFECTIVE_ACTIONS),
            )
        ).all():
            if ri.source_order_id:
                self._existing[ri.source_order_id] = ri.linked_transaction_id

        # 跨渠道账户指纹去重：(account_id, date, direction, amount) → [txn_ids]
        # 同一真实交易无论从哪份账单进来，最终落到的账户、日期、金额、方向都是确定的，
        # 因此用账户作锚点能可靠去重（信用卡走支付宝消费 / 还款回收等场景均覆盖）。
        # pop(0) 保证 N 笔新交易最多匹掉 N 笔历史，剩下的正常创建。
        # 指纹只用已入库交易，不含本批次新建——避免同批两笔合法同金额误判。
        self._account_index: dict[tuple[int, str, str, str], list[int]] = defaultdict(list)
        self._transfer_exact_index: dict[tuple[int, int, str, str], list[int]] = defaultdict(list)
        self._transfer_to_index: dict[tuple[int, str, str], list[int]] = defaultdict(list)
        # 转出侧索引：银行账单里把"招行→花呗还款 / 招行→代付"这类渠道转账的
        # 转出腿又记成了一笔招行普通支出，需据此去重（见 _pop_transfer_from_side）。
        self._transfer_from_index: dict[tuple[int, str, str], list[int]] = defaultdict(list)
        # 储蓄卡转出金额索引：信用卡账单的"还款入账"来源账户未知，靠此在储蓄卡账单里
        # 反查同额同期的转出，把还款自动落成"储蓄卡→信用卡"（见 _pop_saving_outflow）。
        self._saving_card_ids: set[int] = {
            a.id for a in session.scalars(select(Account)).all()
            if a.sub_type == "saving_card"
        }
        self._saving_outflow_index: dict[str, list[int]] = defaultdict(list)
        for txn in session.scalars(
            select(Transaction).where(
                Transaction.type.in_(("expense", "income", "transfer"))
            )
        ).all():
            date_str = txn.occurred_at.date().isoformat()
            amount_str = _amount_key(txn.amount)
            if txn.type == "transfer":
                # transfer 只注册收款侧到 account_index——避免转出侧被同账户合法支出误判。
                if txn.to_account_id:
                    self._account_index[(txn.to_account_id, date_str, "income", amount_str)].append(txn.id)
                    self._transfer_to_index[(txn.to_account_id, date_str, amount_str)].append(txn.id)
                if txn.from_account_id:
                    self._transfer_from_index[(txn.from_account_id, date_str, amount_str)].append(txn.id)
                if txn.from_account_id and txn.to_account_id:
                    self._transfer_exact_index[
                        (txn.from_account_id, txn.to_account_id, date_str, amount_str)
                    ].append(txn.id)
            elif txn.account_id:
                self._account_index[(txn.account_id, date_str, txn.type, amount_str)].append(txn.id)
                # 仅把储蓄卡上"转账/汇款"类支出登记为可配对的还款转出，避免用普通商户
                # 消费（快捷支付/银联无卡消费）去误配信用卡还款而抹掉真实消费。
                if (
                    txn.type == "expense"
                    and txn.account_id in self._saving_card_ids
                    and _is_transfer_like(txn.product_desc)
                ):
                    self._saving_outflow_index[amount_str].append(txn.id)

        # 已加载的账户名缓存（用于 dedup reason 显示）
        self._acc_name_cache: dict[int, str] = {
            a.id: a.name for a in session.scalars(select(Account)).all()
        }

        # 现有代付支出索引（按备注标记，不依赖类目）：
        # 亲友代付记录（来自微信/支付宝）商户可能较简略，银行账单行有更全的商户；导入银行
        # 账单时按 (账户, 金额) ±窗口匹配已有代付支出，把商户/摘要补写进去（见 _handle_normal）。
        self._daifu_index: dict[tuple[int, str], list[int]] = defaultdict(list)
        for txn in session.scalars(
            select(Transaction).where(
                Transaction.type == "expense", Transaction.note == DAIFU_NOTE
            )
        ):
            if txn.account_id:
                self._daifu_index[(txn.account_id, _amount_key(txn.amount))].append(txn.id)

        self.batch: ImportBatch | None = None
        self.result: ImportResult | None = None

    # ── 主流程 ──────────────────────────────────────────────────────────────

    def run(self) -> ImportResult:
        pr = self.parse_result
        self.batch = ImportBatch(
            source_channel=self.channel,
            source_file_name=self.file_name,
            period_start=pr.period_start,
            period_end=pr.period_end,
            status="committed",
        )
        self.session.add(self.batch)
        self.session.flush()

        self.result = ImportResult(
            batch_id=self.batch.id,
            channel=self.channel,
            source_file_name=self.file_name,
            period_start=pr.period_start.isoformat() if pr.period_start else None,
            period_end=pr.period_end.isoformat() if pr.period_end else None,
            raw_rows=len(pr.rows),
        )

        for row in sorted(pr.rows, key=lambda r: r.occurred_at):
            if self._out_of_range(row):
                self._add_raw(row, action="filtered", reason="date_out_of_range")
                self.result.filtered += 1  # type: ignore[union-attr]
                if self.collect_preview:
                    self._push_preview(row, "filtered", reason="date_out_of_range")
                continue
            self._process_row(row)

        self._finalize_batch()
        self._apply_statement_balance()
        self.result.created_accounts = [
            a.name for a in self.resolver.created_accounts
        ]
        return self.result

    def _apply_statement_balance(self) -> None:
        """把账单期末对账余额写到对应账户（保留日期最新的一份）。"""
        pr = self.parse_result
        if pr.statement_balance is None or not pr.statement_account_name:
            return
        account = self.resolver.resolve_by_name(pr.statement_account_name)
        if account is None:
            return
        # 仅当本次账单更晚（或账户尚无对账余额）时才覆盖
        if (
            account.statement_balance_date is None
            or pr.statement_balance_date is None
            or pr.statement_balance_date >= account.statement_balance_date
        ):
            account.statement_balance = pr.statement_balance
            account.statement_balance_date = pr.statement_balance_date

    def _finalize_batch(self) -> None:
        assert self.batch is not None and self.result is not None
        r = self.result
        self.batch.raw_rows_count = r.raw_rows
        self.batch.created_count = r.created
        self.batch.deduplicated_count = r.deduplicated
        self.batch.filtered_count = r.filtered
        self.batch.refund_merged_count = r.refund_merged
        self.batch.unmatched_refund_count = r.unmatched_refund

    def _out_of_range(self, row: ParsedRow) -> bool:
        """该行交易日期是否落在 [date_from, date_to] 闭区间之外。"""
        d = row.occurred_at.date()
        if self.date_from and d < self.date_from:
            return True
        if self.date_to and d > self.date_to:
            return True
        return False

    # ── 单行处理 ────────────────────────────────────────────────────────────

    def _process_row(self, row: ParsedRow) -> None:
        # 1. 同渠道去重（source_order_id 精确匹配，快通道）
        if row.source_order_id and row.source_order_id in self._existing:
            self._add_raw(
                row,
                action="deduplicated",
                linked_id=self._existing[row.source_order_id],
                reason="同渠道订单号重复",
            )
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "deduplicated", reason="同渠道订单号重复")
            return

        # 跨渠道的账户指纹去重在各 handler 内部、解析账户之后进行
        # （需要先知道 account_id 才能查指纹）

        # 2. 交易关闭 -> 过滤
        if row.source_status == "交易关闭":
            self._add_raw(row, action="filtered", reason="transaction_closed")
            self.result.filtered += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "filtered", reason="transaction_closed")
            return

        # 2b. 0 元流水 -> 过滤（无余额影响，如亲友代付里的 0 元占位）
        if row.amount == 0:
            self._add_raw(row, action="filtered", reason="zero_amount")
            self.result.filtered += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "filtered", reason="zero_amount")
            return

        # 3. 亲友代付 -> 付款卡支出（代付老婆）
        if row.source_category == "亲友代付":
            self._handle_proxy(row)
            return

        # 4. 退款
        if row.source_status == "退款成功":
            self._handle_refund(row)
            return

        # 5. 还款 -> transfer
        if row.source_status == "还款成功" or row.source_category == "信用借还":
            self._handle_repayment(row)
            return

        # 5b. 银证转账 -> 储蓄卡 ↔ 证券账户 transfer
        if row.source_status == "银证转账(第三方存管)":
            self._handle_securities_transfer(row)
            return

        # 5c. 付汇 / 外汇结算 -> 储蓄卡 ↔ 外汇账户 transfer
        if row.source_status in ("付汇扣客户户口", "国际结算解付款项"):
            self._handle_fx_transfer(row)
            return

        # 6. 不计收支 -> 过滤
        if row.direction == "neutral":
            self._add_raw(row, action="filtered", reason="neutral")
            self.result.filtered += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "filtered", reason="neutral")
            return

        # 7. 正常收支
        self._handle_normal(row)

    def _handle_proxy(self, row: ParsedRow) -> None:
        """亲友代付（我帮老婆付）：记为付款卡上的支出，按真实商户正常归类，
        并打上"亲友代付"备注作为代付标记（不再单独占一个类目）。
        不转入代付资产账户（代付是支出、不是我的资产）。商户详情后续可由银行账单补。

        退款走标准退款关联，冲减对应的代付支出。
        """
        if row.source_status == "退款成功":
            self._handle_refund(row)
            return

        account, _ = self.resolver.resolve(row.payment_method)

        # 若银行账单已先记了这笔（同账户同额，精确同日或 ±窗口），说明是同一笔消费的
        # 银行侧记账——只补打"代付标记"即可（保留它已有的正常归类），不重复新建。
        existing = self._pop_expense_for_proxy(
            account.id, row.occurred_at.date(), _amount_key(row.amount)
        )
        if existing is not None:
            existing.note = DAIFU_NOTE
            self._add_raw(row, action="deduplicated", linked_id=existing.id,
                          reason="银行账单已记，补打代付标记")
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason="补打代付标记",
                    change_kind="tagged", linked_transaction_id=existing.id,
                    account_id=account.id, tx_type="expense", note=DAIFU_NOTE,
                )
            return

        category_id, _ = self.categorizer.categorize(
            row.counter_party, row.product_desc
        )
        txn = self._new_transaction(
            row, type_="expense",
            account_id=account.id,
            category_id=category_id,
            note=DAIFU_NOTE,
        )
        if account.id is not None:
            self._daifu_index[(account.id, _amount_key(row.amount))].append(txn.id)
        self._add_raw(row, action="created", linked_id=txn.id)
        self.result.created += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "create", tx_type="expense",
                account_id=account.id, category_id=category_id,
                note=DAIFU_NOTE,
            )

    def _apply_refund_to(self, original: Transaction, row: ParsedRow, reason: str) -> None:
        new_refunded = min(original.amount, original.refunded_amount + row.amount)
        original.refunded_amount = new_refunded
        original.status = (
            "fully_refunded" if new_refunded >= original.amount
            else "partial_refunded" if new_refunded > Decimal("0")
            else "normal"
        )
        self._add_raw(row, action="merged_as_refund", linked_id=original.id)
        self.result.refund_merged += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "refund_merged", reason=reason,
                change_kind="refund", linked_transaction_id=original.id,
            )

    def _find_expense_to_refund(
        self, account_id: int, amount: Decimal, refund_dt: datetime
    ) -> Transaction | None:
        """按账户+金额兜底找可冲减的原支出：同账户、同额、尚未退款、发生在退款之前，
        取最近的一笔。用于订单号无法关联的退款（如微信退款单号无原单结构）。"""
        return self.session.scalars(
            select(Transaction)
            .where(
                Transaction.account_id == account_id,
                Transaction.type == "expense",
                Transaction.amount == amount,
                Transaction.refunded_amount == Decimal("0"),
                Transaction.occurred_at <= refund_dt,
            )
            .order_by(Transaction.occurred_at.desc())
        ).first()

    def _handle_refund(self, row: ParsedRow) -> None:
        original_id = extract_original_order_id(row.source_order_id)
        original = find_original_transaction(self.session, self.channel, original_id)
        if original is not None and original.type == "expense":
            self._apply_refund_to(original, row, "matched")
            return

        account, _ = self.resolver.resolve(row.payment_method)

        # 订单号关联不到（如微信退款）→ 按账户+金额兜底冲减对应原支出
        by_account = self._find_expense_to_refund(
            account.id, row.amount, row.occurred_at
        )
        if by_account is not None:
            self._apply_refund_to(by_account, row, "按账户金额匹配原支出")
            return

        # 未匹配退款也走账户指纹去重（之前可能已被其它渠道记为收入）
        dedup = self._try_account_dedup(row, "income", account.id)
        if dedup is not None:
            linked_id, reason = dedup
            self._add_raw(row, action="deduplicated", linked_id=linked_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason,
                    account_id=account.id, tx_type="income",
                )
            return

        txn = self._new_transaction(
            row, type_="income",
            account_id=account.id,
            category_id=self.categorizer.unmatched_refund_id,
            note="未匹配退款",
        )
        self._add_raw(row, action="unmatched_refund", linked_id=txn.id,
                      reason="no_matching_original")
        self.result.unmatched_refund += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "unmatched_refund", tx_type="income",
                account_id=account.id,
                category_id=self.categorizer.unmatched_refund_id,
                note="未匹配退款",
            )

    def _handle_repayment(self, row: ParsedRow) -> None:
        hint = f"{row.counter_party or ''}{row.product_desc or ''}"
        if "花呗" in hint:
            to_account = self.resolver.resolve_by_name("花呗")
        elif row.counter_party:
            # 还款对手方：能匹配到真实账户/别名才用；否则归入待确认，
            # 不再把"广发电话跨行还款"这类字符串凭空建成账户
            to_account = self.resolver.resolve_by_name(
                row.counter_party, create_if_missing=False
            )
            if to_account is None:
                to_account = self.resolver.get_pending_account()
        else:
            self._add_raw(row, action="filtered", reason="repayment_no_target")
            self.result.filtered += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "filtered", reason="repayment_no_target")
            return

        if not row.payment_method or not row.payment_method.strip():
            dedup_unknown_source = self._try_repayment_dedup_unknown_source(
                row, to_account.id
            )
            if dedup_unknown_source is not None:
                linked_id, reason, from_account_id = dedup_unknown_source
                self._add_raw(
                    row, action="deduplicated", linked_id=linked_id, reason=reason
                )
                self.result.deduplicated += 1  # type: ignore[union-attr]
                if self.collect_preview:
                    self._push_preview(
                        row, "deduplicated", reason=reason, tx_type="transfer",
                        from_account_id=from_account_id,
                        to_account_id=to_account.id,
                        note="信用还款",
                    )
                return

            # 来源账户未知，但储蓄卡账单里有同额同期的转出（如招行"转账汇款 邢龙胜"），
            # 说明这笔信用卡还款正是从该储蓄卡还的：把那笔储蓄卡支出就地转成
            # "储蓄卡→信用卡"转账，避免既建"待确认"又在储蓄卡侧重复计一笔支出。
            outflow = self._pop_saving_outflow(
                row.occurred_at.date(), _amount_key(row.amount)
            )
            if outflow is not None:
                src_id = outflow.account_id
                outflow.type = "transfer"
                outflow.from_account_id = src_id
                outflow.to_account_id = to_account.id
                outflow.account_id = None
                outflow.note = "信用还款"
                src_name = self._acc_name_cache.get(src_id or 0, f"#{src_id}")
                to_name = self._acc_name_cache.get(to_account.id, f"#{to_account.id}")
                reason = f"匹配储蓄卡转出，落为转账：{src_name} → {to_name} ¥{row.amount}"
                self._add_raw(row, action="deduplicated", linked_id=outflow.id, reason=reason)
                self.result.deduplicated += 1  # type: ignore[union-attr]
                if self.collect_preview:
                    self._push_preview(
                        row, "deduplicated", reason=reason, tx_type="transfer",
                        from_account_id=src_id, to_account_id=to_account.id,
                        note="信用还款",
                    )
                return

        from_account, _ = self.resolver.resolve(row.payment_method)
        if from_account.id == to_account.id:
            self._add_raw(row, action="filtered", reason="repayment_same_account")
            self.result.filtered += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(row, "filtered", reason="repayment_same_account")
            return

        dedup = self._try_transfer_dedup(
            row, from_account.id, to_account.id, allow_to_side=True
        )
        if dedup is not None:
            linked_id, reason = dedup
            self._add_raw(row, action="deduplicated", linked_id=linked_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason, tx_type="transfer",
                    from_account_id=from_account.id, to_account_id=to_account.id,
                    note="信用还款",
                )
            return

        # 银行账单与渠道对同一笔蚂蚁信贷还款的收款账户判断可能不同
        # （银行只写"支付宝信贷业务待还款账户"→借呗Pro，支付宝知道是花呗）。
        # 转出腿都是招行同额同日，据转出侧去重，避免招行被双计。
        matched_id = self._pop_transfer_from_side(
            from_account.id, row.occurred_at.date(), _amount_key(row.amount)
        )
        if matched_id is not None:
            existing = self.session.get(Transaction, matched_id)
            to_name = self._acc_name_cache.get(
                (existing.to_account_id if existing else None) or 0, "?"
            )
            from_name = self._acc_name_cache.get(from_account.id, f"#{from_account.id}")
            reason = f"已记为转账转出：{from_name} → {to_name} ¥{row.amount}"
            self._add_raw(row, action="deduplicated", linked_id=matched_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason, tx_type="transfer",
                    from_account_id=from_account.id, to_account_id=to_account.id,
                    note="信用还款",
                )
            return

        txn = self._new_transaction(
            row, type_="transfer",
            from_account_id=from_account.id,
            to_account_id=to_account.id,
            note="信用还款",
        )
        self._add_raw(row, action="created", linked_id=txn.id)
        self.result.created += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "create", tx_type="transfer",
                from_account_id=from_account.id,
                to_account_id=to_account.id,
                note="信用还款",
            )

    def _pop_transfer_to_side(
        self, to_account_id: int, base_date: date, amount_str: str
    ) -> int | None:
        """在 ±窗口天内找一笔到 to_account 的同额转账，命中则 pop 出 txn_id。"""
        for offset in _date_offsets(_REPAYMENT_DATE_WINDOW):
            d = (base_date + timedelta(days=offset)).isoformat()
            bucket = self._transfer_to_index.get((to_account_id, d, amount_str))
            if bucket:
                return bucket.pop(0)
        return None

    def _pop_transfer_from_side(
        self, from_account_id: int, base_date: date, amount_str: str
    ) -> int | None:
        """在 ±窗口天内找一笔从 from_account 转出的同额转账，命中则 pop 出 txn_id。"""
        for offset in _date_offsets(_REPAYMENT_DATE_WINDOW):
            d = (base_date + timedelta(days=offset)).isoformat()
            bucket = self._transfer_from_index.get((from_account_id, d, amount_str))
            if bucket:
                return bucket.pop(0)
        return None

    def _pop_expense_for_proxy(
        self, account_id: int, base_date: date, amount_str: str
    ) -> Transaction | None:
        """亲友代付找已入库的同账户同额普通支出（银行账单先导入的情形），±窗口。
        命中则从账户指纹索引移出并返回，供标记为代付、避免重复新建。"""
        for offset in _date_offsets(_REPAYMENT_DATE_WINDOW):
            d = (base_date + timedelta(days=offset)).isoformat()
            bucket = self._account_index.get((account_id, d, "expense", amount_str))
            while bucket:
                txn = self.session.get(Transaction, bucket.pop(0))
                if txn is not None and txn.note != DAIFU_NOTE:
                    return txn
        return None

    def _pop_daifu_expense(
        self, account_id: int, base_date: date, amount_str: str
    ) -> Transaction | None:
        """在 ±窗口天内找一笔同账户同额的代付支出（无商户），命中则移出索引并返回。"""
        bucket = self._daifu_index.get((account_id, amount_str))
        if not bucket:
            return None
        best: Transaction | None = None
        best_gap = _REPAYMENT_DATE_WINDOW + 1
        for tid in list(bucket):
            txn = self.session.get(Transaction, tid)
            if txn is None:
                continue
            gap = abs((txn.occurred_at.date() - base_date).days)
            if gap <= _REPAYMENT_DATE_WINDOW and gap < best_gap:
                best_gap, best = gap, txn
        if best is not None:
            bucket.remove(best.id)
        return best

    def _enrich_daifu(self, existing: Transaction, row: ParsedRow) -> None:
        """用银行账单行的商户/摘要补充代付支出。保留"亲友代付"标记备注；
        商户变清晰后重跑一次归类，命中规则则升级类目（不会把已有好类目冲成未分类）。
        同步从两个索引移除该笔，避免被第二条银行行重复配对。"""
        if row.counter_party:
            existing.counter_party = row.counter_party
        if row.product_desc:
            existing.product_desc = row.product_desc
        # 商户已更完整 → 再归类一次，只有命中规则才覆盖（提升代付笔的归类率）
        cat_id, src = self.categorizer.categorize(
            existing.counter_party, existing.product_desc
        )
        if src.startswith("rule"):
            existing.category_id = cat_id
        amount_str = _amount_key(existing.amount)
        dbucket = self._daifu_index.get((existing.account_id, amount_str))
        if dbucket and existing.id in dbucket:
            dbucket.remove(existing.id)
        date_str = existing.occurred_at.date().isoformat()
        abucket = self._account_index.get(
            (existing.account_id, date_str, "expense", amount_str)
        )
        if abucket and existing.id in abucket:
            abucket.remove(existing.id)

    def _pop_saving_outflow(
        self, base_date: date, amount_str: str
    ) -> Transaction | None:
        """在 ±窗口天内，从储蓄卡账单里找一笔同额的转出（expense），作为信用卡
        还款的真实来源账户。命中则从索引移除并返回该交易，供转成"储蓄卡→信用卡"。
        """
        bucket = self._saving_outflow_index.get(amount_str)
        if not bucket:
            return None
        best_id: int | None = None
        best_txn: Transaction | None = None
        best_gap = _REPAYMENT_DATE_WINDOW + 1
        for tid in bucket:
            txn = self.session.get(Transaction, tid)
            if txn is None or txn.type != "expense" or txn.account_id is None:
                continue
            gap = abs((txn.occurred_at.date() - base_date).days)
            if gap <= _REPAYMENT_DATE_WINDOW and gap < best_gap:
                best_gap, best_id, best_txn = gap, tid, txn
        if best_id is not None:
            bucket.remove(best_id)
        return best_txn

    def _try_repayment_dedup_unknown_source(
        self, row: ParsedRow, to_account_id: int
    ) -> tuple[int, str, int | None] | None:
        """来源账户未知的信用卡还款，先按收款侧/amount/日期窗口去重。

        信用卡 PDF 通常只写"跨行转账"，没有付款账户。若同金额还款已由储蓄卡或
        随手记导入过（账单入账日与实际转出日可差 1~2 天），这里在 ±窗口天内
        复用已有转账，避免为一条会被去重的记录创建"待确认"占位。
        """
        amount_str = _amount_key(row.amount)
        matched_id = self._pop_transfer_to_side(
            to_account_id, row.occurred_at.date(), amount_str
        )
        if matched_id is None:
            return None

        existing = self.session.get(Transaction, matched_id)
        if existing is None or existing.type != "transfer":
            return None

        to_name = self._acc_name_cache.get(to_account_id, f"#{to_account_id}")
        reason = f"已存在同日同金额转入：{to_name} ¥{existing.amount}"
        return matched_id, reason, existing.from_account_id

    def _handle_securities_transfer(self, row: ParsedRow) -> None:
        """银证转账：储蓄卡 ↔ 华宝证券（第三方存管）。

        招行账单里银证转账的对手方为「华宝证券股份有限公司」（部分显示为本人姓名），
        即用户的股票账户，故直接落到华宝证券，使"招行对→华宝对"闭环。

        direction=='expense' → 储蓄卡转出到华宝证券
        direction=='income'  → 华宝证券转回储蓄卡
        """
        savings, _ = self.resolver.resolve(row.payment_method)
        securities = self.resolver.resolve_by_name("华宝证券")
        from_acc = savings if row.direction == "expense" else securities
        to_acc = securities if row.direction == "expense" else savings

        if from_acc.id == to_acc.id:
            # 两个账户名解析到同一个 → 直接记支出/收入
            self._handle_normal(row)
            return

        dedup = self._try_transfer_dedup(row, from_acc.id, to_acc.id)
        if dedup is not None:
            linked_id, reason = dedup
            self._add_raw(row, action="deduplicated", linked_id=linked_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason, tx_type="transfer",
                    from_account_id=from_acc.id, to_account_id=to_acc.id,
                    note="银证转账",
                )
            return

        txn = self._new_transaction(
            row, type_="transfer",
            from_account_id=from_acc.id,
            to_account_id=to_acc.id,
            note="银证转账",
        )
        self._add_raw(row, action="created", linked_id=txn.id)
        self.result.created += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "create", tx_type="transfer",
                from_account_id=from_acc.id,
                to_account_id=to_acc.id,
                note="银证转账",
            )

    def _handle_fx_transfer(self, row: ParsedRow) -> None:
        """付汇扣客户户口 / 国际结算解付款项：储蓄卡 ↔ 外汇账户（内部轧账）。

        付汇（expense）: 储蓄卡 → 外汇账户
        结算（income）: 外汇账户 → 储蓄卡
        """
        savings, _ = self.resolver.resolve(row.payment_method)
        fx_account = self.resolver.resolve_by_name("外汇账户")
        from_acc = savings if row.direction == "expense" else fx_account
        to_acc = fx_account if row.direction == "expense" else savings

        dedup = self._try_transfer_dedup(row, from_acc.id, to_acc.id)
        if dedup is not None:
            linked_id, reason = dedup
            self._add_raw(row, action="deduplicated", linked_id=linked_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason, tx_type="transfer",
                    from_account_id=from_acc.id, to_account_id=to_acc.id,
                    note="外汇结算",
                )
            return

        txn = self._new_transaction(
            row, type_="transfer",
            from_account_id=from_acc.id,
            to_account_id=to_acc.id,
            note="外汇结算",
        )
        self._add_raw(row, action="created", linked_id=txn.id)
        self.result.created += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "create", tx_type="transfer",
                from_account_id=from_acc.id,
                to_account_id=to_acc.id,
                note="外汇结算",
            )

    def _try_account_dedup(
        self, row: ParsedRow, txn_type: str, account_id: int
    ) -> tuple[int, str] | None:
        """检查账户指纹是否存在已有交易。命中则 pop 并返回 (linked_id, 人类可读 reason)。

        指纹只覆盖已入库交易，本批次新建不计入（避免同批两笔合法同金额误判）。
        """
        if txn_type not in ("expense", "income"):
            return None
        key = (
            account_id,
            row.occurred_at.date().isoformat(),
            txn_type,
            _amount_key(row.amount),
        )
        bucket = self._account_index.get(key)
        if not bucket:
            return None
        matched_id = bucket.pop(0)
        existing = self.session.get(Transaction, matched_id)
        if existing is None:
            return None
        acc_name = self._acc_name_cache.get(account_id, f"#{account_id}")
        # 区分匹的是普通交易还是某笔转账的收款侧
        if existing.type == "transfer":
            from_name = self._acc_name_cache.get(existing.from_account_id or 0, "?")
            label = f"已记为转账：{from_name} → {acc_name} ¥{existing.amount}"
        else:
            src = existing.source_channel or "?"
            label = f"与 {acc_name} {row.occurred_at.date().isoformat()} ¥{existing.amount} 重复（来源：{src}）"
        return matched_id, label

    def _try_transfer_dedup(
        self,
        row: ParsedRow,
        from_account_id: int,
        to_account_id: int,
        *,
        allow_to_side: bool = False,
    ) -> tuple[int, str] | None:
        """检查转账是否已入库。

        优先按 from/to/date/amount 精确去重。信用卡还款等来源账户可能未知的
        场景，可额外按收款账户/date/amount 匹配；若历史记录的付款账户是
        "未知支付方式"，用本次解析出的付款账户补正。
        """
        date_str = row.occurred_at.date().isoformat()
        amount_str = _amount_key(row.amount)
        exact_key = (from_account_id, to_account_id, date_str, amount_str)
        matched_by_to_side = False
        bucket = self._transfer_exact_index.get(exact_key)
        if bucket:
            matched_id: int | None = bucket.pop(0)
        elif allow_to_side:
            # 收款侧 + 金额 + ±窗口天：吸收账单日与实际转出日的偏差
            matched_id = self._pop_transfer_to_side(
                to_account_id, row.occurred_at.date(), amount_str
            )
            matched_by_to_side = matched_id is not None
        else:
            matched_id = None
        if matched_id is None:
            return None

        existing = self.session.get(Transaction, matched_id)
        if existing is None or existing.type != "transfer":
            return None

        from_name = self._acc_name_cache.get(from_account_id, f"#{from_account_id}")
        to_name = self._acc_name_cache.get(to_account_id, f"#{to_account_id}")

        if matched_by_to_side and existing.from_account_id != from_account_id:
            existing_from_name = self._acc_name_cache.get(existing.from_account_id or 0, "")
            # "未知支付方式" 为旧版占位账户名，保留兼容尚未重建的历史数据
            if existing_from_name in (PENDING_ACCOUNT_NAME, "未知支付方式"):
                existing.from_account_id = from_account_id
                self._transfer_exact_index[exact_key].append(existing.id)
                reason = f"已存在同日同金额还款，补正付款账户：{from_name} → {to_name}"
            else:
                reason = f"已存在同日同金额转入：{to_name} ¥{existing.amount}"
        else:
            reason = f"转账重复：{from_name} → {to_name} ¥{existing.amount}"
        return matched_id, reason

    def _handle_normal(self, row: ParsedRow) -> None:
        account, discounts = self.resolver.resolve(row.payment_method)

        # 跨渠道账户指纹去重（精确同日）
        dedup = self._try_account_dedup(row, row.direction, account.id)
        if dedup is not None:
            linked_id, reason = dedup
            existing = self.session.get(Transaction, linked_id)
            change_kind = "dedup"
            # 若匹到的是"代付支出"（来自微信/支付宝、无商户详情），用银行账单行的
            # 商户/摘要补上——两份数据互补：代付出处 + 银行商户详情。
            if (
                row.direction == "expense"
                and existing is not None
                and existing.note == DAIFU_NOTE
            ):
                self._enrich_daifu(existing, row)
                reason = f"补详情到代付支出：{row.counter_party or ''} ¥{row.amount}"
                change_kind = "enriched"
            self._add_raw(row, action="deduplicated", linked_id=linked_id, reason=reason)
            self.result.deduplicated += 1  # type: ignore[union-attr]
            if self.collect_preview:
                self._push_preview(
                    row, "deduplicated", reason=reason,
                    change_kind=change_kind, linked_transaction_id=linked_id,
                    account_id=account.id, tx_type=row.direction,
                )
            return

        if row.direction == "expense":
            # 银行账单里的一笔支出，可能正是某渠道转账的转出腿（如招行→花呗还款）
            # 在银行侧的原始记账。若 ±窗口内已存在从本账户转出的同额转账，去重避免双计。
            matched_id = self._pop_transfer_from_side(
                account.id, row.occurred_at.date(), _amount_key(row.amount)
            )
            if matched_id is not None:
                existing = self.session.get(Transaction, matched_id)
                to_name = self._acc_name_cache.get(
                    (existing.to_account_id if existing else None) or 0, "?"
                )
                acc_name = self._acc_name_cache.get(account.id, f"#{account.id}")
                reason = f"已记为转账转出：{acc_name} → {to_name} ¥{row.amount}"
                self._add_raw(row, action="deduplicated", linked_id=matched_id, reason=reason)
                self.result.deduplicated += 1  # type: ignore[union-attr]
                if self.collect_preview:
                    self._push_preview(
                        row, "deduplicated", reason=reason,
                        change_kind="dedup_leg", linked_transaction_id=matched_id,
                        account_id=account.id, tx_type=row.direction,
                    )
                return

            # 代付支出 ±窗口补详情：银行账单入账日与渠道交易日常差 1~2 天，精确同日
            # 匹不上时，在窗口内找同账户同额的代付支出，补商户详情并去重。
            daifu = self._pop_daifu_expense(
                account.id, row.occurred_at.date(), _amount_key(row.amount)
            )
            if daifu is not None:
                self._enrich_daifu(daifu, row)
                reason = f"补详情到代付支出：{row.counter_party or ''} ¥{row.amount}"
                self._add_raw(row, action="deduplicated", linked_id=daifu.id, reason=reason)
                self.result.deduplicated += 1  # type: ignore[union-attr]
                if self.collect_preview:
                    self._push_preview(
                        row, "deduplicated", reason=reason,
                        change_kind="enriched", linked_transaction_id=daifu.id,
                        account_id=account.id, tx_type=row.direction,
                    )
                return

        category_id, _ = self.categorizer.categorize(
            row.counter_party, row.product_desc
        )
        txn = self._new_transaction(
            row, type_=row.direction,
            account_id=account.id,
            category_id=category_id,
            discounts=discounts,
        )
        self._add_raw(row, action="created", linked_id=txn.id)
        self.result.created += 1  # type: ignore[union-attr]
        if self.collect_preview:
            self._push_preview(
                row, "create", tx_type=row.direction,
                account_id=account.id,
                category_id=category_id,
                discounts=discounts,
            )

    # ── 预览行收集 ──────────────────────────────────────────────────────────

    def _push_preview(
        self,
        row: ParsedRow,
        action: str,
        *,
        reason: str | None = None,
        change_kind: str | None = None,
        linked_transaction_id: int | None = None,
        tx_type: str | None = None,
        account_id: int | None = None,
        from_account_id: int | None = None,
        to_account_id: int | None = None,
        category_id: int | None = None,
        note: str | None = None,
        discounts: str | None = None,
    ) -> None:
        self._preview_rows.append(
            dict(
                row_index=row.row_index,
                action=action,
                reason=reason,
                change_kind=change_kind,
                linked_transaction_id=linked_transaction_id,
                tx_type=tx_type,
                occurred_at=row.occurred_at.strftime("%Y-%m-%d"),
                amount=str(row.amount),
                counter_party=row.counter_party,
                product_desc=row.product_desc,
                account_id=account_id,
                account_name=None,       # backfilled in preview_file()
                from_account_id=from_account_id,
                from_account_name=None,
                to_account_id=to_account_id,
                to_account_name=None,
                category_id=category_id,
                category_name=None,      # backfilled in preview_file()
                note=note,
                discounts=discounts,
            )
        )

    # ── 工具 ────────────────────────────────────────────────────────────────

    def _new_transaction(
        self,
        row: ParsedRow,
        *,
        type_: str,
        account_id: int | None = None,
        from_account_id: int | None = None,
        to_account_id: int | None = None,
        category_id: int | None = None,
        discounts: str | None = None,
        note: str | None = None,
    ) -> Transaction:
        assert self.batch is not None
        txn = Transaction(
            type=type_,
            occurred_at=row.occurred_at,
            amount=row.amount,
            currency="CNY",
            account_id=account_id,
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            category_id=category_id,
            counter_party=row.counter_party,
            product_desc=row.product_desc,
            note=note,
            discounts=discounts,
            source_channel=self.channel,
            source_order_id=row.source_order_id,
            source_merchant_order_id=row.source_merchant_order_id,
            import_batch_id=self.batch.id,
        )
        self.session.add(txn)
        self.session.flush()
        if row.source_order_id:
            self._existing[row.source_order_id] = txn.id
        return txn

    def _add_raw(
        self,
        row: ParsedRow,
        *,
        action: str,
        linked_id: int | None = None,
        reason: str | None = None,
    ) -> None:
        assert self.batch is not None
        pr = self.parse_result
        self.session.add(
            RawImport(
                import_batch_id=self.batch.id,
                source_channel=self.channel,
                source_file_name=self.file_name,
                source_period_start=pr.period_start,
                source_period_end=pr.period_end,
                row_index=row.row_index,
                occurred_at=row.occurred_at,
                amount=row.amount,
                source_order_id=row.source_order_id,
                source_merchant_order_id=row.source_merchant_order_id,
                raw_data=json.dumps(row.raw, ensure_ascii=False),
                import_action=action,
                linked_transaction_id=linked_id,
                reason=reason,
            )
        )
