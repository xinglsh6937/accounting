<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { use } from 'echarts/core'
import { LineChart, PieChart } from 'echarts/charts'
import { TooltipComponent, GridComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import VChart from 'vue-echarts'
import api from '../api'
import {
  PALETTE, POS, NEG, INK, MUTED, GRID, AXIS_TEXT,
  money, compactMoney, baseTooltip,
} from '../charts'

use([LineChart, PieChart, TooltipComponent, GridComponent, CanvasRenderer])

const router = useRouter()

interface MonthStat { year: number; month: number; is_current?: boolean; income: number; expense: number; net: number }
interface AccountBalance { id: number; name: string; account_type: string; balance: number }
interface Overview {
  current_month: MonthStat
  previous_month: MonthStat
  total_asset: number
  total_liability: number
  net_worth: number
  accounts: AccountBalance[]
  alerts: { uncategorized: number }
}
interface TrendItem { label: string; assets: number; liabilities: number; net_worth: number }
interface CatNode { category_id: number | null; name: string; value: number }
interface RecentTx {
  id: number; type: string; occurred_at: string; amount: number
  counter_party: string | null; product_desc: string | null
  category_name: string | null; account_name: string | null
}

const overview = ref<Overview | null>(null)
const trend = ref<TrendItem[]>([])
const catNodes = ref<CatNode[]>([])
const catTotal = ref(0)
const recentTxns = ref<RecentTx[]>([])
const loading = ref(true)

const monthLabel = computed(() => {
  const m = overview.value?.current_month
  if (!m) return ''
  return m.is_current ? '本月' : `${m.year} 年 ${m.month} 月`
})

function deltaOf(cur: number, prev: number) {
  const d = cur - prev
  if (Math.abs(d) < 0.005) return { cls: 'flat', text: '持平' }
  const pct = prev !== 0 ? Math.abs(d / prev) * 100 : 0
  const arrow = d > 0 ? '▲' : '▼'
  const pctText = prev !== 0 ? ` ${pct.toFixed(0)}%` : ''
  return { cls: d > 0 ? 'up' : 'down', text: `${arrow} ¥${money(Math.abs(d))}${pctText}` }
}
const incDelta = computed(() =>
  overview.value ? deltaOf(overview.value.current_month.income, overview.value.previous_month.income) : null,
)
const expDelta = computed(() =>
  overview.value ? deltaOf(overview.value.current_month.expense, overview.value.previous_month.expense) : null,
)

// 账户分组：资产 / 负债
const assetAccounts = computed(() =>
  (overview.value?.accounts ?? []).filter((a) => a.account_type === 'asset' && Math.abs(a.balance) >= 0.005),
)
const liabilityAccounts = computed(() =>
  (overview.value?.accounts ?? []).filter((a) => a.account_type === 'liability' && Math.abs(a.balance) >= 0.005),
)
function liabDisplay(a: AccountBalance) {
  // 负债：余额为负=欠款，为正=溢缴
  if (a.balance < 0) return { prefix: '欠款 ', val: Math.abs(a.balance), cls: 'neg' }
  return { prefix: '溢缴 ', val: a.balance, cls: 'warn' }
}

async function load() {
  loading.value = true
  try {
    const ov = (await api.get('/api/stats/overview')).data as Overview
    overview.value = ov
    const m = ov.current_month
    const [tr, cat, recent] = await Promise.all([
      api.get('/api/stats/net_worth_trend?months=12'),
      api.get(`/api/stats/category_breakdown?type=expense&year=${m.year}&month=${m.month}`),
      api.get('/api/stats/recent_transactions?limit=8'),
    ])
    trend.value = tr.data
    catNodes.value = cat.data.roots
    catTotal.value = cat.data.total
    recentTxns.value = recent.data
  } finally {
    loading.value = false
  }
}
onMounted(load)

// ─── 迷你净资产曲线 ────────────────────────────────────────────────────────────
const trendOption = computed(() => ({
  tooltip: {
    trigger: 'axis', ...baseTooltip,
    valueFormatter: (v: number) => `¥${money(v)}`,
  },
  grid: { left: 6, right: 10, top: 12, bottom: 4, containLabel: true },
  xAxis: {
    type: 'category', boundaryGap: false,
    data: trend.value.map((d) => d.label.slice(2)),
    axisLine: { lineStyle: { color: GRID } }, axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT },
  },
  yAxis: {
    type: 'value', scale: true,
    splitLine: { lineStyle: { color: GRID, type: 'dashed' } },
    axisLabel: { ...AXIS_TEXT, formatter: (v: number) => compactMoney(v) },
  },
  series: [
    {
      name: '净资产', type: 'line', smooth: true, symbol: 'none',
      lineStyle: { width: 2.5, color: INK },
      areaStyle: {
        color: {
          type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
          colorStops: [
            { offset: 0, color: 'rgba(23,23,23,0.14)' },
            { offset: 1, color: 'rgba(23,23,23,0.01)' },
          ],
        },
      },
      data: trend.value.map((d) => d.net_worth),
    },
  ],
}))

const donutOption = computed(() => ({
  color: PALETTE,
  tooltip: {
    trigger: 'item', ...baseTooltip,
    formatter: (p: any) => `${p.name}<br/>¥${money(p.value)} (${p.percent}%)`,
  },
  series: [
    {
      type: 'pie', radius: ['60%', '84%'], center: ['50%', '50%'],
      itemStyle: { borderColor: '#fff', borderWidth: 2 },
      label: { show: false }, labelLine: { show: false },
      data: catNodes.value.map((n) => ({ name: n.name, value: n.value })),
    },
  ],
}))
const topCats = computed(() => catNodes.value.slice(0, 6))
const barColor = (i: number) => PALETTE[i % PALETTE.length]

const fmt = money
const txnLabel = (t: RecentTx) => t.counter_party || t.product_desc || '—'
</script>

<template>
  <div class="page" v-loading="loading">
    <div class="page-head">
      <div>
        <h2 class="ph-title">总览</h2>
        <div class="ph-sub">财务快照 · {{ monthLabel }}</div>
      </div>
    </div>

    <template v-if="overview">
      <el-alert
        v-if="overview.alerts.uncategorized > 0"
        type="warning"
        :closable="false"
        show-icon
        class="uncat-alert"
      >
        <template #title>
          有 {{ overview.alerts.uncategorized }} 笔交易尚未分类，
          <a class="alert-link" @click="router.push('/transactions')">前往流水页归类 →</a>
        </template>
      </el-alert>

      <!-- KPI -->
      <div class="kpi-grid">
        <div class="kpi">
          <div class="kpi-accent" />
          <div class="kpi-label">净资产</div>
          <div class="kpi-value">¥{{ fmt(overview.net_worth) }}</div>
          <div class="kpi-sub">
            <span class="pos">资产 ¥{{ compactMoney(overview.total_asset) }}</span>
            <span class="neg">负债 ¥{{ compactMoney(overview.total_liability) }}</span>
          </div>
        </div>
        <div class="kpi">
          <div class="kpi-accent" style="background: var(--pos)" />
          <div class="kpi-label">{{ monthLabel }}收入</div>
          <div class="kpi-value pos">¥{{ fmt(overview.current_month.income) }}</div>
          <div class="kpi-sub" v-if="incDelta">
            <span class="delta" :class="incDelta.cls">{{ incDelta.text }}</span>
            <span class="vs">较上月</span>
          </div>
        </div>
        <div class="kpi">
          <div class="kpi-accent" style="background: var(--neg)" />
          <div class="kpi-label">{{ monthLabel }}支出</div>
          <div class="kpi-value neg">¥{{ fmt(overview.current_month.expense) }}</div>
          <div class="kpi-sub" v-if="expDelta">
            <span class="delta" :class="expDelta.cls === 'up' ? 'down' : expDelta.cls === 'down' ? 'up' : 'flat'">
              {{ expDelta.text }}
            </span>
            <span class="vs">较上月</span>
          </div>
        </div>
        <div class="kpi">
          <div class="kpi-accent" :style="{ background: overview.current_month.net >= 0 ? 'var(--pos)' : 'var(--neg)' }" />
          <div class="kpi-label">{{ monthLabel }}结余</div>
          <div class="kpi-value" :class="overview.current_month.net >= 0 ? 'pos' : 'neg'">
            {{ overview.current_month.net >= 0 ? '+' : '-' }}¥{{ fmt(Math.abs(overview.current_month.net)) }}
          </div>
          <div class="kpi-sub">
            储蓄率
            {{ overview.current_month.income > 0
              ? ((overview.current_month.net / overview.current_month.income) * 100).toFixed(0)
              : 0 }}%
          </div>
        </div>
      </div>

      <!-- 净资产趋势 + 账户余额 -->
      <div class="grid-6-4">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">净资产趋势 <span class="pt-sub">近 12 个月</span></div>
            <a class="more-link" @click="router.push('/stats')">更多统计 →</a>
          </div>
          <div class="panel-body">
            <div v-if="!trend.length" class="empty-tip" style="height: 260px">暂无数据</div>
            <v-chart v-else class="chart" :option="trendOption" autoresize />
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">账户余额</div>
            <a class="more-link" @click="router.push('/accounts')">管理 →</a>
          </div>
          <div class="panel-body flush acc-body">
            <div class="acc-group-head">
              <span>资产</span>
              <span class="amt pos">¥{{ fmt(overview.total_asset) }}</span>
            </div>
            <div v-for="a in assetAccounts" :key="a.id" class="acc-row">
              <span class="acc-name">{{ a.name }}</span>
              <span class="amt" :class="a.balance < 0 ? 'neg' : ''">¥{{ fmt(a.balance) }}</span>
            </div>
            <template v-if="liabilityAccounts.length">
              <div class="acc-group-head border-top">
                <span>负债</span>
                <span class="amt neg">¥{{ fmt(overview.total_liability) }}</span>
              </div>
              <div v-for="a in liabilityAccounts" :key="a.id" class="acc-row">
                <span class="acc-name">{{ a.name }}</span>
                <span class="amt" :class="liabDisplay(a).cls">
                  {{ liabDisplay(a).prefix }}¥{{ fmt(liabDisplay(a).val) }}
                </span>
              </div>
            </template>
          </div>
        </div>
      </div>

      <!-- 支出分类 + 最近交易 -->
      <div class="grid-4-6">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">{{ monthLabel }}支出分类</div>
          </div>
          <div class="panel-body">
            <div v-if="!catNodes.length" class="empty-tip" style="height: 220px">暂无支出</div>
            <template v-else>
              <div class="donut-wrap">
                <v-chart class="donut" :option="donutOption" autoresize />
                <div class="donut-center">
                  <div class="dc-label">总支出</div>
                  <div class="dc-value">¥{{ compactMoney(catTotal) }}</div>
                </div>
              </div>
              <div class="cat-mini">
                <div v-for="(n, i) in topCats" :key="n.category_id ?? 'none'" class="cat-mini-row">
                  <span class="dot" :style="{ background: barColor(i) }" />
                  <span class="cmn">{{ n.name }}</span>
                  <span class="cmv amt">¥{{ fmt(n.value) }}</span>
                </div>
              </div>
            </template>
          </div>
        </div>

        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">最近交易</div>
            <a class="more-link" @click="router.push('/transactions')">全部 →</a>
          </div>
          <div class="panel-body flush">
            <div class="tx-list">
              <div v-for="t in recentTxns" :key="t.id" class="tx-row">
                <div class="tx-main">
                  <span class="tx-party">{{ txnLabel(t) }}</span>
                  <span class="tx-meta">
                    <span class="tx-date">{{ t.occurred_at }}</span>
                    <span v-if="t.category_name" class="tx-cat">{{ t.category_name }}</span>
                    <span v-if="t.account_name" class="tx-acc">· {{ t.account_name }}</span>
                  </span>
                </div>
                <span
                  class="tx-amt amt"
                  :class="t.type === 'income' ? 'pos' : t.type === 'expense' ? 'neg' : 'muted'"
                >
                  {{ t.type === 'income' ? '+' : t.type === 'expense' ? '-' : '' }}¥{{ fmt(t.amount) }}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.page { max-width: 1180px; margin: 0 auto; }
.uncat-alert { margin-bottom: 16px; border-radius: var(--radius); }
.alert-link { color: var(--el-color-warning); cursor: pointer; font-weight: 500; }
.alert-link:hover { text-decoration: underline; }

.kpi-sub .vs { color: var(--fg-muted); }
.kpi-sub .pos, .kpi-sub .neg { font-weight: 500; }

.grid-6-4 {
  display: grid;
  grid-template-columns: 1.55fr 1fr;
  gap: 16px;
}
.grid-4-6 {
  display: grid;
  grid-template-columns: 1fr 1.55fr;
  gap: 16px;
}
@media (max-width: 940px) {
  .grid-6-4, .grid-4-6 { grid-template-columns: 1fr; }
}
.grid-6-4 .panel, .grid-4-6 .panel { margin-bottom: 16px; }
.chart { height: 260px; width: 100%; }
.more-link, .alert-link { font-size: 12.5px; color: var(--accent); cursor: pointer; }
.more-link:hover { text-decoration: underline; }

/* 账户列表 */
.acc-body { max-height: 300px; overflow-y: auto; }
.acc-group-head {
  display: flex; justify-content: space-between;
  padding: 10px 18px; font-size: 12px; font-weight: 600;
  color: var(--fg-secondary); background: var(--bg-subtle);
}
.acc-group-head.border-top { border-top: 1px solid var(--border); }
.acc-row {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 18px; font-size: 13px;
  border-top: 1px solid var(--border);
}
.acc-name { color: var(--fg); }
.pos { color: var(--pos); }
.neg { color: var(--neg); }
.warn { color: var(--el-color-warning); }
.muted { color: var(--fg-muted); }

/* 环形图 */
.donut-wrap { position: relative; height: 200px; }
.donut { height: 200px; width: 100%; }
.donut-center {
  position: absolute; inset: 0;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center; pointer-events: none;
}
.dc-label { font-size: 12px; color: var(--fg-muted); }
.dc-value { font-size: 17px; font-weight: 650; letter-spacing: -0.02em; }
.cat-mini { margin-top: 12px; display: flex; flex-direction: column; gap: 4px; }
.cat-mini-row { display: flex; align-items: center; gap: 8px; font-size: 13px; }
.dot { width: 8px; height: 8px; border-radius: 3px; flex-shrink: 0; }
.cmn { flex: 1; color: var(--fg); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cmv { color: var(--fg-secondary); }

/* 最近交易 */
.tx-list { display: flex; flex-direction: column; }
.tx-row {
  display: flex; align-items: center; justify-content: space-between;
  gap: 12px; padding: 10px 18px;
  border-top: 1px solid var(--border);
}
.tx-row:first-child { border-top: none; }
.tx-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.tx-party { font-size: 13.5px; color: var(--fg); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tx-meta { font-size: 12px; color: var(--fg-muted); display: flex; gap: 6px; align-items: center; }
.tx-cat {
  background: var(--bg-muted); color: var(--fg-secondary);
  padding: 0 6px; border-radius: 10px; font-size: 11px;
}
.tx-amt { font-size: 14px; font-weight: 550; white-space: nowrap; }
</style>
