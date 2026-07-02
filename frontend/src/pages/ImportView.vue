<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { UploadFilled } from '@element-plus/icons-vue'
import api from '../api'

// ─── Types ───────────────────────────────────────────────────────────────────

interface PreviewRow {
  row_index: number
  action: string       // create | deduplicated | filtered | refund_merged | unmatched_refund
  reason: string | null
  // 对既有数据的变更类型：enriched|tagged|refund|dedup_leg|dedup
  change_kind: string | null
  linked_transaction_id: number | null
  tx_type: string | null
  occurred_at: string
  amount: string
  counter_party: string | null
  product_desc: string | null
  account_id: number | null
  account_name: string | null
  from_account_id: number | null
  from_account_name: string | null
  to_account_id: number | null
  to_account_name: string | null
  category_id: number | null
  category_name: string | null
  note: string | null
  discounts: string | null
  // User edits (local only)
  _override_category_id?: number | null
  _override_account_id?: number | null
  _override_from_account_id?: number | null
  _override_to_account_id?: number | null
  _learn_key?: string | null   // 原始账户名，用于回写 match_keys
}

interface PreviewResult {
  session_id: string
  channel: string
  source_file_name: string
  period_start: string | null
  period_end: string | null
  raw_rows: number
  will_create: number
  will_deduplicate: number
  will_filter: number
  will_refund_merge: number
  will_unmatched_refund: number
  will_change: number
  new_accounts: string[]
  rows: PreviewRow[]
}

interface ImportResult {
  batch_id: number
  channel: string
  source_file_name: string
  period_start: string | null
  period_end: string | null
  raw_rows: number
  created: number
  deduplicated: number
  filtered: number
  refund_merged: number
  unmatched_refund: number
  created_accounts: string[]
}

interface Batch {
  id: number
  source_channel: string
  source_file_name: string
  period_start: string | null
  period_end: string | null
  imported_at: string
  raw_rows_count: number
  created_count: number
  deduplicated_count: number
  status: string
}

interface Account { id: number; name: string }
interface Category { id: number; name: string; parent_id: number | null; applies_to: string }

// ─── State ───────────────────────────────────────────────────────────────────

const uploading = ref(false)
const preview = ref<PreviewResult | null>(null)
const confirming = ref(false)
const lastResult = ref<ImportResult | null>(null)
const batches = ref<Batch[]>([])
const previewTab = ref('create')

// 截止日过滤：只导入该日期区间内的交易（按截止日分段导入策略）
const dateFrom = ref<string | null>(null)
const dateTo = ref<string | null>(null)
const uploadData = computed(() => {
  const d: Record<string, string> = {}
  if (dateFrom.value) d.date_from = dateFrom.value
  if (dateTo.value) d.date_to = dateTo.value
  return d
})

// 下拉数据（编辑类目/账户用）
const accounts = ref<Account[]>([])
const categories = ref<Category[]>([])

// 新增账户批量映射：{ 自动识别账户名 → 目标 account_id | null }
const newAccMap = ref<Record<string, number | null>>({})

// ─── Computed ────────────────────────────────────────────────────────────────

const createRows = computed(() =>
  (preview.value?.rows ?? []).filter(
    (r) => r.action === 'create' && r.tx_type !== 'transfer',
  ),
)
const transferRows = computed(() =>
  (preview.value?.rows ?? []).filter(
    (r) => r.action === 'create' && r.tx_type === 'transfer',
  ),
)
const refundRows = computed(() =>
  (preview.value?.rows ?? []).filter(
    (r) => r.action === 'refund_merged' || r.action === 'unmatched_refund',
  ),
)
// 变更/补充：二次上传时对既有数据做了补详情/标记代付/识别转出腿的行
const CHANGE_KINDS = ['enriched', 'tagged', 'dedup_leg']
const changeRows = computed(() =>
  (preview.value?.rows ?? []).filter(
    (r) => r.action === 'deduplicated' && CHANGE_KINDS.includes(r.change_kind ?? ''),
  ),
)
// 纯去重（无变更）+ 过滤
const skipRows = computed(() =>
  (preview.value?.rows ?? []).filter(
    (r) =>
      r.action === 'filtered' ||
      (r.action === 'deduplicated' && !CHANGE_KINDS.includes(r.change_kind ?? '')),
  ),
)

const CHANGE_META: Record<string, { label: string; tag: string; desc: string }> = {
  enriched: { label: '补充商户详情', tag: 'success', desc: '银行账单为已记的代付/渠道支出补上真实商户与摘要' },
  tagged: { label: '补打代付标记', tag: 'warning', desc: '给已存在的银行支出补打「亲友代付」标记（保留其原类目）' },
  dedup_leg: { label: '识别为转出腿', tag: 'info', desc: '这笔银行支出是某笔已记转账/还款的转出腿，去重避免双计' },
  refund: { label: '退款冲减', tag: 'success', desc: '冲减原支出的已退金额' },
}
function changeMeta(kind: string | null) {
  return CHANGE_META[kind ?? ''] ?? { label: '变更', tag: 'info', desc: '' }
}

const confirmLabel = computed(() => {
  const created = createRows.value.length + transferRows.value.length
  const parts: string[] = []
  if (created) parts.push(`${created} 笔新增`)
  if (changeRows.value.length) parts.push(`${changeRows.value.length} 项变更`)
  if (refundRows.value.length) parts.push(`${refundRows.value.length} 笔退款`)
  return parts.length ? `确认导入（${parts.join(' · ')}）` : '确认导入'
})
const uncatRows = computed(() =>
  createRows.value.filter(
    (r) =>
      (r._override_category_id === undefined
        ? r.category_id
        : r._override_category_id) === null ||
      (r._override_category_id === undefined
        ? r.category_name
        : null) === '未分类',
  ),
)

// 过滤可用类目：只返回与当前交易类型匹配的类目（expense/income/both）
// 子类目的 applies_to 与父类目一致，直接按字段过滤即可
function catsFor(txType: string | null) {
  if (!txType || (txType !== 'expense' && txType !== 'income')) return []
  return categories.value.filter(
    (c) => c.applies_to === txType || c.applies_to === 'both',
  )
}

// ─── Loaders ─────────────────────────────────────────────────────────────────

async function loadBatches() {
  batches.value = (await api.get('/api/imports')).data
}

async function loadDropdowns() {
  if (accounts.value.length > 0) return
  const [accRes, catRes] = await Promise.all([
    api.get('/api/accounts'),
    api.get('/api/categories'),
  ])
  accounts.value = accRes.data
  categories.value = catRes.data
}

onMounted(loadBatches)

// ─── Upload / Preview ─────────────────────────────────────────────────────────

function beforeUpload() {
  uploading.value = true
  return true
}

async function onUploadSuccess(resp: PreviewResult) {
  uploading.value = false
  preview.value = resp
  // 初始化新增账户映射表（全部置 null = 不映射，保留自动创建）
  const map: Record<string, number | null> = {}
  for (const name of resp.new_accounts) map[name] = null
  newAccMap.value = map
  previewTab.value =
    resp.new_accounts.length > 0 ? 'accounts' :
    resp.will_create > 0 ? 'create' :
    (resp.will_change ?? 0) > 0 ? 'change' :
    resp.will_refund_merge + resp.will_unmatched_refund > 0 ? 'refund' :
    'skip'
  await loadDropdowns()
}

function onUploadError(err: any) {
  uploading.value = false
  let msg = '上传失败'
  try { msg = JSON.parse(err.message).detail || msg } catch { /* ignore */ }
  ElMessage.error(msg)
}

// ─── Preview UI helpers ───────────────────────────────────────────────────────

function effectiveCategory(row: PreviewRow) {
  return row._override_category_id !== undefined
    ? row._override_category_id
    : row.category_id
}

function effectiveCategoryName(row: PreviewRow) {
  if (row._override_category_id !== undefined) {
    return categories.value.find((c) => c.id === row._override_category_id)?.name ?? '—'
  }
  return row.category_name || '未分类'
}

function effectiveAccount(row: PreviewRow) {
  return row._override_account_id !== undefined
    ? row._override_account_id
    : row.account_id
}

function effectiveAccountName(row: PreviewRow) {
  if (row._override_account_id !== undefined) {
    return accounts.value.find((a) => a.id === row._override_account_id)?.name ?? '—'
  }
  return row.account_name || '—'
}

function txTypeLabel(t: string | null) {
  return t === 'expense' ? '支出' : t === 'income' ? '收入' : t === 'transfer' ? '转账' : '—'
}

function txTypeTag(t: string | null) {
  return t === 'expense' ? 'danger' : t === 'income' ? 'success' : 'info'
}

function skipReason(row: PreviewRow) {
  const map: Record<string, string> = {
    duplicate: '已存在（同渠道）',
    cross_channel_duplicate: '随手记已记',
    transaction_closed: '交易关闭',
    neutral: '不计收支',
    repayment_no_target: '还款无目标',
    repayment_same_account: '还款账户相同',
    matched: '已匹配原交易',
    date_out_of_range: '超出日期范围',
  }
  return map[row.reason ?? ''] || row.reason || '—'
}

// ─── New-account bulk mapping ─────────────────────────────────────────────────

/**
 * 用户在「新增账户」tab 选择了映射账户。
 * 把所有 account_name === autoName 的行批量覆盖 _override_account_id。
 */
function onNewAccMap(autoName: string, targetId: number | null) {
  newAccMap.value[autoName] = targetId
  if (!preview.value) return
  for (const row of preview.value.rows) {
    if (row.account_name === autoName) {
      if (targetId !== null) {
        row._learn_key = autoName          // 记录原始名用于 match_keys 学习
        row._override_account_id = targetId
      } else {
        // 用户撤销映射：还原
        delete row._override_account_id
        delete row._learn_key
      }
    }
  }
}

// ─── Confirm ─────────────────────────────────────────────────────────────────

async function cancelPreview() {
  preview.value = null
}

async function confirmImport() {
  if (!preview.value) return
  const overrides = (preview.value.rows ?? [])
    .filter(
      (r) =>
        r._override_category_id !== undefined ||
        r._override_account_id !== undefined ||
        r._override_from_account_id !== undefined ||
        r._override_to_account_id !== undefined,
    )
    .map((r) => {
      const o: Record<string, number | null | string> = { row_index: r.row_index }
      if (r._override_category_id !== undefined) o.category_id = r._override_category_id
      if (r._override_account_id !== undefined) o.account_id = r._override_account_id
      if (r._override_from_account_id !== undefined) o.from_account_id = r._override_from_account_id
      if (r._override_to_account_id !== undefined) o.to_account_id = r._override_to_account_id
      if (r._override_account_id !== undefined && r._learn_key) {
        o.learn_key = r._learn_key
      }
      return o
    })

  confirming.value = true
  try {
    const { data } = await api.post('/api/imports/confirm', {
      session_id: preview.value.session_id,
      overrides,
    })
    lastResult.value = data
    preview.value = null
    ElMessage.success(`导入完成：新增 ${data.created} 笔`)
    loadBatches()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '导入失败')
  } finally {
    confirming.value = false
  }
}

// ─── Revert ──────────────────────────────────────────────────────────────────

async function revert(batch: Batch) {
  await ElMessageBox.confirm(
    `确定回滚批次 #${batch.id}（${batch.source_file_name}）？该批新增的交易会被删除。`,
    '确认回滚',
    { type: 'warning' },
  )
  try {
    const { data } = await api.post(`/api/imports/${batch.id}/revert`)
    ElMessage.success(`已回滚，删除 ${data.deleted_transactions} 笔交易`)
    loadBatches()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '回滚失败')
  }
}
</script>

<template>
  <div class="page">
    <h2>导入账单</h2>

    <!-- ── 上传区（仅在没有预览时显示） ── -->
    <template v-if="!preview">
      <el-card shadow="never">
        <div class="date-filter">
          <span class="date-filter-label">仅导入日期区间（可选）</span>
          <el-date-picker
            v-model="dateFrom"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="起（含）"
            size="small"
            style="width: 150px"
          />
          <span class="date-sep">~</span>
          <el-date-picker
            v-model="dateTo"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="止（含）"
            size="small"
            style="width: 150px"
          />
          <span class="date-hint">区间外的行会标记为「超出日期范围」跳过</span>
        </div>
        <el-upload
          drag
          action="/api/imports/preview"
          name="file"
          :data="uploadData"
          :show-file-list="false"
          :before-upload="beforeUpload"
          :on-success="onUploadSuccess"
          :on-error="onUploadError"
        >
          <el-icon class="upload-icon"><UploadFilled /></el-icon>
          <div class="upload-text">
            <span v-if="uploading">解析中…</span>
            <span v-else>把账单文件拖到这里，或<em>点击选择</em></span>
          </div>
          <template #tip>
            <div class="upload-tip">
              支持：支付宝（csv）· 微信支付（xlsx）· 京东（csv）· 淘宝（xlsx）·
              农行信用卡（pdf）· 招行信用卡（pdf）· 招行储蓄卡（pdf）
            </div>
          </template>
        </el-upload>
      </el-card>

      <!-- 上次导入结果 -->
      <el-card v-if="lastResult" shadow="never" class="result-card">
        <template #header>上次导入结果</template>
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="文件">{{ lastResult.source_file_name }}</el-descriptions-item>
          <el-descriptions-item label="渠道">{{ lastResult.channel }}</el-descriptions-item>
          <el-descriptions-item label="账期">
            {{ lastResult.period_start }} ~ {{ lastResult.period_end }}
          </el-descriptions-item>
          <el-descriptions-item label="原始行数">{{ lastResult.raw_rows }}</el-descriptions-item>
          <el-descriptions-item label="新增入库">{{ lastResult.created }}</el-descriptions-item>
          <el-descriptions-item label="重复跳过">{{ lastResult.deduplicated }}</el-descriptions-item>
          <el-descriptions-item label="已过滤">{{ lastResult.filtered }}</el-descriptions-item>
          <el-descriptions-item label="退款合并">{{ lastResult.refund_merged }}</el-descriptions-item>
          <el-descriptions-item label="未匹配退款">{{ lastResult.unmatched_refund }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="lastResult.created_accounts.length" class="auto-accounts">
          自动创建账户：
          <el-tag v-for="a in lastResult.created_accounts" :key="a" size="small" class="acc-tag">{{ a }}</el-tag>
          <div class="hint">请到「配置」页核对类型与期初余额。</div>
        </div>
      </el-card>

      <!-- 导入历史 -->
      <el-card shadow="never" class="result-card">
        <template #header>导入历史</template>
        <el-table :data="batches" stripe size="small">
          <el-table-column prop="id" label="批次" width="70" />
          <el-table-column prop="source_file_name" label="文件" min-width="220" />
          <el-table-column label="账期" width="190">
            <template #default="{ row }">{{ row.period_start }} ~ {{ row.period_end }}</template>
          </el-table-column>
          <el-table-column label="导入时间" width="165">
            <template #default="{ row }">{{ row.imported_at.replace('T', ' ').slice(0, 19) }}</template>
          </el-table-column>
          <el-table-column prop="created_count" label="新增" width="70" />
          <el-table-column prop="deduplicated_count" label="去重" width="70" />
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag :type="row.status === 'reverted' ? 'info' : 'success'" size="small">
                {{ row.status === 'reverted' ? '已回滚' : '已提交' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="80">
            <template #default="{ row }">
              <el-button
                v-if="row.status !== 'reverted'"
                type="danger"
                link
                size="small"
                @click="revert(row)"
              >
                回滚
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>

    <!-- ── 预览区 ── -->
    <template v-else>
      <!-- 摘要条 -->
      <el-card shadow="never" class="preview-summary">
        <div class="summary-row">
          <div class="summary-meta">
            <span class="file-name">{{ preview.source_file_name }}</span>
            <el-tag size="small">{{ preview.channel }}</el-tag>
            <span class="period">{{ preview.period_start }} ~ {{ preview.period_end }}</span>
          </div>
          <div class="summary-stats">
            <span class="stat-chip create">新增 {{ createRows.length + transferRows.length }}</span>
            <span v-if="changeRows.length" class="stat-chip change">变更 {{ changeRows.length }}</span>
            <span v-if="refundRows.length" class="stat-chip refund">退款 {{ refundRows.length }}</span>
            <span class="stat-chip skip">跳过 {{ skipRows.length }}</span>
          </div>
          <div class="summary-actions">
            <el-button size="small" @click="cancelPreview">取消</el-button>
            <el-button
              type="primary"
              size="small"
              :loading="confirming"
              @click="confirmImport"
            >
              确认导入
            </el-button>
          </div>
        </div>
      </el-card>

      <!-- 五个 Tab -->
      <el-tabs v-model="previewTab">

        <!-- Tab 1：新增（收支） -->
        <el-tab-pane :label="`新增收支 (${createRows.length})`" name="create">
          <el-table :data="createRows" size="small" stripe max-height="540">
            <el-table-column prop="occurred_at" label="日期" width="100" />
            <el-table-column label="类型" width="70">
              <template #default="{ row }">
                <el-tag :type="txTypeTag(row.tx_type)" size="small">{{ txTypeLabel(row.tx_type) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="交易方" min-width="160">
              <template #default="{ row }">{{ row.counter_party || row.product_desc || '—' }}</template>
            </el-table-column>
            <el-table-column label="金额" width="110" align="right">
              <template #default="{ row }">
                <span :class="row.tx_type === 'income' ? 'pos' : 'neg'">
                  {{ row.tx_type === 'income' ? '+' : '-' }}¥{{ row.amount }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="账户" width="160">
              <template #default="{ row }">
                <el-select
                  :model-value="effectiveAccount(row)"
                  size="small"
                  style="width: 150px"
                  @change="(v: number) => { row._learn_key = row.account_name; row._override_account_id = v }"
                >
                  <el-option
                    v-for="acc in accounts"
                    :key="acc.id"
                    :label="acc.name"
                    :value="acc.id"
                  />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="类目" width="170">
              <template #default="{ row }">
                <el-select
                  :model-value="effectiveCategory(row)"
                  size="small"
                  clearable
                  placeholder="未分类"
                  style="width: 158px"
                  @change="(v: number | null) => (row._override_category_id = v)"
                >
                  <el-option
                    v-for="c in catsFor(row.tx_type)"
                    :key="c.id"
                    :label="c.name"
                    :value="c.id"
                  />
                </el-select>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- Tab 2：还款/转账 -->
        <el-tab-pane :label="`转账/还款 (${transferRows.length})`" name="transfer">
          <el-table :data="transferRows" size="small" stripe max-height="540">
            <el-table-column prop="occurred_at" label="日期" width="100" />
            <el-table-column label="交易方" min-width="140">
              <template #default="{ row }">{{ row.counter_party || row.product_desc || '—' }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">¥{{ row.amount }}</template>
            </el-table-column>
            <el-table-column label="从账户" width="160">
              <template #default="{ row }">
                <el-select
                  :model-value="row._override_from_account_id ?? row.from_account_id"
                  size="small"
                  style="width:150px"
                  @change="(v: number) => (row._override_from_account_id = v)"
                >
                  <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="到账户" width="160">
              <template #default="{ row }">
                <el-select
                  :model-value="row._override_to_account_id ?? row.to_account_id"
                  size="small"
                  style="width:150px"
                  @change="(v: number) => (row._override_to_account_id = v)"
                >
                  <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
                </el-select>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- Tab：变更/补充（对既有数据的修改） -->
        <el-tab-pane :label="`变更/补充 (${changeRows.length})`" name="change">
          <el-alert
            type="info"
            :closable="false"
            class="new-acc-tip"
            style="margin-bottom: 12px"
          >
            <template #default>
              这些行<strong>未新增交易</strong>，而是对已存在的交易做了修改——常见于同一笔消费
              先后从「支付宝 / 微信」和「银行账单」各上传一次。第二次上传在这里体现为对第一次
              数据的<strong>变更点</strong>（补详情 / 标记代付 / 识别转出腿）。
            </template>
          </el-alert>
          <div v-if="changeRows.length === 0" class="new-acc-empty">
            本次上传未对既有数据产生变更（说明此前的渠道/银行数据已完整）。
          </div>
          <el-table v-else :data="changeRows" size="small" stripe max-height="540">
            <el-table-column prop="occurred_at" label="日期" width="100" />
            <el-table-column label="变更类型" width="130">
              <template #default="{ row }">
                <el-tooltip :content="changeMeta(row.change_kind).desc" placement="top">
                  <el-tag :type="changeMeta(row.change_kind).tag" size="small" effect="light">
                    {{ changeMeta(row.change_kind).label }}
                  </el-tag>
                </el-tooltip>
              </template>
            </el-table-column>
            <el-table-column label="交易方 / 商品" min-width="180">
              <template #default="{ row }">{{ row.counter_party || row.product_desc || '—' }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">¥{{ row.amount }}</template>
            </el-table-column>
            <el-table-column label="影响账户" width="140">
              <template #default="{ row }">{{ row.account_name || '—' }}</template>
            </el-table-column>
            <el-table-column label="关联交易" width="90" align="center">
              <template #default="{ row }">
                <span v-if="row.linked_transaction_id" class="linked-id">#{{ row.linked_transaction_id }}</span>
                <span v-else class="hint-inline">—</span>
              </template>
            </el-table-column>
            <el-table-column label="变更说明" min-width="200">
              <template #default="{ row }">
                <span class="change-reason">{{ row.reason || '—' }}</span>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- Tab 3：退款 -->
        <el-tab-pane
          :label="`退款 (${refundRows.length})`"
          name="refund"
        >
          <el-table :data="refundRows" size="small" stripe max-height="540">
            <el-table-column prop="occurred_at" label="日期" width="100" />
            <el-table-column label="类型" width="110">
              <template #default="{ row }">
                <el-tag
                  :type="row.action === 'refund_merged' ? 'success' : 'warning'"
                  size="small"
                >
                  {{ row.action === 'refund_merged' ? '已匹配合并' : '未匹配退款' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="交易方" min-width="140">
              <template #default="{ row }">{{ row.counter_party || row.product_desc || '—' }}</template>
            </el-table-column>
            <el-table-column label="金额" width="100" align="right">
              <template #default="{ row }">+¥{{ row.amount }}</template>
            </el-table-column>
            <el-table-column label="账户" width="160">
              <template #default="{ row }">
                <el-select
                  :model-value="effectiveAccount(row)"
                  size="small"
                  style="width:150px"
                  @change="(v: number) => { row._learn_key = row.account_name; row._override_account_id = v }"
                >
                  <el-option v-for="a in accounts" :key="a.id" :label="a.name" :value="a.id" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="类目" width="160">
              <template #default="{ row }">
                <el-select
                  :model-value="effectiveCategory(row)"
                  size="small"
                  clearable
                  placeholder="未分类"
                  style="width:150px"
                  @change="(v: number | null) => (row._override_category_id = v)"
                >
                  <el-option
                    v-for="c in catsFor('income')"
                    :key="c.id"
                    :label="c.name"
                    :value="c.id"
                  />
                </el-select>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- Tab 4：跳过 -->
        <el-tab-pane
          :label="`跳过 (${skipRows.length})`"
          name="skip"
        >
          <el-table :data="skipRows" size="small" stripe max-height="540">
            <el-table-column prop="occurred_at" label="日期" width="100" />
            <el-table-column label="原因" width="120">
              <template #default="{ row }">
                <el-tag type="info" size="small">{{ skipReason(row) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="交易方" min-width="160">
              <template #default="{ row }">{{ row.counter_party || row.product_desc || '—' }}</template>
            </el-table-column>
            <el-table-column label="金额" width="110" align="right">
              <template #default="{ row }">¥{{ row.amount }}</template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <!-- Tab 5：新增账户 -->
        <el-tab-pane
          :label="`新增账户 (${preview.new_accounts.length})`"
          name="accounts"
        >
          <div v-if="preview.new_accounts.length === 0" class="new-acc-empty">
            本次未自动创建新账户。
          </div>
          <template v-else>
            <el-alert type="info" :closable="false" class="new-acc-tip" style="margin-bottom:12px">
              <template #default>
                系统根据账单里的支付方式自动识别出以下账户名称。
                若识别有误（如「广发电话跨行还款」其实是「广发信用卡」），可在右侧选择已有账户进行映射；
                映射后该账户名下的所有交易都会归到目标账户，<strong>并把识别名写入匹配字符串</strong>，下次自动识别。<br/>
                不映射则保留自动新建，导入后可到<router-link to="/config">配置 → 账户</router-link>核对。
              </template>
            </el-alert>
            <el-table :data="preview.new_accounts" size="small" stripe>
              <el-table-column label="自动识别账户名" min-width="220">
                <template #default="{ row }">
                  <el-tag type="warning" size="small">{{ row }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="涉及交易数" width="100" align="center">
                <template #default="{ row }">
                  {{ preview!.rows.filter(r => r.account_name === row || r.from_account_name === row || r.to_account_name === row).length }}
                </template>
              </el-table-column>
              <el-table-column label="映射到已有账户" min-width="200">
                <template #default="{ row }">
                  <el-select
                    :model-value="newAccMap[row] ?? null"
                    clearable
                    placeholder="保留新建"
                    size="small"
                    style="width: 190px"
                    @change="(v: number | null) => onNewAccMap(row, v)"
                  >
                    <el-option
                      v-for="acc in accounts"
                      :key="acc.id"
                      :label="acc.name"
                      :value="acc.id"
                    />
                  </el-select>
                </template>
              </el-table-column>
              <el-table-column label="状态" width="110" align="center">
                <template #default="{ row }">
                  <el-tag
                    v-if="newAccMap[row] != null"
                    type="success"
                    size="small"
                  >
                    已映射
                  </el-tag>
                  <el-tag v-else type="warning" size="small">自动新建</el-tag>
                </template>
              </el-table-column>
            </el-table>
          </template>
        </el-tab-pane>

      </el-tabs>

      <!-- 底部确认栏 -->
      <div class="preview-footer">
        <el-button @click="cancelPreview">取消，重新上传</el-button>
        <el-button type="primary" :loading="confirming" @click="confirmImport">
          {{ confirmLabel }}
        </el-button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.page {
  max-width: 1100px;
  margin: 0 auto;
}
.date-filter {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}
.date-filter-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--fg-secondary);
}
.date-sep { color: var(--fg-muted); }
.date-hint {
  font-size: 12px;
  color: var(--fg-muted);
}
.upload-icon {
  font-size: 48px;
  color: var(--el-color-primary);
}
.upload-text {
  margin-top: 8px;
  color: var(--el-text-color-regular);
}
.upload-tip {
  margin-top: 8px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.result-card {
  margin-top: 16px;
}
.auto-accounts {
  margin-top: 12px;
}
.acc-tag {
  margin: 0 4px;
}
.hint {
  margin-top: 6px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

/* 预览区 */
.preview-summary {
  margin-bottom: 12px;
}
.summary-row {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.summary-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
}
.file-name {
  font-weight: 600;
  font-size: 14px;
}
.period {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.summary-stats {
  display: flex;
  gap: 8px;
}
.stat-chip {
  padding: 2px 10px;
  border-radius: 12px;
  font-size: 13px;
  font-weight: 500;
}
.stat-chip.create { background: #ecf5ff; color: #409eff; }
.stat-chip.change { background: #f0f5ff; color: #7c3aed; }
.stat-chip.refund { background: #fdf6ec; color: #e6a23c; }
.stat-chip.skip   { background: #f4f4f5; color: #909399; }
.linked-id {
  font-family: var(--font-mono, monospace);
  font-size: 12px;
  color: var(--fg-secondary);
}
.change-reason {
  font-size: 12px;
  color: var(--fg-secondary);
}
.summary-actions {
  display: flex;
  gap: 8px;
}
.new-accs {
  margin-top: 10px;
  font-size: 13px;
}
.hint-inline {
  color: var(--el-text-color-secondary);
  font-size: 12px;
  margin-left: 4px;
}
.pos { color: #18a058; }
.neg { color: #d03050; }
.preview-footer {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  padding: 12px 0;
  border-top: 1px solid var(--el-border-color);
}
/* 新增账户 tab */
.new-acc-empty {
  padding: 24px 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.new-acc-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 16px;
  padding: 12px 0 4px;
}
.new-acc-tag {
  font-size: 13px;
}
.new-acc-tip {
  margin-top: 4px;
  line-height: 1.7;
}
</style>
