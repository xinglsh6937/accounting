<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import api from '../api'

interface Account {
  id: number
  name: string
  account_type: string
  sub_type: string
  balance: string
  note: string | null
  statement_balance: string | null
  statement_balance_date: string | null
  reconcile_diff: string | null
}

const accounts = ref<Account[]>([])
const loading = ref(false)

const num = (s: string | number | null) => parseFloat(String(s ?? '0'))
const fmt = (s: string | number | null) =>
  num(s).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

const typeLabel = (t: string) => (t === 'asset' ? '资产' : '负债')
const isLiability = (a: Account) => a.account_type === 'liability'

function balanceKind(row: Account): 'asset-positive' | 'asset-negative' | 'liability-debt' | 'liability-credit' | 'zero' {
  const balance = num(row.balance)
  if (Math.abs(balance) < 0.005) return 'zero'
  if (isLiability(row)) {
    return balance < 0 ? 'liability-debt' : 'liability-credit'
  }
  return balance < 0 ? 'asset-negative' : 'asset-positive'
}

function balanceClass(row: Account) {
  const kind = balanceKind(row)
  if (kind === 'asset-positive') return 'pos'
  if (kind === 'liability-debt' || kind === 'asset-negative') return 'neg'
  if (kind === 'liability-credit') return 'warn'
  return 'muted-sm'
}

function balancePrefix(row: Account) {
  const kind = balanceKind(row)
  if (kind === 'liability-debt') return '欠款 '
  if (kind === 'liability-credit') return '溢缴 '
  return ''
}

function displayBalance(row: Account) {
  const balance = num(row.balance)
  return isLiability(row) ? Math.abs(balance) : balance
}

const totalAsset = computed(() =>
  accounts.value.filter((a) => a.account_type === 'asset').reduce((s, a) => s + num(a.balance), 0),
)
const totalLiability = computed(() =>
  accounts.value
    .filter((a) => a.account_type === 'liability' && num(a.balance) < 0)
    .reduce((s, a) => s + Math.abs(num(a.balance)), 0),
)
const netWorth = computed(() =>
  accounts.value.reduce((s, a) => s + num(a.balance), 0),
)

// 对账统计
const reconcileStats = computed(() => {
  const accs = accounts.value.filter((a) => a.statement_balance !== null)
  const mismatch = accs.filter((a) => Math.abs(num(a.reconcile_diff)) > 0.01)
  return { total: accs.length, mismatch: mismatch.length }
})

// 对账编辑
const editingId = ref<number | null>(null)
const editForm = ref({ statement_balance: 0, statement_balance_date: '' })

function startEdit(row: Account) {
  editingId.value = row.id
  editForm.value = {
    statement_balance: row.statement_balance !== null ? num(row.statement_balance) : 0,
    statement_balance_date: row.statement_balance_date || new Date().toISOString().slice(0, 10),
  }
}

async function saveEdit(row: Account) {
  try {
    await api.put(`/api/accounts/${row.id}`, {
      statement_balance: editForm.value.statement_balance,
      statement_balance_date: editForm.value.statement_balance_date,
    })
    ElMessage.success('已保存')
    editingId.value = null
    await load()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

async function clearReconcile(row: Account) {
  try {
    await api.put(`/api/accounts/${row.id}`, {
      statement_balance: null,
      statement_balance_date: null,
    })
    ElMessage.success('已清除对账')
    await load()
  } catch (e: any) {
    ElMessage.error('清除失败')
  }
}

async function reconcileToStatement(row: Account) {
  if (row.statement_balance === null) return
  try {
    await ElMessageBox.confirm(
      `将创建一笔余额调整，使「${row.name}」的系统余额对齐到账单期末 ¥${fmt(row.statement_balance)}（差额 ¥${fmt(row.reconcile_diff)}）。该调整可在流水中查看/删除。`,
      '按账单余额对平',
      { type: 'warning', confirmButtonText: '对平', cancelButtonText: '取消' },
    )
    await api.post(`/api/accounts/${row.id}/adjust`, {
      target_balance: num(row.statement_balance),
      note: `按账单余额对平 @ ${row.statement_balance_date}`,
    })
    ElMessage.success('已按账单余额对平')
    await load()
  } catch (e: any) {
    if (e !== 'cancel') ElMessage.error(e?.response?.data?.detail || '对平失败')
  }
}

function diffStatus(row: Account): 'match' | 'mismatch' | 'none' {
  if (row.statement_balance === null || row.reconcile_diff === null) return 'none'
  return Math.abs(num(row.reconcile_diff)) < 0.01 ? 'match' : 'mismatch'
}

async function load() {
  loading.value = true
  try {
    accounts.value = (await api.get('/api/accounts')).data
  } catch {
    ElMessage.error('加载账户失败')
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <h2>账户余额</h2>

    <el-row :gutter="16" class="cards">
      <el-col :span="6">
        <el-card shadow="never">
          <div class="card-label">资产合计</div>
          <div class="card-value asset">¥ {{ fmt(totalAsset) }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="never">
          <div class="card-label">负债合计</div>
          <div class="card-value liability">¥ {{ fmt(totalLiability) }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="never">
          <div class="card-label">净资产</div>
          <div class="card-value">¥ {{ fmt(netWorth) }}</div>
        </el-card>
      </el-col>
      <el-col :span="6">
        <el-card shadow="never" :class="{ 'rec-warn': reconcileStats.mismatch > 0 }">
          <div class="card-label">对账状态</div>
          <div class="card-value rec">
            <template v-if="reconcileStats.total === 0">
              <span class="muted">未设置</span>
            </template>
            <template v-else-if="reconcileStats.mismatch === 0">
              <span class="ok">✓ {{ reconcileStats.total }} 个全部对上</span>
            </template>
            <template v-else>
              <span class="warn">⚠ {{ reconcileStats.mismatch }}/{{ reconcileStats.total }} 不一致</span>
            </template>
          </div>
        </el-card>
      </el-col>
    </el-row>

    <el-card shadow="never">
      <el-table :data="accounts" v-loading="loading" stripe>
        <el-table-column prop="name" label="账户名称" min-width="160" />
        <el-table-column label="类型" width="80">
          <template #default="{ row }">
            <el-tag :type="row.account_type === 'asset' ? 'success' : 'warning'" disable-transitions size="small">
              {{ typeLabel(row.account_type) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="系统余额" width="140" align="right">
          <template #default="{ row }">
            <span :class="balanceClass(row)">{{ balancePrefix(row) }}¥ {{ fmt(displayBalance(row)) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="账单期末" width="240">
          <template #default="{ row }">
            <template v-if="editingId === row.id">
              <el-input-number
                v-model="editForm.statement_balance"
                :precision="2"
                size="small"
                style="width: 110px"
                controls-position="right"
              />
              <el-date-picker
                v-model="editForm.statement_balance_date"
                type="date"
                value-format="YYYY-MM-DD"
                size="small"
                style="width: 120px; margin-left: 4px"
              />
            </template>
            <template v-else-if="row.statement_balance !== null">
              <span>¥ {{ fmt(row.statement_balance) }}</span>
              <span class="muted-sm"> @ {{ row.statement_balance_date }}</span>
            </template>
            <span v-else class="muted-sm">—</span>
          </template>
        </el-table-column>
        <el-table-column label="对账差额" width="130" align="right">
          <template #default="{ row }">
            <template v-if="diffStatus(row) === 'match'">
              <span class="ok">✓ 对上</span>
            </template>
            <template v-else-if="diffStatus(row) === 'mismatch'">
              <span class="warn">{{ num(row.reconcile_diff) > 0 ? '+' : '' }}¥ {{ fmt(row.reconcile_diff) }}</span>
            </template>
            <span v-else class="muted-sm">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="180">
          <template #default="{ row }">
            <template v-if="editingId === row.id">
              <el-button type="primary" link size="small" @click="saveEdit(row)">保存</el-button>
              <el-button link size="small" @click="editingId = null">取消</el-button>
            </template>
            <template v-else>
              <el-button type="primary" link size="small" @click="startEdit(row)">
                {{ row.statement_balance !== null ? '更新对账' : '录入对账' }}
              </el-button>
              <el-button
                v-if="diffStatus(row) === 'mismatch'"
                type="warning"
                link
                size="small"
                @click="reconcileToStatement(row)"
              >对平</el-button>
              <el-button
                v-if="row.statement_balance !== null"
                type="danger"
                link
                size="small"
                @click="clearReconcile(row)"
              >清除</el-button>
            </template>
          </template>
        </el-table-column>
        <el-table-column prop="note" label="备注" min-width="120">
          <template #default="{ row }"><span class="muted-sm">{{ row.note || '' }}</span></template>
        </el-table-column>
      </el-table>
      <div class="hint">
        负债账户内部余额为负数表示欠款，为正数表示溢缴或历史期初欠款缺失。对账时请按系统余额方向录入账单期末。
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.page {
  max-width: 1280px;
  margin: 0 auto;
}
.cards { margin-bottom: 16px; }
.card-label {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.card-value {
  font-size: 24px;
  font-weight: 600;
  margin-top: 8px;
}
.card-value.rec { font-size: 16px; }
.card-value.asset { color: var(--el-color-success); }
.card-value.liability { color: var(--el-color-warning); }
.rec-warn { background: var(--el-color-warning-light-9); }
.ok { color: var(--el-color-success); font-weight: 600; }
.warn { color: var(--el-color-danger); font-weight: 600; }
.neg { color: var(--el-color-danger); }
.pos { color: var(--el-color-success); }
.muted { color: var(--el-text-color-placeholder); }
.muted-sm {
  color: var(--el-text-color-placeholder);
  font-size: 12px;
}
.hint {
  margin-top: 12px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
</style>
