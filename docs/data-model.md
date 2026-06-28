# 个人记账系统 · 数据模型文档

最后更新：2026-05-31

本文档定义所有数据库表、字段、约束、索引与关系。配套[产品设计文档](product-design.md)，schema 实现以本文档为准。

存储：**SQLite**，单文件 `data/ledger.db`。
迁移工具：**Alembic**。
ORM：**SQLAlchemy 2.x**。

---

## 1. 整体架构

```
┌─────────────────┐
│   accounts      │ ◄─┐
└─────────────────┘   │
                      │
┌─────────────────┐   │
│   categories    │ ◄─┼─┐
└─────────────────┘   │ │
                      │ │
┌─────────────────┐   │ │
│   projects      │ ◄─┼─┼─┐
└─────────────────┘   │ │ │
                      │ │ │
┌──────────────────────────────┐         ┌──────────────────────┐
│       transactions           │ ◄────── │   raw_imports        │
│   (业务主表，去重后)           │ linked_ │   (原始解析数据)      │
└──────────────────────────────┘ tx_id   └──────────────────────┘
                                                    │
                                          ┌─────────────────────┐
                                          │   import_batches    │
                                          └─────────────────────┘

┌─────────────────────────────┐
│   category_rules            │
│   (关键词 → 类目)             │
└─────────────────────────────┘
```

7 张核心表 + 1 张归类辅助表：
- 4 张实体表：`accounts` / `categories` / `projects` / `transactions`
- 2 张原始层：`raw_imports` / `import_batches`
- 1 张归类辅助：`category_rules`

---

## 2. 表定义

### 2.1 `accounts` — 账户

```sql
CREATE TABLE accounts (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  name            TEXT NOT NULL,                  -- "招行储蓄卡 2293"
  account_type    TEXT NOT NULL,                  -- 'asset' | 'liability'
  sub_type        TEXT NOT NULL,                  -- saving_card | alipay_balance |
                                                  -- wechat_change | credit_card |
                                                  -- huabei | jd_baitiao |
                                                  -- proxy_payment | other
  currency        TEXT NOT NULL DEFAULT 'CNY',
  opening_balance NUMERIC(14,2) NOT NULL DEFAULT 0,
  opening_date    DATE,                           -- 期初余额对应日期
  status          TEXT NOT NULL DEFAULT 'active', -- 'active' | 'inactive'

  -- 信用卡专属，其它账户置 NULL
  statement_day   INTEGER,                        -- 1-28
  due_day         INTEGER,                        -- 1-28
  credit_limit    NUMERIC(14,2),

  -- 解析匹配：JSON 数组，记录所有该账户可能出现的"支付方式"字符串
  -- 例如 ["农业银行信用卡(0933)", "农行信用卡(0933)"]
  match_keys      TEXT NOT NULL DEFAULT '[]',

  sort_order      INTEGER NOT NULL DEFAULT 0,
  note            TEXT,
  created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (account_type IN ('asset','liability')),
  CHECK (status IN ('active','inactive')),
  CHECK (statement_day IS NULL OR (statement_day BETWEEN 1 AND 28)),
  CHECK (due_day IS NULL OR (due_day BETWEEN 1 AND 28))
);

CREATE INDEX idx_accounts_status ON accounts(status);
```

**计算余额**：

```
当前余额 =
  opening_balance
  + Σ(transactions where account_id = X and type = 'income')
  - Σ(transactions where account_id = X and type = 'expense' 的净额: amount - refunded_amount)
  + Σ(transactions where to_account_id = X and type = 'transfer') 的 amount
  - Σ(transactions where from_account_id = X and type = 'transfer') 的 amount
  + Σ(transactions where account_id = X and type = 'adjustment') 的 amount  (可正可负)
```

负债账户语义：消费往负方向走，还款往正方向走。
- 信用卡刷卡 100 → 主表 expense 100, account_id = 信用卡 → 余额 -100
- 储蓄卡还信用卡 100 → 主表 transfer 100, from = 储蓄卡, to = 信用卡 → 储蓄卡 -100, 信用卡 +100

---

### 2.2 `categories` — 类目

```sql
CREATE TABLE categories (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL,
  parent_id   INTEGER REFERENCES categories(id) ON DELETE CASCADE,
  applies_to  TEXT NOT NULL,                      -- 'expense' | 'income' | 'both'
  is_system   BOOLEAN NOT NULL DEFAULT 0,         -- 系统内置（未分类等），不可删
  sort_order  INTEGER NOT NULL DEFAULT 0,
  note        TEXT,
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (applies_to IN ('expense','income','both'))
);

CREATE INDEX idx_categories_parent ON categories(parent_id);
CREATE UNIQUE INDEX idx_categories_unique_name ON categories(parent_id, name);
```

一级类目 `parent_id = NULL`，二级类目 `parent_id` 指向一级。**首版只允许两层**（业务约束，不在 schema 层强制）。

**系统内置类目**（不能删除）：

| name | parent_id | applies_to | is_system |
|---|---|---|---|
| 未分类 | NULL | both | 1 |
| 未匹配退款（待复核） | NULL | income | 1 |
| 余额调整 | NULL | both | 1 |

数据库初始化时通过 seed 插入。

---

### 2.3 `projects` — 项目

```sql
CREATE TABLE projects (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  name        TEXT NOT NULL UNIQUE,
  start_date  DATE,
  end_date    DATE,
  status      TEXT NOT NULL DEFAULT 'active',     -- 'active' | 'finished'
  note        TEXT,
  created_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (status IN ('active','finished'))
);
```

---

### 2.4 `transactions` — 业务主表

```sql
CREATE TABLE transactions (
  id                       INTEGER PRIMARY KEY AUTOINCREMENT,
  type                     TEXT NOT NULL,         -- 'expense'|'income'|'transfer'|'adjustment'
  occurred_at              TIMESTAMP NOT NULL,    -- 业务发生时间
  amount                   NUMERIC(14,2) NOT NULL,-- 永远 ≥ 0；adjustment 可正可负
  currency                 TEXT NOT NULL DEFAULT 'CNY',

  -- 账户：按 type 用不同字段
  account_id               INTEGER REFERENCES accounts(id),         -- expense/income/adjustment
  from_account_id          INTEGER REFERENCES accounts(id),         -- transfer
  to_account_id            INTEGER REFERENCES accounts(id),         -- transfer

  category_id              INTEGER REFERENCES categories(id),       -- transfer 可为 NULL
  project_id               INTEGER REFERENCES projects(id),

  counter_party            TEXT,                  -- 商户名 / 对手方
  product_desc             TEXT,                  -- 商品说明
  note                     TEXT,                  -- 用户备注

  -- 退款
  refunded_amount          NUMERIC(14,2) NOT NULL DEFAULT 0,
  status                   TEXT NOT NULL DEFAULT 'normal',
                          -- 'normal'|'partial_refunded'|'fully_refunded'|'closed'

  -- 优惠备注（不影响金额，只是文本）
  discounts                TEXT,                  -- '红包&碰一下立减'

  -- 源数据追溯
  source_channel           TEXT NOT NULL,
                          -- 'alipay'|'wechat'|'abc_creditcard'|'cmb_creditcard'|
                          --  'cmb_savingcard'|'jd'|'taobao'|'manual'
  source_order_id          TEXT,                  -- 渠道原订单号；manual 时为 NULL
  source_merchant_order_id TEXT,                  -- 部分渠道有"商家订单号"

  import_batch_id          INTEGER REFERENCES import_batches(id),

  created_at               TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at               TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (type IN ('expense','income','transfer','adjustment')),
  CHECK (status IN ('normal','partial_refunded','fully_refunded','closed')),
  -- type 决定哪个 account 字段非空
  CHECK (
    (type IN ('expense','income','adjustment') AND account_id IS NOT NULL
       AND from_account_id IS NULL AND to_account_id IS NULL)
    OR
    (type = 'transfer' AND account_id IS NULL
       AND from_account_id IS NOT NULL AND to_account_id IS NOT NULL
       AND from_account_id != to_account_id)
  ),
  CHECK (refunded_amount >= 0 AND refunded_amount <= amount)
);

CREATE INDEX idx_tx_occurred_at  ON transactions(occurred_at);
CREATE INDEX idx_tx_category     ON transactions(category_id);
CREATE INDEX idx_tx_project      ON transactions(project_id);
CREATE INDEX idx_tx_account      ON transactions(account_id);
CREATE INDEX idx_tx_from_account ON transactions(from_account_id);
CREATE INDEX idx_tx_to_account   ON transactions(to_account_id);
CREATE INDEX idx_tx_batch        ON transactions(import_batch_id);
CREATE UNIQUE INDEX idx_tx_source
  ON transactions(source_channel, source_order_id)
  WHERE source_order_id IS NOT NULL;
```

**核心约束说明**：
- `amount` 始终非负。type 为 `expense`、`income`、`transfer` 时表示金额本身；`adjustment` 时表示"调整后增量"的绝对值，但通过 transactions 表的 status 或一个额外字段表示正负。

   实际实现选择 1：用 `amount` 始终非负 + 不存正负，调整方向在前端展示时按 (类型, 期望余额 - 当前余额) 推断。

   实际实现选择 2 ：把 `amount` 改成允许负数（只对 adjustment）。

   **首版用选择 2**：`amount` 对 adjustment 类型允许负数；其它类型仍非负。CHECK 约束改写：
   ```sql
   CHECK (
     (type = 'adjustment') 
     OR (type != 'adjustment' AND amount >= 0)
   )
   ```
- `source_order_id` 是去重关键。`(source_channel, source_order_id)` 唯一约束。手动记账的 `source_channel = 'manual'`，`source_order_id` 为 NULL，不参与去重。

**信用卡 PDF 捡漏的 source_order_id 合成键**：

```
abc_creditcard-<卡尾号>-<YYYYMMDD>-<金额*100整数>-<同日同金额内的序号>
例: abc_creditcard-0933-20260220-5403000-0
```

---

### 2.5 `raw_imports` — 原始数据层

```sql
CREATE TABLE raw_imports (
  id                       INTEGER PRIMARY KEY AUTOINCREMENT,
  import_batch_id          INTEGER NOT NULL REFERENCES import_batches(id),
  source_channel           TEXT NOT NULL,
  source_file_name         TEXT NOT NULL,
  source_period_start      DATE,                  -- 该次导出的时间段
  source_period_end        DATE,
  row_index                INTEGER NOT NULL,      -- 该笔在原文件中的行号（去掉头部后）

  occurred_at              TIMESTAMP,             -- 抽出的时间，便于查询
  amount                   NUMERIC(14,2),
  source_order_id          TEXT,                  -- 渠道原订单号（用于关联）
  source_merchant_order_id TEXT,

  raw_data                 TEXT NOT NULL,         -- JSON：完整原始字段

  import_action            TEXT NOT NULL,
                          -- 'created'|'deduplicated'|'filtered'
                          -- |'merged_as_refund'|'unmatched_refund'

  linked_transaction_id    INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
                          -- 链接到主表的行：
                          --   created → 新建的主表行
                          --   deduplicated → 已存在的主表行
                          --   merged_as_refund → 被合并到的原交易
                          --   unmatched_refund → 新建的"未匹配退款"收入行
                          --   filtered → NULL

  reason                   TEXT,                  -- 'transaction_closed' | 'duplicate'
                                                  -- | 'no_matching_original'
                                                  -- 仅 filtered / unmatched_refund 等带原因
                                                  -- 注：亲友代付不再 filtered，统一作为 transfer 入主表

  created_at               TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (import_action IN
    ('created','deduplicated','filtered','merged_as_refund','unmatched_refund'))
);

CREATE INDEX idx_raw_batch        ON raw_imports(import_batch_id);
CREATE INDEX idx_raw_linked       ON raw_imports(linked_transaction_id);
CREATE INDEX idx_raw_source_order ON raw_imports(source_channel, source_order_id);
CREATE INDEX idx_raw_occurred_at  ON raw_imports(occurred_at);
```

**raw_imports 不参与统计 / 余额 / 对账**。它只是审计与可重算的基础。

**可重算流程**（解析器升级后）：
1. 选定一个 `import_batch_id`
2. 删除该批所有 created/merged_as_refund 在主表的影响
3. 用新解析器重新跑该批 raw_imports 的所有行
4. 重新生成主表条目和新的 import_action

---

### 2.6 `import_batches` — 导入批次

```sql
CREATE TABLE import_batches (
  id                       INTEGER PRIMARY KEY AUTOINCREMENT,
  source_channel           TEXT NOT NULL,
  source_file_name         TEXT NOT NULL,
  source_account_id        INTEGER REFERENCES accounts(id),
                          -- 信用卡 PDF 时表示导给哪张卡；其它渠道可为 NULL

  period_start             DATE,
  period_end               DATE,
  imported_at              TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  -- 统计计数
  raw_rows_count           INTEGER NOT NULL DEFAULT 0,
  created_count            INTEGER NOT NULL DEFAULT 0,
  deduplicated_count       INTEGER NOT NULL DEFAULT 0,
  filtered_count           INTEGER NOT NULL DEFAULT 0,
  refund_merged_count      INTEGER NOT NULL DEFAULT 0,
  unmatched_refund_count   INTEGER NOT NULL DEFAULT 0,

  status                   TEXT NOT NULL DEFAULT 'committed',
                          -- 'committed' | 'reverted'
  reverted_at              TIMESTAMP,
  note                     TEXT,

  CHECK (status IN ('committed','reverted'))
);

CREATE INDEX idx_batch_imported_at ON import_batches(imported_at);
CREATE INDEX idx_batch_channel     ON import_batches(source_channel);
```

**回滚整批**的实现：
1. 找出该批所有 `raw_imports.import_action = 'merged_as_refund'`，把对应主表 transaction 的 `refunded_amount` 减回去，重新设置 `status`
2. 找出该批所有 `raw_imports.import_action ∈ ('created','unmatched_refund')`，删除对应的主表 transaction（外键 ON DELETE SET NULL 会把 raw_imports.linked_transaction_id 清空）
3. import_batches.status = 'reverted'

> 注意：`raw_imports` 保留不删，留作审计。

---

### 2.7 `category_rules` — 关键词归类规则

```sql
CREATE TABLE category_rules (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  keyword             TEXT NOT NULL,              -- 子串关键词，如"美团外卖"
  match_field         TEXT NOT NULL DEFAULT 'any',
                          -- 'counter_party' | 'product_desc' | 'any'
  target_category_id  INTEGER NOT NULL REFERENCES categories(id),
  priority            INTEGER NOT NULL DEFAULT 0, -- 数字越大越优先
  note                TEXT,
  created_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CHECK (match_field IN ('counter_party','product_desc','any'))
);

CREATE INDEX idx_category_rules_priority ON category_rules(priority);
```

**匹配逻辑**：
- 导入时读取所有规则，按 `priority DESC`、`keyword` 长度 DESC 排序。
- `match_field = 'counter_party'` 时只匹配交易对手方。
- `match_field = 'product_desc'` 时只匹配商品说明。
- `match_field = 'any'` 时任一字段包含关键词即命中。
- 命中第一条规则后直接使用 `target_category_id`，不继续匹配后续规则。
- 未命中任何规则时，使用系统类目"未分类"。

**维护逻辑**：
- seed 可插入高置信度常用关键词规则。
- 用户可在配置页查看 / 新增 / 编辑 / 删除规则。
- 修改规则只影响未来导入；历史交易需要手动批量改类目或重新导入。

---

## 3. 关键查询示例

### 3.1 计算某账户当前余额

```sql
SELECT
  a.opening_balance
  + COALESCE((SELECT SUM(amount) FROM transactions
              WHERE account_id = a.id AND type = 'income'), 0)
  - COALESCE((SELECT SUM(amount - refunded_amount) FROM transactions
              WHERE account_id = a.id AND type = 'expense'), 0)
  + COALESCE((SELECT SUM(amount) FROM transactions
              WHERE to_account_id = a.id AND type = 'transfer'), 0)
  - COALESCE((SELECT SUM(amount) FROM transactions
              WHERE from_account_id = a.id AND type = 'transfer'), 0)
  + COALESCE((SELECT SUM(amount) FROM transactions
              WHERE account_id = a.id AND type = 'adjustment'), 0)
  AS current_balance
FROM accounts a
WHERE a.id = ?;
```

> 实际实现可考虑物化一个 `account_balances` 视图或维护一个"快照表"加速。首版直接计算，量级小不会有性能问题。

### 3.2 月度收支汇总

```sql
SELECT
  strftime('%Y-%m', occurred_at) AS month,
  type,
  SUM(CASE WHEN type='expense' THEN amount - refunded_amount ELSE amount END) AS total
FROM transactions
WHERE type IN ('expense','income')
  AND occurred_at >= ? AND occurred_at < ?
GROUP BY month, type;
```

### 3.3 类目分布（饼图数据）

```sql
SELECT
  c.id, c.name, p.name AS parent_name,
  SUM(t.amount - t.refunded_amount) AS total
FROM transactions t
JOIN categories c ON t.category_id = c.id
LEFT JOIN categories p ON c.parent_id = p.id
WHERE t.type = 'expense'
  AND t.occurred_at >= ? AND t.occurred_at < ?
GROUP BY c.id;
```

### 3.4 信用卡待对账：缺哪些时间段的支付宝/微信数据

```sql
-- 给定信用卡账单 batch
SELECT b.period_start, b.period_end,
       (SELECT MIN(occurred_at) FROM transactions
        WHERE source_channel IN ('alipay','wechat')
          AND occurred_at <= b.period_start) IS NOT NULL AS has_data_before,
       (SELECT MAX(occurred_at) FROM transactions
        WHERE source_channel IN ('alipay','wechat')
          AND occurred_at >= b.period_end) IS NOT NULL AS has_data_after
FROM import_batches b
WHERE b.source_channel IN ('abc_creditcard','cmb_creditcard');
```

### 3.5 未分类待处理交易数

```sql
SELECT COUNT(*) FROM transactions t
JOIN categories c ON t.category_id = c.id
WHERE c.name = '未分类' AND c.is_system = 1;
```

---

## 4. 初始 Seed 数据

新建数据库时应该自动插入：

### 4.1 类目（详见产品设计文档 §5.2）

按 11 + 3 + 3（系统类目）的列表全部插入。

### 4.2 默认账户骨架（首次启动引导用户完善）

不预设具体账户（每个用户的账户不同）。但首启动时引导用户至少创建：
- 一个储蓄卡账户（资产）
- 一个支付宝余额账户（资产）
- 一个微信零钱账户（资产）
- 一张主信用卡（负债，可空）

每个账户的 `match_keys` 需要用户配置（用于解析时匹配）。

### 4.3 系统强制创建的虚拟账户

首次初始化时自动插入一条记录，**不由用户手动创建**：

| name | account_type | sub_type | match_keys | 用途 |
|---|---|---|---|---|
| 代付（老婆） | asset | proxy_payment | `[]` | 承接亲属卡 / 亲友代付的 transfer 目的账户 |

代付规则（见产品设计 §9）会强制使用该账户作为 `to_account_id`。该账户允许重命名，但不允许删除。

---

## 5. 一些设计取舍说明

### 5.1 为什么用单表 `transactions` 而非"复式记账"

- 复式记账（double-entry）每笔拆借/贷两条，理论严谨但对单用户家庭记账过度
- 单表 + type 字段足够覆盖支出/收入/转账/调整四种语义
- 未来真需要更严谨的会计，再迁移代价也不大

### 5.2 为什么 `account_id` 与 `from/to_account_id` 不合并

- 不同 type 下账户语义不同（一边还是两边），用统一字段需要额外的方向标记，反而绕
- 单独 nullable 列 + CHECK 约束直观，查询时少一层 case-when

### 5.3 为什么 `raw_imports` 不归一化字段

- 各渠道字段差异大（支付宝有"商家订单号"、信用卡 PDF 没有），强行归一化会丢信息
- JSON `raw_data` 保留全部，需要时按渠道解析；只把高频字段（amount/date/order_id）抽出来索引

### 5.4 为什么没有 `tags` 表

- 项目维度 + 类目维度足够覆盖常见场景
- 标签（多对多、无时间）容易引发"打不打标"的纠结，第一版克制不做
- 真需要再加成本不大（一张 `tags` 表 + `transaction_tags` 关联表）

---

## 6. 未来可能加的表（非首版）

- `tags` + `transaction_tags`：标签维度
- `reconciliation_runs`：每月对账结果留档
- `budgets`：按类目设月度上限
- `audit_log`：所有写操作流水
- `users` + `ledgers`：多用户、多账本
