<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'

const route = useRoute()

interface Txn {
  id: number
  type: string
  occurred_at: string
  amount: string
  net_amount: string
  refunded_amount: string
  status: string
  category_id: number | null
  category_name: string | null
  project_id: number | null
  project_name: string | null
  account_id: number | null
  from_account_id: number | null
  to_account_id: number | null
  account_name: string | null
  from_account_name: string | null
  to_account_name: string | null
  counter_party: string | null
  product_desc: string | null
  note: string | null
}

interface Category {
  id: number
  name: string
  parent_id: number | null
  applies_to: string
}

interface Account {
  id: number
  name: string
}

interface Project {
  id: number
  name: string
  status: string
}

// ─── State ────────────────────────────────────────────────────────────────────
const txns = ref<Txn[]>([])
const total = ref(0)
const loading = ref(false)
const categories = ref<Category[]>([])
const accounts = ref<Account[]>([])
const projects = ref<Project[]>([])

const filters = ref<{
  account_id: number | undefined
  category_id: number | undefined
  type: string | undefined
  project_id: number | undefined
  keyword: string
  dates: [string, string] | null
  daifu: boolean
}>({ account_id: undefined, category_id: undefined, type: undefined, project_id: undefined, keyword: '', dates: null, daifu: false })

const page = ref(1)
const pageSize = 50
// 排序：null=默认(时间倒序) | 'amount_asc' | 'amount_desc'
const sort = ref<string | null>(null)

// ─── Batch selection ──────────────────────────────────────────────────────────
const selectedIds = ref<number[]>([])
const batchCatId = ref<number | null>(null)

function onSelectionChange(rows: Txn[]) {
  selectedIds.value = rows.map((r) => r.id)
}

async function applyBatchCategory() {
  if (!selectedIds.value.length) {
    ElMessage.warning('请先勾选流水')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将 ${selectedIds.value.length} 笔流水的类目批量修改？`,
      '批量修改类目',
      { confirmButtonText: '确定', cancelButtonText: '取消' },
    )
    const { data } = await api.post('/api/transactions/batch-category', {
      ids: selectedIds.value,
      category_id: batchCatId.value || null,
    })
    ElMessage.success(`已更新 ${data.updated} 笔`)
    selectedIds.value = []
    batchCatId.value = null
    await loadTxns()
  } catch {
    // cancelled
  }
}

// ─── Edit dialog ──────────────────────────────────────────────────────────────
const editVisible = ref(false)
const editRow = ref<Txn | null>(null)
const editForm = ref({
  occurred_at: '',
  amount: 0,
  type: '',
  account_id: null as number | null,
  from_account_id: null as number | null,
  to_account_id: null as number | null,
  category_id: null as number | null,
  project_id: null as number | null,
  counter_party: '',
  product_desc: '',
  note: '',
})

function openEdit(row: Txn) {
  editRow.value = row
  editForm.value = {
    occurred_at: row.occurred_at.slice(0, 16),
    amount: parseFloat(String(row.amount ?? '0')),
    type: row.type,
    account_id: row.account_id,
    from_account_id: row.from_account_id,
    to_account_id: row.to_account_id,
    category_id: row.category_id,
    project_id: row.project_id,
    counter_party: row.counter_party ?? '',
    product_desc: row.product_desc ?? '',
    note: row.note ?? '',
  }
  editVisible.value = true
}

async function saveEdit() {
  if (!editRow.value) return
  try {
    await api.put(`/api/transactions/${editRow.value.id}`, {
      occurred_at: editForm.value.occurred_at + ':00',
      amount: editForm.value.amount,
      account_id: editForm.value.account_id || null,
      from_account_id: editForm.value.from_account_id || null,
      to_account_id: editForm.value.to_account_id || null,
      category_id: editForm.value.category_id || null,
      project_id: editForm.value.project_id || null,
      counter_party: editForm.value.counter_party || null,
      product_desc: editForm.value.product_desc || null,
      note: editForm.value.note || null,
    })
    ElMessage.success('已保存')
    editVisible.value = false
    await loadTxns()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

// ─── Helpers ──────────────────────────────────────────────────────────────────
const num = (s: string | number) => parseFloat(String(s ?? '0'))
const fmt = (s: string | number) =>
  num(s).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

const typeLabel: Record<string, string> = {
  expense: '支出',
  income: '收入',
  transfer: '转账',
  adjustment: '调整',
}
// 类目选择器：一级/二级两层级联（cascader），按收入/支出过滤
interface CascOption { value: number; label: string; children?: CascOption[] }

function buildTree(type?: 'expense' | 'income'): CascOption[] {
  const match = (c: Category) =>
    !type || c.applies_to === type || c.applies_to === 'both'
  return categories.value
    .filter((c) => c.parent_id === null && match(c))
    .map((root) => {
      const kids = categories.value
        .filter((c) => c.parent_id === root.id && match(c))
        .map((c) => ({ value: c.id, label: c.name }))
      return {
        value: root.id,
        label: root.name,
        children: kids.length ? kids : undefined,
      }
    })
}
const expenseTree = computed(() => buildTree('expense'))
const incomeTree = computed(() => buildTree('income'))
const allTree = computed(() => buildTree())
// checkStrictly：允许选一级或二级；emitPath:false：只回传类目 id；hover 展开更快
const cascaderProps = { checkStrictly: true, emitPath: false, expandTrigger: 'hover' as const }
function treeFor(type: string): CascOption[] {
  return type === 'income' ? incomeTree.value : expenseTree.value
}

function accountText(row: Txn): string {
  if (row.type === 'transfer') {
    return `${row.from_account_name ?? '?'} → ${row.to_account_name ?? '?'}`
  }
  return row.account_name ?? '-'
}

// ─── Loaders ─────────────────────────────────────────────────────────────────
async function loadMeta() {
  const [cats, accs, projs] = await Promise.all([
    api.get('/api/categories'),
    api.get('/api/accounts'),
    api.get('/api/projects'),
  ])
  categories.value = cats.data
  accounts.value = accs.data
  projects.value = projs.data
}

async function loadTxns() {
  loading.value = true
  try {
    const params: Record<string, unknown> = {
      limit: pageSize,
      offset: (page.value - 1) * pageSize,
    }
    if (filters.value.account_id) params.account_id = filters.value.account_id
    if (filters.value.category_id) params.category_id = filters.value.category_id
    if (filters.value.type) params.type = filters.value.type
    if (filters.value.project_id) params.project_id = filters.value.project_id
    if (filters.value.keyword) params.keyword = filters.value.keyword
    if (filters.value.daifu) params.daifu = true
    if (sort.value) params.sort = sort.value
    if (filters.value.dates) {
      params.start_date = filters.value.dates[0]
      params.end_date = filters.value.dates[1]
    }
    const { data } = await api.get('/api/transactions', { params })
    txns.value = data.items
    total.value = data.total
  } catch {
    ElMessage.error('加载流水失败')
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  loadTxns()
}

function resetFilters() {
  filters.value = {
    account_id: undefined, category_id: undefined, type: undefined,
    project_id: undefined, keyword: '', dates: null, daifu: false,
  }
  page.value = 1
  loadTxns()
}

const hasActiveFilter = computed(() =>
  !!(filters.value.account_id || filters.value.category_id || filters.value.type ||
    filters.value.project_id || filters.value.keyword || filters.value.dates ||
    filters.value.daifu),
)

function onPageChange(p: number) {
  page.value = p
  loadTxns()
}

function onSortChange({ prop, order }: { prop: string; order: string | null }) {
  if (prop !== 'net_amount') return
  sort.value =
    order === 'ascending' ? 'amount_asc' : order === 'descending' ? 'amount_desc' : null
  page.value = 1
  loadTxns()
}

// ─── Inline note ─────────────────────────────────────────────────────────────
const editingNoteId = ref<number | null>(null)

async function saveNote(row: Txn) {
  editingNoteId.value = null
  try {
    await api.put(`/api/transactions/${row.id}`, { note: row.note || null })
  } catch {
    ElMessage.error('保存备注失败')
  }
}

// ─── Category inline change ───────────────────────────────────────────────────
async function changeCategory(row: Txn) {
  try {
    await api.put(`/api/transactions/${row.id}`, { category_id: row.category_id })
    ElMessage.success('类目已更新')
  } catch {
    ElMessage.error('更新失败')
  }
}

// ─── AI categorize ────────────────────────────────────────────────────────────
async function runAi() {
  loading.value = true
  try {
    const { data } = await api.post('/api/transactions/ai-categorize')
    if (!data.available) {
      ElMessage.warning(data.message || 'AI 不可用')
    } else {
      ElMessage.success(`AI 归类完成：处理 ${data.processed} 笔，更新 ${data.updated} 笔`)
      await loadTxns()
    }
  } catch {
    ElMessage.error('AI 归类失败')
  } finally {
    loading.value = false
  }
}

// ─── 规则重新归类 ────────────────────────────────────────────────────────────
async function runReapplyRules() {
  loading.value = true
  try {
    const { data } = await api.post('/api/category-rules/reapply-unclassified')
    ElMessage.success(`已扫描 ${data.scanned} 笔未分类，更新 ${data.updated} 笔`)
    await loadTxns()
  } catch {
    ElMessage.error('规则归类失败')
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  const q = route.query
  if (q.daifu) filters.value.daifu = true
  if (q.type) filters.value.type = String(q.type)
  if (q.category) filters.value.category_id = Number(q.category)
  if (q.keyword) filters.value.keyword = String(q.keyword)
  if (q.start && q.end) filters.value.dates = [String(q.start), String(q.end)]
  await loadMeta()
  await loadTxns()
})
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="ph-title">交易流水</h2>
        <div class="ph-sub">共 {{ total.toLocaleString() }} 笔 · 双击行可编辑</div>
      </div>
      <div class="ph-actions">
        <el-button @click="runReapplyRules">按规则归类未分类</el-button>
        <el-button @click="runAi">AI 归类未分类</el-button>
      </div>
    </div>

    <div class="filter-bar">
      <el-select v-model="filters.type" clearable placeholder="类型" class="f-item" style="width: 108px">
        <el-option label="支出" value="expense" />
        <el-option label="收入" value="income" />
        <el-option label="转账" value="transfer" />
        <el-option label="调整" value="adjustment" />
      </el-select>
      <el-select v-model="filters.account_id" clearable filterable placeholder="账户" class="f-item" style="width: 160px">
        <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
      </el-select>
      <el-cascader
        v-model="filters.category_id"
        :options="allTree"
        :props="cascaderProps"
        clearable
        filterable
        placeholder="类目"
        class="f-item"
        style="width: 180px"
      />
      <el-select v-model="filters.project_id" clearable placeholder="项目" class="f-item" style="width: 130px">
        <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
      </el-select>
      <el-date-picker
        v-model="filters.dates"
        type="daterange"
        value-format="YYYY-MM-DD"
        start-placeholder="开始"
        end-placeholder="结束"
        class="f-item"
        style="width: 230px"
        unlink-panels
      />
      <el-input
        v-model="filters.keyword"
        placeholder="搜索商户 / 商品"
        clearable
        class="f-item f-grow"
        @keyup.enter="search"
      />
      <el-checkbox v-model="filters.daifu" class="f-daifu" @change="search">仅代付</el-checkbox>
      <div class="f-actions">
        <el-button type="primary" @click="search">查询</el-button>
        <el-button v-if="hasActiveFilter" text @click="resetFilters">重置</el-button>
      </div>
    </div>

    <!-- Batch actions bar -->
    <div v-if="selectedIds.length" class="batch-bar">
      <span class="batch-info">已选 {{ selectedIds.length }} 笔</span>
      <el-cascader
        v-model="batchCatId"
        :options="allTree"
        :props="cascaderProps"
        clearable
        filterable
        placeholder="批量设置类目（留空=清除）"
        style="width: 260px"
      />
      <el-button type="primary" size="small" @click="applyBatchCategory">应用</el-button>
    </div>

    <el-card shadow="never">
      <el-table
        :data="txns"
        v-loading="loading"
        stripe
        size="small"
        @selection-change="onSelectionChange"
        @row-dblclick="openEdit"
        @sort-change="onSortChange"
      >
        <el-table-column type="selection" width="42" />
        <el-table-column label="时间" width="132">
          <template #default="{ row }">{{ row.occurred_at.replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="类型" width="72">
          <template #default="{ row }">
            <span class="type-badge" :class="row.type">{{ typeLabel[row.type] }}</span>
          </template>
        </el-table-column>
        <el-table-column label="商户" min-width="140">
          <template #default="{ row }">
            {{ row.counter_party || '-' }}
            <el-tag
              v-if="row.note === '亲友代付'"
              size="small"
              type="warning"
              effect="light"
              disable-transitions
              class="daifu-tag"
            >代付</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="商品说明" min-width="180">
          <template #default="{ row }">
            <span class="desc">{{ row.product_desc || '' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="备注" min-width="140">
          <template #default="{ row }">
            <el-input
              v-if="editingNoteId === row.id"
              v-model="row.note"
              size="small"
              placeholder="添加备注…"
              clearable
              autofocus
              @blur="saveNote(row)"
              @keyup.enter="saveNote(row)"
              @keyup.esc="editingNoteId = null"
            />
            <span
              v-else
              class="note-cell"
              :class="{ 'note-empty': !row.note }"
              @click="editingNoteId = row.id"
            >{{ row.note || '' }}</span>
          </template>
        </el-table-column>
        <el-table-column label="类目" width="220">
          <template #default="{ row }">
            <el-cascader
              v-if="row.type === 'expense' || row.type === 'income'"
              v-model="row.category_id"
              :options="treeFor(row.type)"
              :props="cascaderProps"
              size="small"
              filterable
              clearable
              placeholder="未分类"
              style="width: 100%"
              @change="changeCategory(row)"
            />
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="项目" width="100">
          <template #default="{ row }">
            <span v-if="row.project_name" class="proj-tag">{{ row.project_name }}</span>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="账户" min-width="160">
          <template #default="{ row }">{{ accountText(row) }}</template>
        </el-table-column>
        <el-table-column
          label="金额"
          width="130"
          align="right"
          prop="net_amount"
          sortable="custom"
        >
          <template #default="{ row }">
            <span :class="row.type">
              {{ row.type === 'expense' ? '-' : row.type === 'income' ? '+' : '' }}¥{{ fmt(row.net_amount) }}
            </span>
            <el-tag
              v-if="row.status === 'partial_refunded' || row.status === 'fully_refunded'"
              size="small"
              type="info"
            >退</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="60">
          <template #default="{ row }">
            <el-button type="primary" link size="small" @click="openEdit(row)">编辑</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          layout="total, prev, pager, next"
          :total="total"
          :page-size="pageSize"
          :current-page="page"
          @current-change="onPageChange"
        />
      </div>
    </el-card>

    <!-- Full edit dialog -->
    <el-dialog v-model="editVisible" title="编辑流水" width="480px">
      <el-form :model="editForm" label-width="80px" size="small">
        <el-form-item label="时间">
          <el-input v-model="editForm.occurred_at" type="datetime-local" style="width: 100%" />
        </el-form-item>
        <el-form-item label="金额">
          <el-input-number
            v-model="editForm.amount"
            :precision="2"
            :min="0"
            style="width: 100%"
            controls-position="right"
          />
        </el-form-item>
        <!-- expense / income -->
        <template v-if="editForm.type === 'expense' || editForm.type === 'income'">
          <el-form-item label="账户">
            <el-select v-model="editForm.account_id" style="width: 100%">
              <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="类目">
            <el-cascader
              v-model="editForm.category_id"
              :options="treeFor(editForm.type)"
              :props="cascaderProps"
              clearable
              filterable
              placeholder="未分类"
              style="width: 100%"
            />
          </el-form-item>
        </template>
        <!-- transfer -->
        <template v-else-if="editForm.type === 'transfer'">
          <el-form-item label="转出账户">
            <el-select v-model="editForm.from_account_id" style="width: 100%">
              <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="转入账户">
            <el-select v-model="editForm.to_account_id" style="width: 100%">
              <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
            </el-select>
          </el-form-item>
        </template>
        <el-form-item label="项目">
          <el-select v-model="editForm.project_id" clearable style="width: 100%">
            <el-option v-for="p in projects" :key="p.id" :label="p.name" :value="p.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="商户">
          <el-input v-model="editForm.counter_party" />
        </el-form-item>
        <el-form-item label="商品说明">
          <el-input v-model="editForm.product_desc" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="editForm.note" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button type="primary" @click="saveEdit">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page {
  width: 100%;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--radius);
}
.f-grow { flex: 1; min-width: 160px; }
.f-daifu { margin: 0 4px; }
.daifu-tag { margin-left: 6px; }
.f-actions {
  display: flex;
  gap: 6px;
  margin-left: auto;
}
.batch-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-7);
  border-radius: 4px;
  margin-bottom: 10px;
}
.batch-info {
  font-size: 13px;
  color: var(--el-color-primary);
  white-space: nowrap;
}
.expense { color: var(--neg); }
.income  { color: var(--pos); }
/* 类型徽标：中性、克制，与金额同色系 */
.type-badge {
  display: inline-block;
  font-size: 12px;
  font-weight: 500;
  padding: 1px 8px;
  border-radius: 999px;
  line-height: 1.7;
}
.type-badge.expense { background: rgba(192, 90, 83, 0.12); color: var(--neg); }
.type-badge.income { background: rgba(63, 143, 95, 0.12); color: var(--pos); }
.type-badge.transfer { background: var(--bg-muted); color: var(--fg-secondary); }
.type-badge.adjustment { background: var(--el-color-warning-light-9); color: var(--el-color-warning); }
.transfer, .adjustment { color: var(--el-text-color-secondary); }
.muted { color: var(--el-text-color-placeholder); }
.desc {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.proj-tag {
  display: inline-block;
  font-size: 11px;
  padding: 1px 6px;
  background: var(--el-color-warning-light-8);
  color: var(--el-color-warning-dark-2);
  border-radius: 10px;
}
.pager {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}
.note-cell {
  cursor: text;
  display: block;
  min-height: 20px;
  border-radius: 3px;
  padding: 0 2px;
  line-height: 20px;
}
.note-cell:hover { background: var(--el-fill-color-light); }
.note-empty { color: var(--el-text-color-placeholder); }

/* 行内类目级联：默认无边框、透明，像可编辑单元格；hover/聚焦才浮现边框与箭头 */
:deep(.el-table__body .el-cascader .el-input__wrapper) {
  box-shadow: none;
  background: transparent;
  padding: 0 4px;
  cursor: pointer;
  transition: box-shadow 0.12s ease, background 0.12s ease;
}
:deep(.el-table__body .el-cascader:hover .el-input__wrapper),
:deep(.el-table__body .el-cascader .el-input__wrapper.is-focus) {
  box-shadow: 0 0 0 1px var(--border) inset;
  background: var(--bg);
}
:deep(.el-table__body .el-cascader .el-input__suffix) {
  opacity: 0;
  transition: opacity 0.12s ease;
}
:deep(.el-table__body .el-cascader:hover .el-input__suffix),
:deep(.el-table__body .el-cascader .el-input__wrapper.is-focus .el-input__suffix) {
  opacity: 0.55;
}
:deep(.el-table__body .el-cascader .el-input__inner) { cursor: pointer; }
</style>
