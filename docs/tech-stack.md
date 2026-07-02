# 个人记账系统 · 技术栈与工程结构

最后更新：2026-05-31

本文档记录技术选型与项目目录结构。配套 [产品设计](product-design.md) 与 [数据模型](data-model.md)。

---

## 1. 技术栈选型

### 1.1 后端

| 用途 | 选型 | 理由 |
|---|---|---|
| 语言 | **Python 3.12** | 稳定、生态兼容最好；写到 `.python-version` |
| Web 框架 | **FastAPI** | 自动 OpenAPI、原生异步、Pydantic 校验 |
| ORM | **SQLAlchemy 2.x** | 行业标准、迁移工具齐全 |
| 数据库 | **SQLite** | 本地单用户、零运维、单文件备份 |
| 迁移 | **Alembic** | 与 SQLAlchemy 配套 |
| 测试 | **pytest** | 默认 |
| 包管理 | **uv** | 已被用户使用 |
| 静态类型 | mypy（可选） | 中型项目能显著降低 bug |

### 1.2 文件解析

| 渠道 | 库 | 备注 |
|---|---|---|
| 支付宝 csv | 标准库 `csv` + `codecs` | 注意 GB18030 编码、CRLF/LF 混杂、表头前 24 行元信息 |
| 微信 xlsx | `openpyxl` | 表头第 18 行（0-indexed 17） |
| 京东 csv | 标准库 `csv` | UTF-8 with BOM，表头第 23 行 |
| 淘宝 xlsx | `openpyxl` | 表头第 1 行；多商品同订单时后续行的"订单号"列为空 |
| 信用卡 / 储蓄卡 PDF | `pypdf` | 文本可提取，按行 + 正则解析 |

### 1.3 LLM 推理（AI 归类）

| 用途 | 选型 |
|---|---|
| SDK | `anthropic` Python SDK |
| 模型 | Claude Haiku（首选，便宜快）/ Claude Sonnet（不够准时升级） |
| 触发 | 用户手动点 "AI 批量推理" 按钮，不在导入时实时调用 |
| 输入 | 未分类交易的商户名、商品说明、金额、方向和可选渠道信息 |
| 接入时机 | **M1 即接入**（首版就要可用） |

API key 通过环境变量 `ANTHROPIC_API_KEY` 注入，UI 上可以在"系统设置"页配置/更新。

### 1.4 前端

**定稿**：Vue 3 + Vite + Element Plus + TypeScript

- 路由：Vue Router
- 状态管理：Pinia（按需）
- HTTP 客户端：axios 或 fetch wrapper
- 图表：ECharts（饼图 / 折线 / 旭日图）

构建产物输出到 `frontend/dist`，由 FastAPI 静态挂载。

### 1.5 部署与访问

| 用途 | 选型 |
|---|---|
| 服务进程 | uvicorn |
| 后端 + 前端同源 | FastAPI 挂载 `frontend/dist` 静态目录 |
| 默认端口 | `9000`（生产）/ `8000`（dev） |
| 访问范围 | **仅 localhost**，不暴露到网络 |
| 认证 | **无**（单机自用，不需要登录） |
| 数据备份 | 简单 `cp data/ledger.db ...` 即可；后续可考虑定时备份 |

---

## 2. 项目目录结构

```
accounting/
├── README.md
├── pyproject.toml              # uv / Python 项目配置
├── alembic.ini
├── alembic/                    # 数据库迁移
│   ├── env.py
│   └── versions/
├── app/                        # 后端代码
│   ├── __init__.py
│   ├── main.py                 # FastAPI 入口
│   ├── runserver.py
│   ├── core/                   # 配置、日志、依赖注入
│   │   ├── config.py
│   │   ├── db.py
│   │   └── seed.py             # 系统类目/默认数据 seed
│   ├── models/                 # SQLAlchemy 模型
│   │   ├── account.py
│   │   ├── category.py
│   │   ├── project.py
│   │   ├── transaction.py
│   │   ├── raw_import.py
│   │   ├── import_batch.py
│   │   └── category_rule.py
│   ├── schemas/                # Pydantic schema
│   ├── repositories/           # 数据访问层
│   ├── services/               # 业务逻辑层
│   │   ├── balance.py
│   │   ├── transaction_service.py
│   │   ├── import_service.py
│   │   ├── refund_matching.py
│   │   ├── categorizer.py      # 关键词规则归类
│   │   ├── reconciliation.py
│   │   └── ai_inference.py
│   ├── parsers/                # 各渠道解析器
│   │   ├── base.py             # 解析器基类
│   │   ├── alipay.py
│   │   ├── wechat.py
│   │   ├── jd.py
│   │   ├── taobao.py
│   │   ├── abc_creditcard.py
│   │   ├── cmb_creditcard.py
│   │   ├── cmb_savingcard.py
│   │   └── detect.py           # 自动识别渠道
│   ├── api/                    # 路由层
│   │   ├── accounts.py
│   │   ├── categories.py
│   │   ├── projects.py
│   │   ├── transactions.py
│   │   ├── imports.py
│   │   ├── stats.py
│   │   ├── mappings.py
│   │   └── settings.py
│   └── utils/
├── frontend/                   # 前端代码（待定具体框架后填充）
│   ├── package.json
│   ├── vite.config.ts
│   ├── src/
│   │   ├── pages/
│   │   ├── components/
│   │   └── api/
│   └── dist/                   # 构建产物，uvicorn 挂载
├── data/                       # 运行时数据
│   ├── ledger.db               # SQLite 数据库
│   └── backups/                # 数据库备份
├── samples/                    # 账单样本（开发/测试用）
│   ├── alipay/
│   ├── wechat/
│   ├── creditcard/
│   ├── savingcard/
│   ├── 电商/
│   └── 导出方式.md
├── docs/
│   ├── product-design.md       # 产品设计
│   ├── data-model.md           # 数据模型
│   └── tech-stack.md           # 本文件
├── tests/
│   ├── conftest.py
│   ├── test_parsers/           # 每个 parser 一个单元测试
│   ├── test_services/
│   └── test_api/
├── scripts/
│   ├── init_db.py              # 初始化数据库 + seed
│   ├── reparse_batch.py        # 用新解析器重跑某批 raw_imports
│   └── backup.sh
└── _legacy/                    # 旧版代码（参考用，不参与构建）
```

---

## 3. 模块职责说明

### 3.1 `parsers/`

每个渠道一个文件，输入是原始文件路径，输出是一组 **标准化的 raw row 字典**（不依赖数据库）：

```python
class ParsedRow(TypedDict):
    occurred_at: datetime
    amount: Decimal
    direction: Literal['expense','income','neutral']  # 收/支
    counter_party: str | None
    product_desc: str | None
    payment_method: str | None                   # 原始"支付方式"字符串
    source_category: str | None                  # 渠道分类
    source_order_id: str | None
    source_merchant_order_id: str | None
    source_status: str | None                    # 交易状态
    discounts: str | None
    extra: dict                                  # 各渠道特有字段
```

所有解析器实现 `parse(file_path) -> Iterable[ParsedRow]` 接口。

### 3.2 `services/import_service.py`

编排导入全流程：
1. 调用 detect 识别渠道
2. 调用对应 parser
3. 在预览模式下用 savepoint 模拟写入，在确认模式下正式写入
4. 跑预处理（代付转账、去重、退款匹配、归类）
5. 写 raw_imports 审计层、transactions 主表和 import_batches 批次记录
6. 用户可在预览确认时覆盖账户 / 类目，并可回写账户 match_keys

### 3.3 `services/categorizer.py`

实现产品设计 §6 的关键词规则归类：
1. 加载 `category_rules`
2. 按 `priority DESC`、关键词长度 DESC 匹配 `counter_party` / `product_desc`
3. 命中则返回目标类目
4. 未命中则返回系统类目"未分类"

AI 归类在 `services/ai_inference.py` 中独立实现，由用户手动触发批量处理未分类交易。

### 3.4 `services/refund_matching.py`

实现产品设计 §4.4 的退款配对：
- 给一条退款 raw_row，查找它的原交易
- 各渠道的关联键不同（alipay 用订单号前缀、wechat 用商户单号、jd 用商品名）
- 返回原交易的 transaction_id 或 None

### 3.5 `services/balance.py`

封装余额计算（产品设计 §3.1 公式）。提供：
- `get_balance(account_id, as_of: datetime | None) -> Decimal`
- `get_all_balances(as_of: datetime | None) -> dict[int, Decimal]`

### 3.6 `services/reconciliation.py`

信用卡对账（产品设计 §10.3）：
- 给一个 import_batch_id（信用卡 PDF 那次导入），跑总额对账 + 逐笔对账
- 返回对账报告

---

## 4. 开发工作流

### 4.1 启动

```bash
uv sync --extra dev
uv run python scripts/init_db.py        # 首次初始化
uv run python -m app.runserver          # 启动服务
# 默认 http://127.0.0.1:9000
```

### 4.2 数据库迁移

```bash
uv run alembic revision --autogenerate -m "describe change"
uv run alembic upgrade head
```

### 4.3 测试

```bash
uv run pytest -q                        # 单元 + 集成测试
uv run pytest tests/test_parsers/ -v    # 只跑解析器测试
```

测试要覆盖：
- 每个 parser：用 `samples/` 下真实账单跑通，断言行数、字段、特殊行处理
- 每个 service：核心业务逻辑（去重、退款匹配、归类、余额）
- API 集成：FastAPI 的 TestClient 跑黑盒

---

## 5. 开发路线图

按"纵切"推进，每个里程碑都是一个完整可用的小切片。

### M0 · 项目骨架（~半天）
- `pyproject.toml` + `uv sync`（Python 3.12）
- FastAPI 启动 + `/health`
- Alembic 初始化 + 第一份迁移（8 张表）
- Seed：系统类目 + 账户别名（注：早期的"代付（老婆）"虚拟账户已废弃，代付现为支出+备注标记）
- 一个 `scripts/init_db.py` 跑通整套初始化

### M1 · 支付宝端到端纵切（主要里程碑）
- Alipay parser → ParsedRow
- 导入 API：upload csv → parse → dedup → 退款合并 → 代付（支出+标记）→ 关键词规则归类
- 账户/类目/交易 GET / PUT API + 余额计算
- 最简前端：上传页 / 流水页 / 账户余额卡片
- 走通后，"我能上传支付宝账单、看流水、看账户余额" = MVP 达成

### M2 · 其它渠道 parser
- WeChat → 京东 → 农行 PDF → 招行 PDF → 招行储蓄卡 PDF
- 每个 parser 独立单元测试

### M3 · 前端完善
- 总览页 / 统计页 / 配置子页（账户/类目/项目/关键词规则）/ 记一笔浮动表单

### M4 · 信用卡 PDF 对账
- 总额对账 + 逐笔对账
- "待对账" 提示与历史

### M5 · 高级功能
- AI 归类建议的审核与批量应用
- 项目维度的统计与汇总
- 数据备份策略
