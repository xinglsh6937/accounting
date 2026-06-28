<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { use } from 'echarts/core'
import { PieChart } from 'echarts/charts'
import { TitleComponent, TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import VChart from 'vue-echarts'
import api from '../api'

use([PieChart, TitleComponent, TooltipComponent, LegendComponent, CanvasRenderer])

interface MonthStat {
  year: number
  month: number
  income: number
  expense: number
  net: number
}

interface AccountBalance {
  id: number
  name: string
  account_type: string
  balance: number
}

interface Overview {
  current_month: MonthStat & { year: number; month: number }
  previous_month: MonthStat
  total_asset: number
  total_liability: number
  net_worth: number
  accounts: AccountBalance[]
  alerts: { uncategorized: number }
}

interface CategoryItem {
  category_id: number | null
  name: string
  value: number
}

interface RecentTx {
  id: number
  type: string
  occurred_at: string
  amount: number
  counter_party: string | null
  product_desc: string | null
  category_name: string | null
  account_name: string | null
}

const overview = ref<Overview | null>(null)
const categories = ref<CategoryItem[]>([])
const recentTxns = ref<RecentTx[]>([])
const loading = ref(true)

const fmt = (n: number) =>
  n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

const sign = (n: number) => (n >= 0 ? '+' : '')
const isLiability = (a: AccountBalance) => a.account_type === 'liability'

function accountBalanceClass(row: AccountBalance) {
  if (Math.abs(row.balance) < 0.005) return 'muted'
  if (isLiability(row)) return row.balance < 0 ? 'neg' : 'warn'
  return row.balance < 0 ? 'neg' : 'pos'
}

function accountBalancePrefix(row: AccountBalance) {
  if (!isLiability(row)) return ''
  return row.balance < 0 ? '欠款 ' : '溢缴 '
}

function accountDisplayBalance(row: AccountBalance) {
  return isLiability(row) ? Math.abs(row.balance) : row.balance
}

async function load() {
  loading.value = true
  try {
    const [ov, cat, recent] = await Promise.all([
      api.get('/api/stats/overview'),
      api.get('/api/stats/categories?type=expense'),
      api.get('/api/stats/recent_transactions?limit=10'),
    ])
    overview.value = ov.data
    categories.value = cat.data
    recentTxns.value = recent.data
  } finally {
    loading.value = false
  }
}

const pieOption = () => ({
  tooltip: { trigger: 'item', formatter: '{b}: ¥{c} ({d}%)' },
  legend: { type: 'scroll', bottom: 0, left: 'center' },
  series: [
    {
      type: 'pie',
      radius: ['40%', '65%'],
      center: ['50%', '44%'],
      itemStyle: { borderRadius: 4 },
      label: { show: false },
      emphasis: { label: { show: true, fontSize: 14 } },
      data: categories.value.map((c) => ({ name: c.name, value: c.value })),
    },
  ],
})

onMounted(load)
</script>

<template>
  <div class="page" v-loading="loading">
    <h2>总览</h2>

    <template v-if="overview">
      <!-- 提醒条 -->
      <el-alert
        v-if="overview.alerts.uncategorized > 0"
        type="warning"
        :title="`有 ${overview.alerts.uncategorized} 笔交易尚未分类，前往流水页归类。`"
        show-icon
        :closable="false"
        style="margin-bottom: 16px"
      />

      <!-- 本月收支 -->
      <el-row :gutter="16" class="stat-row">
        <el-col :span="6">
          <el-card shadow="never" class="stat-card income">
            <div class="stat-label">本月收入</div>
            <div class="stat-value">¥{{ fmt(overview.current_month.income) }}</div>
            <div class="stat-sub">
              上月 ¥{{ fmt(overview.previous_month.income) }}
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never" class="stat-card expense">
            <div class="stat-label">本月支出</div>
            <div class="stat-value">¥{{ fmt(overview.current_month.expense) }}</div>
            <div class="stat-sub">
              上月 ¥{{ fmt(overview.previous_month.expense) }}
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never" class="stat-card net">
            <div class="stat-label">本月结余</div>
            <div class="stat-value" :class="overview.current_month.net >= 0 ? 'pos' : 'neg'">
              {{ sign(overview.current_month.net) }}¥{{ fmt(Math.abs(overview.current_month.net)) }}
            </div>
            <div class="stat-sub">
              上月 {{ sign(overview.previous_month.net) }}¥{{ fmt(Math.abs(overview.previous_month.net)) }}
            </div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never" class="stat-card worth">
            <div class="stat-label">净资产</div>
            <div class="stat-value" :class="overview.net_worth >= 0 ? 'pos' : 'neg'">
              ¥{{ fmt(overview.net_worth) }}
            </div>
            <div class="stat-sub">
              资产 ¥{{ fmt(overview.total_asset) }} / 负债 ¥{{ fmt(overview.total_liability) }}
            </div>
          </el-card>
        </el-col>
      </el-row>

      <!-- 账户余额 + 类目饼图 -->
      <el-row :gutter="16" class="main-row">
        <el-col :span="10">
          <el-card shadow="never">
            <template #header>账户余额</template>
            <el-table :data="overview.accounts" size="small" :show-header="false">
              <el-table-column prop="name" />
              <el-table-column align="right" width="140">
                <template #default="{ row }">
                  <span :class="accountBalanceClass(row)">
                    {{ accountBalancePrefix(row) }}¥{{ fmt(accountDisplayBalance(row)) }}
                  </span>
                </template>
              </el-table-column>
            </el-table>
          </el-card>
        </el-col>
        <el-col :span="14">
          <el-card shadow="never">
            <template #header>本月支出分类</template>
            <div v-if="categories.length === 0" class="empty-tip">暂无数据</div>
            <v-chart
              v-else
              class="pie-chart"
              :option="pieOption()"
              autoresize
            />
          </el-card>
        </el-col>
      </el-row>

      <!-- 最近交易 -->
      <el-card shadow="never" class="recent-card">
        <template #header>最近交易</template>
        <el-table :data="recentTxns" size="small" stripe>
          <el-table-column prop="occurred_at" label="日期" width="100" />
          <el-table-column label="交易方" min-width="160">
            <template #default="{ row }">
              {{ row.counter_party || row.product_desc || '—' }}
            </template>
          </el-table-column>
          <el-table-column prop="category_name" label="类目" width="120">
            <template #default="{ row }">
              <el-tag v-if="row.category_name" size="small" type="info">
                {{ row.category_name }}
              </el-tag>
              <span v-else class="uncat">未分类</span>
            </template>
          </el-table-column>
          <el-table-column prop="account_name" label="账户" width="140" />
          <el-table-column label="金额" width="120" align="right">
            <template #default="{ row }">
              <span :class="row.type === 'income' ? 'pos' : 'neg'">
                {{ row.type === 'income' ? '+' : '-' }}¥{{ fmt(row.amount) }}
              </span>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </template>
  </div>
</template>

<style scoped>
.page {
  max-width: 1200px;
  margin: 0 auto;
}
.stat-row {
  margin-bottom: 16px;
}
.stat-card {
  text-align: center;
  padding: 8px 0;
}
.stat-label {
  font-size: 13px;
  color: var(--el-text-color-secondary);
  margin-bottom: 6px;
}
.stat-value {
  font-size: 24px;
  font-weight: 600;
  margin-bottom: 4px;
}
.stat-sub {
  font-size: 12px;
  color: var(--el-text-color-placeholder);
}
.pos { color: #18a058; }
.neg { color: #d03050; }
.warn { color: #d9822b; }
.muted { color: var(--el-text-color-placeholder); }
.income .stat-value { color: #18a058; }
.expense .stat-value { color: #d03050; }
.main-row { margin-bottom: 16px; }
.pie-chart {
  height: 280px;
  width: 100%;
}
.recent-card { margin-top: 0; }
.uncat { color: var(--el-text-color-placeholder); font-size: 12px; }
.empty-tip {
  height: 280px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--el-text-color-placeholder);
}
</style>
