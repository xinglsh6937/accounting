# 个人记账系统

本项目是一个**完全本地运行**的个人记账系统，支持多渠道账单导入、交易管理、分类规则、账户余额、统计看板和随手记历史数据迁移。所有账单与数据库均保存在本地，不依赖任何云端服务。

> ⚠️ **数据隐私说明**：本仓库**不包含任何真实财务数据**。账本数据库（`data/ledger.db`）、随手记导出（`随手记账单.xlsx`）以及 `samples/` 下的各渠道真实对账单都属于个人隐私，仅保存在本地、已被 `.gitignore` 排除，不会提交到仓库。`samples/` 缺失时，依赖真实样本的解析器单元测试会自动 `pytest.skip`，其余测试照常运行；如需复跑解析器测试，请自行在 `samples/` 下放入对应渠道的账单文件。

## 技术栈

- 后端：FastAPI、SQLAlchemy、Alembic、SQLite
- 前端：Vue 3、Vite、Element Plus、ECharts
- 包管理：`uv`、`npm`
- 测试：`pytest`

## 快速启动

推荐使用一键启动脚本：

```bash
git clone <your-repo-url> accounting
cd accounting
./start.sh
```

脚本会自动：

- 检查并初始化 `data/ledger.db`
- 检查并安装前端 `node_modules`
- 启动后端 `http://127.0.0.1:9000`
- 启动前端 `http://127.0.0.1:5273`

停止服务时，在脚本所在终端按 `Ctrl+C`。

## 手动启动

初始化数据库：

```bash
uv run python scripts/init_db.py
```

启动后端：

```bash
uv run python -m app.runserver
```

另开一个终端启动前端：

```bash
cd frontend
npm install
npm run dev
```

## 环境变量

可复制 `.env.example` 为 `.env`：

```bash
cp .env.example .env
```

主要配置：

- `ANTHROPIC_API_KEY`：AI 归类功能使用；不配置时其余功能正常
- `PORT`：后端端口，默认 `9000`

## 常用命令

运行测试：

```bash
uv run --extra dev pytest
```

重置数据库和 seed 数据：

```bash
uv run python scripts/reset_data.py
```

完全重置数据库：

```bash
uv run python scripts/reset_all.py
```

导入随手记历史账单：

```bash
uv run python scripts/import_suishouji.py --xlsx 随手记账单.xlsx --replace
```

## 目录结构

```text
app/                  FastAPI 后端应用
  api/                API 路由
  core/               配置、数据库、seed 数据
  models/             SQLAlchemy 模型
  parsers/            各渠道账单解析器
  schemas/            Pydantic schema
  services/           业务逻辑
alembic/              数据库迁移
docs/                 产品、数据模型、技术文档
frontend/             Vue 前端
samples/              示例账单文件
scripts/              初始化、重置、导入和校验脚本
tests/                测试
data/                 本地 SQLite 数据库目录
```

## 开发说明

开发模式下，Vite 前端运行在 `5173`，并把 `/api` 和 `/health` 代理到后端 `9000`。生产模式可先执行 `npm run build` 生成 `frontend/dist`，后端会自动挂载该目录作为静态前端资源。
