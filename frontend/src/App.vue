<script setup lang="ts">
import { ref, computed } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import api from './api'

const route = useRoute()
const active = computed(() => route.path)

const navItems = [
  { path: '/overview', label: '总览' },
  { path: '/transactions', label: '流水' },
  { path: '/accounts', label: '账户' },
  { path: '/stats', label: '统计' },
  { path: '/import', label: '导入' },
  { path: '/config', label: '配置' },
]

// ─── 记一笔 快速录入 ──────────────────────────────────────────────────────────
const quickVisible = ref(false)
const quickAccounts = ref<{ id: number; name: string }[]>([])
const quickCategories = ref<{ id: number; name: string; parent_id: number | null; applies_to: string }[]>([])
const quickForm = ref({
  type: 'expense',
  occurred_at: new Date().toISOString().slice(0, 10),
  amount: null as number | null,
  account_id: null as number | null,
  from_account_id: null as number | null,
  to_account_id: null as number | null,
  category_id: null as number | null,
  counter_party: '',
  note: '',
})
const quickSaving = ref(false)

const filteredQuickCats = computed(() =>
  quickCategories.value.filter(
    (c) =>
      c.applies_to === quickForm.value.type ||
      c.applies_to === 'both' ||
      c.applies_to == null,
  ),
)

async function openQuick() {
  if (quickAccounts.value.length === 0) {
    const [accs, cats] = await Promise.all([
      api.get('/api/accounts'),
      api.get('/api/categories'),
    ])
    quickAccounts.value = accs.data
    quickCategories.value = cats.data
  }
  quickForm.value = {
    type: 'expense',
    occurred_at: new Date().toISOString().slice(0, 10),
    amount: null,
    account_id: quickAccounts.value[0]?.id ?? null,
    from_account_id: null,
    to_account_id: null,
    category_id: null,
    counter_party: '',
    note: '',
  }
  quickVisible.value = true
}

async function saveQuick() {
  const isTransfer = quickForm.value.type === 'transfer'
  if (!quickForm.value.amount) {
    ElMessage.warning('请填写金额')
    return
  }
  if (isTransfer && (!quickForm.value.from_account_id || !quickForm.value.to_account_id)) {
    ElMessage.warning('转账需要选择转出和转入账户')
    return
  }
  if (!isTransfer && !quickForm.value.account_id) {
    ElMessage.warning('请选择账户')
    return
  }
  quickSaving.value = true
  try {
    const payload: any = {
      type: quickForm.value.type,
      occurred_at: quickForm.value.occurred_at + 'T12:00:00',
      amount: quickForm.value.amount,
      counter_party: quickForm.value.counter_party || null,
      note: quickForm.value.note || null,
    }
    if (isTransfer) {
      payload.from_account_id = quickForm.value.from_account_id
      payload.to_account_id = quickForm.value.to_account_id
    } else {
      payload.account_id = quickForm.value.account_id
      payload.category_id = quickForm.value.category_id || null
    }
    await api.post('/api/transactions/manual', payload)
    ElMessage.success('已记录')
    quickVisible.value = false
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || '记录失败')
  } finally {
    quickSaving.value = false
  }
}
</script>

<template>
  <div class="app-shell">
    <!-- 左侧边栏 -->
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">¥</span>
        <span class="brand-name">记账</span>
      </div>

      <el-button class="quick-add" type="primary" @click="openQuick">
        ＋ 记一笔
      </el-button>

      <nav class="nav">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="nav-item"
          :class="{ active: active === item.path }"
        >
          {{ item.label }}
        </router-link>
      </nav>

      <div class="sidebar-foot">本地账本 · 完全离线</div>
    </aside>

    <!-- 主内容区 -->
    <main class="content">
      <router-view />
    </main>
  </div>

  <!-- 记一笔 对话框 -->
  <el-dialog v-model="quickVisible" title="记一笔" width="400px">
    <el-form :model="quickForm" label-width="70px" size="small">
      <el-form-item label="类型">
        <el-radio-group v-model="quickForm.type">
          <el-radio-button value="expense">支出</el-radio-button>
          <el-radio-button value="income">收入</el-radio-button>
          <el-radio-button value="transfer">转账</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="日期">
        <el-date-picker
          v-model="quickForm.occurred_at"
          type="date"
          value-format="YYYY-MM-DD"
          style="width: 100%"
        />
      </el-form-item>
      <el-form-item label="金额" required>
        <el-input-number
          v-model="quickForm.amount"
          :precision="2"
          :min="0.01"
          style="width: 100%"
          controls-position="right"
        />
      </el-form-item>
      <!-- expense / income -->
      <template v-if="quickForm.type !== 'transfer'">
        <el-form-item label="账户" required>
          <el-select v-model="quickForm.account_id" style="width: 100%">
            <el-option v-for="acc in quickAccounts" :key="acc.id" :label="acc.name" :value="acc.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="类目">
          <el-select v-model="quickForm.category_id" clearable style="width: 100%">
            <el-option v-for="c in filteredQuickCats" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
        </el-form-item>
      </template>
      <!-- transfer -->
      <template v-else>
        <el-form-item label="转出账户" required>
          <el-select v-model="quickForm.from_account_id" style="width: 100%">
            <el-option v-for="acc in quickAccounts" :key="acc.id" :label="acc.name" :value="acc.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="转入账户" required>
          <el-select v-model="quickForm.to_account_id" style="width: 100%">
            <el-option v-for="acc in quickAccounts" :key="acc.id" :label="acc.name" :value="acc.id" />
          </el-select>
        </el-form-item>
      </template>
      <el-form-item label="对方">
        <el-input v-model="quickForm.counter_party" placeholder="商家/对方名称" />
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="quickForm.note" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="quickVisible = false">取消</el-button>
      <el-button type="primary" :loading="quickSaving" @click="saveQuick">记录</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.app-shell {
  display: flex;
  min-height: 100vh;
}

/* ── 侧边栏 ── */
.sidebar {
  width: 232px;
  flex-shrink: 0;
  background: var(--bg);
  border-right: 1px solid var(--border);
  padding: 20px 16px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  position: sticky;
  top: 0;
  height: 100vh;
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 8px;
}
.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: #171717;
  color: #fff;
  display: grid;
  place-items: center;
  font-weight: 700;
  font-size: 16px;
}
.brand-name {
  font-weight: 600;
  font-size: 16px;
  letter-spacing: -0.01em;
}
.quick-add {
  width: 100%;
  font-weight: 500;
}
.nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.nav-item {
  display: block;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  color: var(--fg-secondary);
  text-decoration: none;
  font-size: 14px;
  font-weight: 500;
  transition: background 0.12s ease, color 0.12s ease;
}
.nav-item:hover {
  background: var(--bg-muted);
  color: var(--fg);
}
.nav-item.active {
  background: var(--bg-muted);
  color: var(--fg);
}
.sidebar-foot {
  margin-top: auto;
  font-size: 12px;
  color: var(--fg-muted);
  padding: 8px;
}

/* ── 主内容 ── */
.content {
  flex: 1;
  min-width: 0;
  padding: 32px 40px;
  max-width: 1180px;
}
@media (max-width: 720px) {
  .app-shell { flex-direction: column; }
  .sidebar {
    width: 100%; height: auto; position: relative;
    flex-direction: row; flex-wrap: wrap; align-items: center; gap: 10px;
  }
  .nav { flex-direction: row; flex-wrap: wrap; }
  .quick-add { width: auto; }
  .sidebar-foot { display: none; }
  .content { padding: 20px; }
}
</style>
