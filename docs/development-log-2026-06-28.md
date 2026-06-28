# 2026-06-28 Development Log

This note records the import and account fixes made while rebuilding the local
ledger from Suishouji, WeChat, Alipay, and credit card statements.

## Context

The project was moved back to `master`, legacy code was removed, and the local
SQLite database was rebuilt around `随手记账单.xlsx`. After that, newer WeChat,
Alipay, and credit card statements were imported to fill missing 2025 data.

The main theme of the work was separating three concepts that had been mixed:

- payment channels: WeChat, Alipay
- real accounts: savings cards, credit cards, Huabei, Baitiao
- import sources: Suishouji export, WeChat/Alipay bills, bank PDFs

## Startup And Project Cleanup

- Removed `_legacy/` because it contained old code no longer used by the current
  app.
- Added a root `README.md` with local setup, startup, import, and reset
  instructions.
- Added `start.sh` to start the backend and frontend together.
- Verified the backend test suite with `uv run --extra dev pytest`.
- Verified frontend build only works with a newer Node runtime; local Node 16
  fails in Vite crypto usage, while temporary Node 20 works.

## Suishouji Import

The Suishouji importer was expanded from partial flow import to full
balance-affecting import.

Imported sheets now include:

- `支出`
- `收入`
- `转账`
- `退款`
- `余额变更`
- `负债变更`
- `收债`
- `借出`
- `还债`
- `借入`
- `免债`

Important behavior:

- Existing Suishouji data now requires `--replace` before full rebuild. This
  avoids mixing a partial old import with a full new import.
- Transaction timestamps are parsed with real hour/minute/second precision,
  instead of collapsing rows to the current time.
- Account type mappings were added for assets and liabilities.
- Liability accounts use the internal sign convention:
  - negative balance means debt owed
  - positive balance means overpayment or missing opening debt

Pitfalls:

- The original import looked plausible because rows existed, but balances were
  wrong because several balance-affecting sheets were not imported.
- Timestamp parsing can silently break reconciliation if date strings are parsed
  with a fallback default instead of their source value.

## Account Balance Display

The frontend account display was updated to respect account type.

For asset accounts:

- positive balance is shown as a normal positive asset
- negative balance is shown as an overdraft/negative asset

For liability accounts:

- negative balance is shown as `欠款`
- positive balance is shown as `溢缴`

This fixed misleading display for credit card accounts, but it also exposed bad
account metadata. For example, `招行Young卡` was incorrectly marked as an asset.

## Credit Card PDF Import

Agricultural Bank and CMB credit card PDF import originally skipped rows whose
description contained Alipay, WeChat, or Tenpay. That assumption was wrong for
the current workflow.

Correct model:

- Alipay and WeChat are payment channels.
- The real account is the backing payment method.
- Credit card PDFs are valid account statements and should import the card
  account ledger.
- Duplicate detection should happen in the import service, not by dropping rows
  in the parser.

Changes:

- Credit card consumption rows are parsed as `expense` on the credit card.
- Credit card refund rows are parsed as `income` with `退款成功`.
- Existing cross-channel dedup handles rows already imported from Alipay,
  WeChat, or Suishouji.
- Unknown-source credit card repayments are first deduplicated by target
  account/date/amount, so preview does not create a useless `未知支付方式`
  account when the repayment already exists.

Pitfalls:

- Parser-level filtering hid real missing transactions.
- The preview page showed many rows as `不计收支`, which looked intentional but
  was actually a data loss bug.
- Credit card repayment PDFs often do not include the source bank account; they
  only say something like cross-bank transfer.

## Account Aliases And Merges

Several duplicate accounts came from source-specific account names.

Fixed aliases:

- `农行精粹白` matches `农业银行信用卡(0933)`.
- `招商银行` matches `招商银行储蓄卡(2293)`.
- `招行Young卡` matches `招商银行信用卡(1568)`.

Data fixes applied to the local database:

- Merged `招商银行储蓄卡(2293)` into `招商银行`.
  - Moved 2 transfer references from the duplicate account to `招商银行`.
  - Deleted the now-empty duplicate account.
- Fixed `招行Young卡` from `asset/saving_card` to
  `liability/credit_card`.
  - Deleted empty `招商银行信用卡(1568)`.
  - After the fix, its negative balance displays as `欠款`.

Backups were created before DB mutations:

- `data/backups/ledger.before_merge_cmb_saving_alias.*.db`
- `data/backups/ledger.before_fix_young_card_type.*.db`

Pitfalls:

- `match_keys` can point to the right account while `account_type` is still
  wrong.
- Empty auto-created accounts should be removed after their alias is folded
  into the canonical account.
- Before merging accounts, check `account_id`, `from_account_id`, and
  `to_account_id`, and ensure no transfer becomes a same-account transfer.

## WeChat And Alipay Source File Trimming

Two downloaded source bills were edited before import to avoid overlap with
already imported historical data.

WeChat:

- File:
  `/Users/shanqm/Downloads/billing-sources/微信/微信支付账单流水文件(20250701-20251231)_20260628163929.xlsx`
- Deleted records on or before `2025-10-05`.
- Kept 303 rows from `2025-10-06 10:08:52` onward.
- Updated summary rows and date range.
- Backup written next to the file with `.bak.20260628165854`.

Alipay:

- File:
  `/Users/shanqm/Downloads/billing-sources/支付宝/支付宝交易明细(20250701-20251231).csv`
- Deleted records on or before `2025-09-07`.
- Kept 645 rows from `2025-09-08 02:13:20` onward.
- Preserved GB18030 encoding.
- Updated summary rows and date range.
- Backup written next to the file with `.bak.20260628165854`.

Pitfalls:

- WeChat uses XLSX with a metadata header before the real table.
- Alipay CSV is GB18030, not UTF-8.
- Summary rows should be updated after trimming, otherwise later manual review
  becomes confusing.

## Deduplication

Deduplication now covers more import overlap cases:

- Same-channel source order ID dedup.
- Cross-channel account/date/direction/amount dedup for income and expense.
- Transfer dedup by from/to/date/amount.
- Repayment dedup by to-account/date/amount when the source account is unknown.
- Existing repayment transfers with `未知支付方式` can be backfilled to the real
  source account when a later import identifies it.

Pitfalls:

- Transfer rows need separate dedup logic. Treating them as ordinary income or
  expense can double count one side.
- Same-day same-amount matching is useful, but not perfect if a user truly has
  multiple same-account same-amount transactions on the same day.

## Category Preprocessing

Preview categorization was initially too weak because most credit card rows
looked like:

- `支付宝，支付宝-消费-上海盒马...`
- `财付通，微信支付-...`
- `京东支付-...`

Changes started:

- Added normalization in the categorizer for rule matching:
  - strips payment-channel prefixes
  - removes `消费-`
  - removes PDF line-break whitespace
- Added more seed category rules for common merchants:
  - commute and parking
  - office lunch and snacks
  - grocery stores
  - JD/Taobao/Tmall
  - clothes and entertainment
- Avoided categorizing generic platform names like `支付宝支付科技有限公司` by
  themselves because they are not real merchants.

Pitfalls:

- Matching raw channel text directly causes many rows to fall into `未分类`.
- Over-broad rules can be worse than no rule because they create confident but
  wrong categories.
- A better long-term approach is to learn from the user's manually categorized
  history, then use keyword rules as a fallback.

## Current Verification

The backend test suite passed after the changes:

```bash
uv run --extra dev pytest
```

At the time this log was written, the latest run passed with 63 tests.
