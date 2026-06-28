<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { ElMessage } from 'element-plus'
import api from '../api'

// ─── Types ────────────────────────────────────────────────────────────────────

interface Account {
  id: number
  name: string
  account_type: string
  sub_type: string
  opening_balance: number
  opening_date: string | null
  status: string
  statement_day: number | null
  due_day: number | null
  credit_limit: number | null
  match_keys: string[]
  note: string | null
  sort_order: number
  balance: number
}

interface Category {
  id: number
  name: string
  parent_id: number | null
  applies_to: string
  is_system: boolean
  sort_order: number
}

interface Project {
  id: number
  name: string
  start_date: string | null
  end_date: string | null
  status: string
  note: string | null
}

interface RuleGroupItem {
  id?: number
  keyword: string
  match_field: string
  priority: number
  note: string | null
}

interface RuleGroup {
  target_category_id: number
  target_category_name: string | null
  keywords: RuleGroupItem[]
}

// ─── State ────────────────────────────────────────────────────────────────────

const activeTab = ref('accounts')

// Accounts
const accounts = ref<Account[]>([])
const editingAccount = ref<Account | null>(null)
const accountDialogVisible = ref(false)
const accountForm = ref({
  name: '',
  account_type: 'asset',
  sub_type: 'saving_card',
  opening_balance: 0,
  opening_date: null as string | null,
  statement_day: null as number | null,
  due_day: null as number | null,
  credit_limit: null as number | null,
  match_keys: [] as string[],
  note: null as string | null,
})
const mkInput = ref('')

// Categories
const categories = ref<Category[]>([])
const catDialogVisible = ref(false)
const editingCat = ref<Category | null>(null)
const catForm = ref({
  name: '',
  parent_id: null as number | null,
  applies_to: 'expense',
})

// Projects
const projects = ref<Project[]>([])
const projDialogVisible = ref(false)
const editingProj = ref<Project | null>(null)
const projForm = ref({
  name: '',
  start_date: null as string | null,
  end_date: null as string | null,
  status: 'active',
  note: null as string | null,
})

// Category rules（按类目分组的关键词规则）
const ruleGroups = ref<RuleGroup[]>([])
const groupDialogVisible = ref(false)
const editingGroupId = ref<number | null>(null)   // null = 新建；否则编辑现有
const groupForm = ref({
  target_category_id: null as number | null,
  keywords_text: '',          // 文本框输入，每行 / 逗号 / 中文逗号 / 空格 都算分隔
  match_field: 'any',
  priority: 50,
})
const reapplyRunning = ref(false)

// ─── Computed ────────────────────────────────────────────────────────────────

const catTree = computed(() => {
  const roots = categories.value.filter((c) => !c.parent_id)
  return roots.map((r) => ({
    ...r,
    children: categories.value.filter((c) => c.parent_id === r.id),
  }))
})

const rootCategories = computed(() => categories.value.filter((c) => !c.parent_id))

const categoryOptions = computed(() => {
  const byId = new Map(categories.value.map((c) => [c.id, c]))
  return categories.value.map((c) => {
    const parent = c.parent_id ? byId.get(c.parent_id) : null
    return { id: c.id, label: parent ? `${parent.name} / ${c.name}` : c.name }
  })
})

// ─── Loaders ─────────────────────────────────────────────────────────────────

async function loadAccounts() {
  const { data } = await api.get('/api/accounts')
  accounts.value = data.map((a: any) => ({
    ...a,
    match_keys: Array.isArray(a.match_keys) ? a.match_keys : [],
  }))
}

async function loadCategories() {
  const { data } = await api.get('/api/categories')
  categories.value = data
}

async function loadProjects() {
  const { data } = await api.get('/api/projects')
  projects.value = data
}

async function loadRuleGroups() {
  const { data } = await api.get('/api/category-rules/grouped')
  ruleGroups.value = data
}

// ─── Account CRUD ─────────────────────────────────────────────────────────────

function openEditAccount(acc: Account) {
  editingAccount.value = acc
  accountForm.value = {
    name: acc.name,
    account_type: acc.account_type,
    sub_type: acc.sub_type,
    opening_balance: acc.opening_balance,
    opening_date: acc.opening_date,
    statement_day: acc.statement_day,
    due_day: acc.due_day,
    credit_limit: acc.credit_limit,
    match_keys: [...acc.match_keys],
    note: acc.note,
  }
  mkInput.value = ''
  accountDialogVisible.value = true
}

function openNewAccount() {
  editingAccount.value = null
  accountForm.value = {
    name: '',
    account_type: 'asset',
    sub_type: 'saving_card',
    opening_balance: 0,
    opening_date: null,
    statement_day: null,
    due_day: null,
    credit_limit: null,
    match_keys: [],
    note: null,
  }
  mkInput.value = ''
  accountDialogVisible.value = true
}

function addMatchKey() {
  const k = mkInput.value.trim()
  if (!k) return
  if (!accountForm.value.match_keys.includes(k)) {
    accountForm.value.match_keys.push(k)
  }
  mkInput.value = ''
}

function removeMatchKey(k: string) {
  accountForm.value.match_keys = accountForm.value.match_keys.filter((x) => x !== k)
}

async function saveAccount() {
  try {
    const payload: any = { ...accountForm.value }
    if (payload.account_type !== 'liability') {
      payload.statement_day = null
      payload.due_day = null
      payload.credit_limit = null
    }
    if (editingAccount.value) {
      await api.put(`/api/accounts/${editingAccount.value.id}`, payload)
      ElMessage.success('账户已更新')
    } else {
      await api.post('/api/accounts', payload)
      ElMessage.success('账户已创建')
    }
    accountDialogVisible.value = false
    loadAccounts()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

// ─── Labels ──────────────────────────────────────────────────────────────────

const subTypeLabel: Record<string, string> = {
  saving_card: '储蓄卡',
  alipay_balance: '支付宝余额',
  wechat_change: '微信零钱',
  credit_card: '信用卡',
  huabei: '花呗/白条',
  jd_baitiao: '京东白条',
  proxy_payment: '代付账户',
  other: '其他',
}

const accountTypeLabel: Record<string, string> = {
  asset: '资产',
  liability: '负债',
}

const appliesToLabel: Record<string, string> = {
  expense: '支出',
  income: '收入',
  both: '通用',
  transfer: '转账',
}

const projStatusLabel: Record<string, string> = {
  active: '进行中',
  finished: '已完成',
  archived: '已归档',
}

// ─── Category CRUD ────────────────────────────────────────────────────────────

function openNewCat(parentId: number | null = null) {
  editingCat.value = null
  catForm.value = { name: '', parent_id: parentId, applies_to: 'expense' }
  catDialogVisible.value = true
}

function openEditCat(cat: Category) {
  editingCat.value = cat
  catForm.value = { name: cat.name, parent_id: cat.parent_id, applies_to: cat.applies_to }
  catDialogVisible.value = true
}

async function saveCat() {
  try {
    if (editingCat.value) {
      await api.put(`/api/categories/${editingCat.value.id}`, {
        name: catForm.value.name,
        applies_to: catForm.value.applies_to,
      })
      ElMessage.success('类目已更新')
    } else {
      await api.post('/api/categories', catForm.value)
      ElMessage.success('类目已创建')
    }
    catDialogVisible.value = false
    await loadCategories()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

async function deleteCat(cat: Category) {
  try {
    await api.delete(`/api/categories/${cat.id}`)
    ElMessage.success('已删除')
    await loadCategories()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '删除失败')
  }
}

// ─── Project CRUD ─────────────────────────────────────────────────────────────

function openNewProj() {
  editingProj.value = null
  projForm.value = { name: '', start_date: null, end_date: null, status: 'active', note: null }
  projDialogVisible.value = true
}

function openEditProj(proj: Project) {
  editingProj.value = proj
  projForm.value = {
    name: proj.name,
    start_date: proj.start_date,
    end_date: proj.end_date,
    status: proj.status,
    note: proj.note,
  }
  projDialogVisible.value = true
}

async function saveProj() {
  try {
    if (editingProj.value) {
      await api.put(`/api/projects/${editingProj.value.id}`, projForm.value)
      ElMessage.success('项目已更新')
    } else {
      await api.post('/api/projects', projForm.value)
      ElMessage.success('项目已创建')
    }
    projDialogVisible.value = false
    await loadProjects()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

async function deleteProj(proj: Project) {
  try {
    await api.delete(`/api/projects/${proj.id}`)
    ElMessage.success('已删除')
    await loadProjects()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '删除失败')
  }
}

// ─── Rule group CRUD（按类目分组） ───────────────────────────────────────────

function parseKeywords(text: string): string[] {
  // 按换行 / 逗号 / 中文逗号 / 顿号 / 分号 / 空格分隔，去重去空
  const parts = text.split(/[\n,，、;；\s]+/).map((s) => s.trim()).filter(Boolean)
  return Array.from(new Set(parts))
}

function openNewGroup() {
  editingGroupId.value = null
  groupForm.value = {
    target_category_id: null,
    keywords_text: '',
    match_field: 'any',
    priority: 50,
  }
  groupDialogVisible.value = true
}

function openEditGroup(g: RuleGroup) {
  editingGroupId.value = g.target_category_id
  // 推断默认 match_field/priority：取出现次数最多的；混合时取第一条
  const first = g.keywords[0]
  groupForm.value = {
    target_category_id: g.target_category_id,
    keywords_text: g.keywords.map((k) => k.keyword).join('\n'),
    match_field: first?.match_field || 'any',
    priority: first?.priority ?? 50,
  }
  groupDialogVisible.value = true
}

async function saveGroup() {
  const catId = groupForm.value.target_category_id
  if (!catId) {
    ElMessage.warning('请选择目标类目')
    return
  }
  const keywords = parseKeywords(groupForm.value.keywords_text)
  if (!keywords.length) {
    ElMessage.warning('请至少填写 1 个关键词')
    return
  }
  const payload = {
    keywords: keywords.map((kw) => ({
      keyword: kw,
      match_field: groupForm.value.match_field,
      priority: groupForm.value.priority,
    })),
  }
  try {
    await api.put(`/api/category-rules/by-category/${catId}`, payload)
    ElMessage.success(`已保存 ${keywords.length} 个关键词`)
    groupDialogVisible.value = false
    await loadRuleGroups()
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '保存失败')
  }
}

async function deleteGroup(g: RuleGroup) {
  try {
    await api.delete(`/api/category-rules/by-category/${g.target_category_id}`)
    ElMessage.success(`已删除「${g.target_category_name}」下的 ${g.keywords.length} 条规则`)
    await loadRuleGroups()
  } catch {
    ElMessage.error('删除失败')
  }
}

async function reapplyRules() {
  reapplyRunning.value = true
  try {
    const { data } = await api.post('/api/category-rules/reapply-unclassified')
    ElMessage.success(`已扫描 ${data.scanned} 笔未分类，更新 ${data.updated} 笔`)
  } catch {
    ElMessage.error('重新归类失败')
  } finally {
    reapplyRunning.value = false
  }
}

const matchFieldLabel: Record<string, string> = {
  counter_party: '商户',
  product_desc: '商品说明',
  any: '商户或说明',
}

function onTabChange(tab: string) {
  if (tab === 'rules') loadRuleGroups()
  if (tab === 'projects') loadProjects()
}

onMounted(() => {
  loadAccounts()
  loadCategories()
})
</script>

<template>
  <div class="page">
    <h2>配置</h2>

    <el-tabs v-model="activeTab" @tab-change="onTabChange">
      <!-- 账户配置 -->
      <el-tab-pane label="账户" name="accounts">
        <div class="tab-actions">
          <el-button type="primary" size="small" @click="openNewAccount">+ 新建账户</el-button>
        </div>
        <el-table :data="accounts" stripe size="small">
          <el-table-column prop="name" label="名称" min-width="150" />
          <el-table-column label="类型" width="70">
            <template #default="{ row }">{{ accountTypeLabel[row.account_type] || row.account_type }}</template>
          </el-table-column>
          <el-table-column label="子类型" width="110">
            <template #default="{ row }">{{ subTypeLabel[row.sub_type] || row.sub_type }}</template>
          </el-table-column>
          <el-table-column label="匹配规则" min-width="200">
            <template #default="{ row }">
              <span v-if="!row.match_keys.length" class="muted">—</span>
              <span v-else>
                <el-tag v-for="k in row.match_keys.slice(0, 3)" :key="k" size="small" type="info" class="mk-tag">{{ k }}</el-tag>
                <span v-if="row.match_keys.length > 3" class="muted">+{{ row.match_keys.length - 3 }}</span>
              </span>
            </template>
          </el-table-column>
          <el-table-column prop="opening_balance" label="期初余额" width="110" align="right">
            <template #default="{ row }">¥{{ row.opening_balance }}</template>
          </el-table-column>
          <el-table-column label="状态" width="75">
            <template #default="{ row }">
              <el-tag :type="row.status === 'active' ? 'success' : 'info'" size="small">
                {{ row.status === 'active' ? '启用' : '停用' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="70">
            <template #default="{ row }">
              <el-button type="primary" link size="small" @click="openEditAccount(row)">编辑</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 类目管理 -->
      <el-tab-pane label="类目" name="categories">
        <div class="tab-actions">
          <el-button type="primary" size="small" @click="openNewCat(null)">+ 新建一级类目</el-button>
        </div>
        <el-table :data="catTree" row-key="id" size="small" stripe default-expand-all>
          <el-table-column prop="name" label="类目" min-width="200" />
          <el-table-column label="适用" width="90">
            <template #default="{ row }">{{ appliesToLabel[row.applies_to] || row.applies_to }}</template>
          </el-table-column>
          <el-table-column label="系统" width="70">
            <template #default="{ row }">
              <el-tag v-if="row.is_system" size="small" type="info">系统</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="160">
            <template #default="{ row }">
              <el-button v-if="!row.parent_id" type="primary" link size="small" @click="openNewCat(row.id)">+ 子类目</el-button>
              <el-button type="primary" link size="small" @click="openEditCat(row)">编辑</el-button>
              <el-popconfirm v-if="!row.is_system" title="确定删除？删除一级类目会同时删除其子类目。" @confirm="deleteCat(row)">
                <template #reference>
                  <el-button type="danger" link size="small">删除</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 项目管理 -->
      <el-tab-pane label="项目" name="projects">
        <div class="tab-actions">
          <el-button type="primary" size="small" @click="openNewProj">+ 新建项目</el-button>
        </div>
        <el-table :data="projects" stripe size="small">
          <el-table-column prop="name" label="名称" min-width="160" />
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag
                :type="row.status === 'active' ? 'success' : row.status === 'finished' ? 'info' : 'warning'"
                size="small"
              >{{ projStatusLabel[row.status] || row.status }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="开始" width="110">
            <template #default="{ row }">{{ row.start_date || '—' }}</template>
          </el-table-column>
          <el-table-column label="结束" width="110">
            <template #default="{ row }">{{ row.end_date || '—' }}</template>
          </el-table-column>
          <el-table-column prop="note" label="备注" min-width="200">
            <template #default="{ row }"><span class="muted">{{ row.note || '' }}</span></template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <el-button type="primary" link size="small" @click="openEditProj(row)">编辑</el-button>
              <el-popconfirm title="确定删除此项目？" @confirm="deleteProj(row)">
                <template #reference>
                  <el-button type="danger" link size="small">删除</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <!-- 归类规则 -->
      <el-tab-pane label="归类规则" name="rules">
        <!-- 关键词规则（按类目分组） -->
        <div class="section-head">
          <div>
            <h4 class="section-title">关键词规则</h4>
            <p class="section-hint">
              每个类目可配置多个关键词，子串匹配「商户名」或「商品说明」自动归类。
              规则改动后，点「重新归类未分类」让已有流水生效。
            </p>
          </div>
          <div class="section-actions">
            <el-button size="small" @click="reapplyRules" :loading="reapplyRunning">
              重新归类未分类
            </el-button>
            <el-button type="primary" size="small" @click="openNewGroup">+ 新建</el-button>
          </div>
        </div>
        <el-table :data="ruleGroups" stripe size="small" style="margin-bottom: 24px">
          <el-table-column label="归类到" width="180">
            <template #default="{ row }">
              <strong>{{ row.target_category_name || `#${row.target_category_id}` }}</strong>
            </template>
          </el-table-column>
          <el-table-column label="关键词" min-width="320">
            <template #default="{ row }">
              <el-tag
                v-for="k in row.keywords"
                :key="k.id"
                size="small"
                class="kw-tag"
                :type="k.match_field === 'product_desc' ? 'warning' : k.match_field === 'counter_party' ? 'success' : 'info'"
              >
                {{ k.keyword }}
                <span v-if="k.match_field !== 'any'" class="kw-field">
                  ·{{ matchFieldLabel[k.match_field]?.replace('仅', '') }}
                </span>
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="数量" width="60" align="right">
            <template #default="{ row }">{{ row.keywords.length }}</template>
          </el-table-column>
          <el-table-column label="优先级" width="80" align="right">
            <template #default="{ row }">{{ row.keywords[0]?.priority ?? 0 }}</template>
          </el-table-column>
          <el-table-column label="操作" width="140">
            <template #default="{ row }">
              <el-button type="primary" link size="small" @click="openEditGroup(row)">编辑</el-button>
              <el-popconfirm
                :title="`确定删除「${row.target_category_name}」下的 ${row.keywords.length} 条规则？`"
                @confirm="deleteGroup(row)"
              >
                <template #reference>
                  <el-button type="danger" link size="small">删除整组</el-button>
                </template>
              </el-popconfirm>
            </template>
          </el-table-column>
        </el-table>

      </el-tab-pane>
    </el-tabs>

    <!-- 类目对话框 -->
    <el-dialog v-model="catDialogVisible" :title="editingCat ? '编辑类目' : (catForm.parent_id ? '新建子类目' : '新建一级类目')" width="400px">
      <el-form :model="catForm" label-width="80px" size="small">
        <el-form-item label="名称" required>
          <el-input v-model="catForm.name" />
        </el-form-item>
        <el-form-item v-if="!editingCat && catForm.parent_id" label="父类目">
          <span>{{ rootCategories.find(c => c.id === catForm.parent_id)?.name || '-' }}</span>
        </el-form-item>
        <el-form-item v-if="!catForm.parent_id || (editingCat && !editingCat.parent_id)" label="适用">
          <el-select v-model="catForm.applies_to">
            <el-option label="支出" value="expense" />
            <el-option label="收入" value="income" />
            <el-option label="通用" value="both" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="catDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveCat">保存</el-button>
      </template>
    </el-dialog>

    <!-- 账户对话框 -->
    <el-dialog v-model="accountDialogVisible" :title="editingAccount ? '编辑账户' : '新建账户'" width="520px">
      <el-form :model="accountForm" label-width="90px" size="small">
        <el-form-item label="名称" required>
          <el-input v-model="accountForm.name" />
        </el-form-item>
        <el-form-item label="类型">
          <el-select v-model="accountForm.account_type">
            <el-option label="资产" value="asset" />
            <el-option label="负债" value="liability" />
          </el-select>
        </el-form-item>
        <el-form-item label="子类型">
          <el-select v-model="accountForm.sub_type">
            <el-option label="储蓄卡" value="saving_card" />
            <el-option label="支付宝余额" value="alipay_balance" />
            <el-option label="微信零钱" value="wechat_change" />
            <el-option label="信用卡" value="credit_card" />
            <el-option label="花呗/白条" value="huabei" />
            <el-option label="京东白条" value="jd_baitiao" />
            <el-option label="代付账户" value="proxy_payment" />
            <el-option label="其他" value="other" />
          </el-select>
        </el-form-item>
        <el-form-item label="期初余额">
          <el-input-number v-model="accountForm.opening_balance" :precision="2" />
        </el-form-item>
        <el-form-item label="期初日期">
          <el-date-picker v-model="accountForm.opening_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" />
        </el-form-item>
        <template v-if="accountForm.account_type === 'liability'">
          <el-form-item label="信用额度">
            <el-input-number v-model="accountForm.credit_limit" :precision="2" />
          </el-form-item>
          <el-form-item label="账单日">
            <el-input-number v-model="accountForm.statement_day" :min="1" :max="28" />
          </el-form-item>
          <el-form-item label="还款日">
            <el-input-number v-model="accountForm.due_day" :min="1" :max="28" />
          </el-form-item>
        </template>
        <el-form-item label="匹配字符串">
          <div class="mk-section">
            <div class="mk-tags">
              <el-tag v-for="k in accountForm.match_keys" :key="k" closable size="small" @close="removeMatchKey(k)">{{ k }}</el-tag>
              <span v-if="!accountForm.match_keys.length" class="muted-sm">暂无，账户名本身会自动作为匹配键</span>
            </div>
            <div class="mk-input-row">
              <el-input v-model="mkInput" placeholder="输入别名后按回车" size="small" @keyup.enter="addMatchKey">
                <template #append><el-button @click="addMatchKey">添加</el-button></template>
              </el-input>
            </div>
            <div class="mk-hint">导入时若支付方式或对手方匹配任一字符串，则归到此账户。</div>
          </div>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="accountForm.note" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="accountDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveAccount">保存</el-button>
      </template>
    </el-dialog>

    <!-- 项目对话框 -->
    <el-dialog v-model="projDialogVisible" :title="editingProj ? '编辑项目' : '新建项目'" width="420px">
      <el-form :model="projForm" label-width="80px" size="small">
        <el-form-item label="名称" required>
          <el-input v-model="projForm.name" />
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="projForm.status">
            <el-option label="进行中" value="active" />
            <el-option label="已完成" value="finished" />
            <el-option label="已归档" value="archived" />
          </el-select>
        </el-form-item>
        <el-form-item label="开始日期">
          <el-date-picker v-model="projForm.start_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" />
        </el-form-item>
        <el-form-item label="结束日期">
          <el-date-picker v-model="projForm.end_date" type="date" value-format="YYYY-MM-DD" placeholder="选择日期" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="projForm.note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="projDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveProj">保存</el-button>
      </template>
    </el-dialog>

    <!-- 关键词规则组对话框 -->
    <el-dialog
      v-model="groupDialogVisible"
      :title="editingGroupId ? '编辑规则组' : '新建规则组'"
      width="540px"
    >
      <el-form :model="groupForm" label-width="100px" size="small">
        <el-form-item label="归类到" required>
          <el-select
            v-model="groupForm.target_category_id"
            filterable
            :disabled="!!editingGroupId"
            style="width: 100%"
          >
            <el-option v-for="opt in categoryOptions" :key="opt.id" :label="opt.label" :value="opt.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词" required>
          <el-input
            v-model="groupForm.keywords_text"
            type="textarea"
            :rows="6"
            placeholder="每行一个，也支持逗号 / 空格分隔。例如：&#10;药店&#10;医院&#10;买药&#10;药房"
          />
          <div class="mk-hint">
            子串匹配，命中即归到此类目。保存时会自动去重，整组替换。
          </div>
        </el-form-item>
        <el-form-item label="匹配字段">
          <el-radio-group v-model="groupForm.match_field">
            <el-radio-button value="any">商户或说明</el-radio-button>
            <el-radio-button value="counter_party">仅商户</el-radio-button>
            <el-radio-button value="product_desc">仅说明</el-radio-button>
          </el-radio-group>
          <div class="mk-hint">所有关键词共享此设置。需要差异化（比如 ETC 只匹商品说明）请拆成多组。</div>
        </el-form-item>
        <el-form-item label="优先级">
          <el-input-number v-model="groupForm.priority" :min="0" :max="1000" />
          <span class="muted-sm" style="margin-left: 8px">数字大的先匹配</span>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="groupDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="saveGroup">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.page {
  max-width: 1100px;
  margin: 0 auto;
}
.tab-actions {
  margin-bottom: 12px;
}
.section-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 8px;
}
.kw-tag {
  margin: 2px 4px 2px 0;
}
.kw-field {
  opacity: 0.6;
  font-size: 11px;
  margin-left: 2px;
}
.section-actions { flex-shrink: 0; }
.section-title {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 600;
}
.section-hint {
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.mk-tag {
  margin-right: 4px;
  margin-bottom: 2px;
}
.muted {
  color: var(--el-text-color-placeholder);
  font-size: 12px;
}
.mk-section {
  width: 100%;
}
.mk-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 26px;
  margin-bottom: 8px;
}
.mk-input-row {
  margin-bottom: 6px;
}
.mk-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  line-height: 1.5;
}
.muted-sm {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
}
</style>
