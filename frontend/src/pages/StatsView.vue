<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { use } from 'echarts/core'
import { LineChart, BarChart, PieChart } from 'echarts/charts'
import {
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import VChart from 'vue-echarts'
import api from '../api'
import {
  PALETTE, POS, NEG, INK, MUTED, GRID, AXIS_TEXT,
  money, compactMoney, baseTooltip,
} from '../charts'

use([
  LineChart, BarChart, PieChart,
  TitleComponent, TooltipComponent, LegendComponent, GridComponent,
  CanvasRenderer,
])

interface MonthlyItem {
  year: number; month: number; label: string
  income: number; expense: number; net: number
}
interface TrendItem { label: string; assets: number; liabilities: number; net_worth: number }
interface CatNode { category_id: number | null; name: string; value: number; children: CatNode[] }
interface Breakdown {
  period: { start: string; end: string }
  type: string; total: number; roots: CatNode[]
}
interface Merchant { name: string; value: number; count: number }

// ─── 全局期间：预设(近 N 月) 或 自定义月份区间 ────────────────────────────────
const monthRange = ref(12)
const customRange = ref<[string, string] | null>(null)

// 生成查询串：自定义区间优先，否则近 N 月
const periodQS = computed(() => {
  if (customRange.value) {
    const [a, b] = customRange.value // 'YYYY-MM'
    const [ey, em] = b.split('-').map(Number)
    const lastDay = new Date(ey, em, 0).getDate()
    return `start=${a}-01&end=${b}-${String(lastDay).padStart(2, '0')}`
  }
  return `months=${monthRange.value}`
})

const monthlyData = ref<MonthlyItem[]>([])
const trendData = ref<TrendItem[]>([])
const breakdown = ref<Breakdown | null>(null)
const merchants = ref<Merchant[]>([])
const catType = ref<'expense' | 'income'>('expense')
const drillRoot = ref<CatNode | null>(null)   // 下钻到某一级类目
const daifu = ref<{ total: number; count: number }>({ total: 0, count: 0 })

const router = useRouter()

// ─── 加载 ─────────────────────────────────────────────────────────────────────
async function loadMonthly() {
  const { data } = await api.get(`/api/stats/monthly?${periodQS.value}`)
  monthlyData.value = data
}
async function loadTrend() {
  const { data } = await api.get(`/api/stats/net_worth_trend?${periodQS.value}`)
  trendData.value = data
}
async function loadBreakdown() {
  const { data } = await api.get(
    `/api/stats/category_breakdown?type=${catType.value}&${periodQS.value}`,
  )
  breakdown.value = data
  drillRoot.value = null
}
async function loadMerchants() {
  const { data } = await api.get(
    `/api/stats/top_merchants?type=${catType.value}&${periodQS.value}&limit=12`,
  )
  merchants.value = data
}
async function loadDaifu() {
  const { data } = await api.get(`/api/stats/daifu_summary?${periodQS.value}`)
  daifu.value = data
}

function reloadAll() {
  loadMonthly(); loadTrend(); loadBreakdown(); loadMerchants(); loadDaifu()
}
function goDaifu() {
  router.push({ path: '/transactions', query: { daifu: '1' } })
}
// 点预设 → 清掉自定义区间再刷新
function pickPreset(n: number) {
  monthRange.value = n
  customRange.value = null
  reloadAll()
}
// 自定义区间变化 → 刷新（清空则回落到当前预设）
function onCustomRange() {
  reloadAll()
}
watch(catType, () => { loadBreakdown(); loadMerchants() })
onMounted(reloadAll)

// ─── KPI（窗口内合计） ──────────────────────────────────────────────────────────
const kpi = computed(() => {
  const inc = monthlyData.value.reduce((s, d) => s + d.income, 0)
  const exp = monthlyData.value.reduce((s, d) => s + d.expense, 0)
  const net = inc - exp
  const rate = inc > 0 ? (net / inc) * 100 : 0
  const activeMonths = monthlyData.value.filter((d) => d.income || d.expense).length || 1
  return { inc, exp, net, rate, avgExp: exp / activeMonths }
})
const latestNetWorth = computed(() =>
  trendData.value.length ? trendData.value[trendData.value.length - 1].net_worth : 0,
)

// ─── 净资产趋势 ────────────────────────────────────────────────────────────────
const trendOption = computed(() => ({
  color: [INK, POS, NEG],
  tooltip: {
    trigger: 'axis',
    ...baseTooltip,
    valueFormatter: (v: number) => `¥${money(v)}`,
  },
  legend: {
    data: ['净资产', '总资产', '总负债'],
    top: 0, right: 0, icon: 'roundRect', itemWidth: 10, itemHeight: 10,
    textStyle: { color: MUTED, fontSize: 12 },
  },
  grid: { left: 8, right: 12, bottom: 4, top: 36, containLabel: true },
  xAxis: {
    type: 'category',
    boundaryGap: false,
    data: trendData.value.map((d) => d.label),
    axisLine: { lineStyle: { color: GRID } },
    axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT },
  },
  yAxis: {
    type: 'value',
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
      data: trendData.value.map((d) => d.net_worth),
    },
    {
      name: '总资产', type: 'line', smooth: true, symbol: 'none',
      lineStyle: { width: 1.5, color: POS, type: 'dashed' },
      data: trendData.value.map((d) => d.assets),
    },
    {
      name: '总负债', type: 'line', smooth: true, symbol: 'none',
      lineStyle: { width: 1.5, color: NEG, type: 'dashed' },
      data: trendData.value.map((d) => d.liabilities),
    },
  ],
}))

// ─── 月度收支 ──────────────────────────────────────────────────────────────────
const monthlyOption = computed(() => ({
  color: [POS, NEG],
  tooltip: {
    trigger: 'axis', ...baseTooltip,
    axisPointer: { type: 'shadow' },
    valueFormatter: (v: number) => `¥${money(v)}`,
  },
  legend: {
    data: ['收入', '支出', '结余'], top: 0, right: 0,
    icon: 'roundRect', itemWidth: 10, itemHeight: 10,
    textStyle: { color: MUTED, fontSize: 12 },
  },
  grid: { left: 8, right: 8, bottom: 4, top: 36, containLabel: true },
  xAxis: {
    type: 'category',
    data: monthlyData.value.map((d) => d.label.slice(2)),
    axisLine: { lineStyle: { color: GRID } },
    axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT },
  },
  yAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: GRID, type: 'dashed' } },
    axisLabel: { ...AXIS_TEXT, formatter: (v: number) => compactMoney(v) },
  },
  series: [
    {
      name: '收入', type: 'bar', barMaxWidth: 14, itemStyle: { borderRadius: [3, 3, 0, 0] },
      data: monthlyData.value.map((d) => d.income),
    },
    {
      name: '支出', type: 'bar', barMaxWidth: 14, itemStyle: { borderRadius: [3, 3, 0, 0] },
      data: monthlyData.value.map((d) => d.expense),
    },
    {
      name: '结余', type: 'line', smooth: true, symbol: 'circle', symbolSize: 5,
      lineStyle: { width: 2, color: INK }, itemStyle: { color: INK },
      data: monthlyData.value.map((d) => d.net),
    },
  ],
}))

// ─── 类目分布（可下钻） ──────────────────────────────────────────────────────────
const currentNodes = computed<CatNode[]>(() =>
  drillRoot.value ? drillRoot.value.children : breakdown.value?.roots ?? [],
)
const breakdownTotal = computed(() =>
  currentNodes.value.reduce((s, n) => s + n.value, 0),
)
const donutOption = computed(() => ({
  color: PALETTE,
  tooltip: {
    trigger: 'item', ...baseTooltip,
    formatter: (p: any) => `${p.name}<br/>¥${money(p.value)} (${p.percent}%)`,
  },
  series: [
    {
      type: 'pie', radius: ['58%', '82%'], center: ['50%', '50%'],
      avoidLabelOverlap: true, itemStyle: { borderColor: '#fff', borderWidth: 2 },
      label: { show: false }, labelLine: { show: false },
      emphasis: { scale: true, scaleSize: 4 },
      data: currentNodes.value.map((n) => ({ name: n.name, value: n.value })),
    },
  ],
}))
// 下钻视图下点二级类目 → 跳流水；根视图下点有子类目的一级 → 下钻
function onCatRowClick(node: CatNode) {
  if (drillRoot.value) {
    jumpToCategory(node.category_id)
  } else if (node.children.length) {
    drillRoot.value = node
  } else {
    jumpToCategory(node.category_id)
  }
}
const barColor = (i: number) => PALETTE[i % PALETTE.length]

// ─── 带筛选条件跳转到流水页 ────────────────────────────────────────────────────
function periodQuery(): Record<string, string> {
  const q: Record<string, string> = { type: catType.value }
  if (breakdown.value) {
    q.start = breakdown.value.period.start
    q.end = breakdown.value.period.end
  }
  return q
}
function jumpToCategory(categoryId: number | null) {
  const q = periodQuery()
  if (categoryId != null) q.category = String(categoryId)
  router.push({ path: '/transactions', query: q })
}
function jumpToMerchant(name: string) {
  router.push({ path: '/transactions', query: { ...periodQuery(), keyword: name } })
}

// ─── 二级支出分类排行（拍平所有二级类目，点击跳流水） ──────────────────────────
interface LeafRow { id: number | null; name: string; value: number }
const SYSTEM_CATS = new Set(['未分类', '未匹配退款（待复核）', '余额调整'])
const leafRows = computed<LeafRow[]>(() => {
  const rows: LeafRow[] = []
  for (const root of breakdown.value?.roots ?? []) {
    if (root.category_id == null) continue // 未分类根：无单一类目 id，跳过
    if (SYSTEM_CATS.has(root.name)) continue // 系统类目不算真实二级分类
    if (root.children.length) {
      const childSum = root.children.reduce((s, c) => s + c.value, 0)
      for (const c of root.children) {
        rows.push({ id: c.category_id, name: `${root.name} / ${c.name}`, value: c.value })
      }
      const remainder = root.value - childSum
      if (remainder > 0.005) {
        rows.push({ id: root.category_id, name: `${root.name} / (未细分)`, value: remainder })
      }
    } else {
      rows.push({ id: root.category_id, name: root.name, value: root.value })
    }
  }
  return rows.sort((a, b) => b.value - a.value)
})
const LEAF_TOP = 20
const leafTop = computed(() => leafRows.value.slice(0, LEAF_TOP))
const leafBarOption = computed(() => ({
  color: [catType.value === 'expense' ? NEG : POS],
  tooltip: {
    trigger: 'axis', ...baseTooltip, axisPointer: { type: 'shadow' },
    formatter: (ps: any[]) => `${ps[0].name}<br/>¥${money(ps[0].value)}（点击查看流水）`,
  },
  grid: { left: 8, right: 60, top: 6, bottom: 4, containLabel: true },
  xAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: GRID, type: 'dashed' } },
    axisLabel: { ...AXIS_TEXT, formatter: (v: number) => compactMoney(v) },
  },
  yAxis: {
    type: 'category', inverse: true,
    data: leafTop.value.map((r) => r.name),
    axisLine: { show: false }, axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT, fontSize: 12 },
  },
  series: [
    {
      type: 'bar', barMaxWidth: 15, itemStyle: { borderRadius: [0, 3, 3, 0] },
      data: leafTop.value.map((r) => r.value),
      label: {
        show: true, position: 'right', fontSize: 11, color: MUTED,
        formatter: (p: any) => `¥${compactMoney(p.value)}`,
      },
    },
  ],
}))
function onLeafClick(p: any) {
  const r = leafTop.value[p.dataIndex]
  if (r) jumpToCategory(r.id)
}

// ─── Top 商户 ─────────────────────────────────────────────────────────────────
const merchantOption = computed(() => ({
  color: [catType.value === 'expense' ? NEG : POS],
  tooltip: {
    trigger: 'axis', ...baseTooltip, axisPointer: { type: 'shadow' },
    formatter: (ps: any[]) => {
      const m = merchants.value[ps[0].dataIndex]
      return `${ps[0].name}<br/>¥${money(ps[0].value)} · ${m?.count ?? 0} 笔（点击查看流水）`
    },
  },
  grid: { left: 8, right: 24, top: 8, bottom: 4, containLabel: true },
  xAxis: {
    type: 'value',
    splitLine: { lineStyle: { color: GRID, type: 'dashed' } },
    axisLabel: { ...AXIS_TEXT, formatter: (v: number) => compactMoney(v) },
  },
  yAxis: {
    type: 'category', inverse: true,
    data: merchants.value.map((m) => (m.name.length > 10 ? m.name.slice(0, 10) + '…' : m.name)),
    axisLine: { show: false }, axisTick: { show: false },
    axisLabel: { ...AXIS_TEXT, fontSize: 12 },
  },
  series: [
    {
      type: 'bar', barMaxWidth: 15, itemStyle: { borderRadius: [0, 3, 3, 0] },
      data: merchants.value.map((m) => m.value),
    },
  ],
}))
function onMerchantClick(p: any) {
  const m = merchants.value[p.dataIndex]
  if (m) jumpToMerchant(m.name)
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="ph-title">统计</h2>
        <div class="ph-sub" v-if="breakdown">
          区间 {{ breakdown.period.start }} ~ {{ breakdown.period.end }}
        </div>
      </div>
      <div class="ph-actions">
        <el-radio-group
          :model-value="customRange ? '' : monthRange"
          size="default"
          @change="(v: any) => pickPreset(Number(v))"
        >
          <el-radio-button :value="1">近 1 月</el-radio-button>
          <el-radio-button :value="3">近 3 月</el-radio-button>
          <el-radio-button :value="6">近 6 月</el-radio-button>
          <el-radio-button :value="12">近 12 月</el-radio-button>
          <el-radio-button :value="24">近 24 月</el-radio-button>
        </el-radio-group>
        <el-date-picker
          v-model="customRange"
          type="monthrange"
          value-format="YYYY-MM"
          range-separator="~"
          start-placeholder="起始月"
          end-placeholder="结束月"
          unlink-panels
          style="width: 240px"
          @change="onCustomRange"
        />
      </div>
    </div>

    <!-- KPI -->
    <div class="kpi-grid">
      <div class="kpi">
        <div class="kpi-accent" style="background: var(--pos)" />
        <div class="kpi-label">区间收入</div>
        <div class="kpi-value pos">¥{{ money(kpi.inc) }}</div>
        <div class="kpi-sub">共 {{ monthlyData.length }} 个月</div>
      </div>
      <div class="kpi">
        <div class="kpi-accent" style="background: var(--neg)" />
        <div class="kpi-label">区间支出</div>
        <div class="kpi-value neg">¥{{ money(kpi.exp) }}</div>
        <div class="kpi-sub">月均 ¥{{ money(kpi.avgExp) }}</div>
      </div>
      <div class="kpi">
        <div class="kpi-accent" :style="{ background: kpi.net >= 0 ? 'var(--pos)' : 'var(--neg)' }" />
        <div class="kpi-label">区间结余</div>
        <div class="kpi-value" :class="kpi.net >= 0 ? 'pos' : 'neg'">
          {{ kpi.net >= 0 ? '+' : '-' }}¥{{ money(Math.abs(kpi.net)) }}
        </div>
        <div class="kpi-sub">储蓄率 {{ kpi.rate.toFixed(1) }}%</div>
      </div>
      <div class="kpi">
        <div class="kpi-accent" />
        <div class="kpi-label">当前净资产</div>
        <div class="kpi-value">¥{{ money(latestNetWorth) }}</div>
        <div class="kpi-sub">最新月末口径</div>
      </div>
    </div>

    <!-- 代付标记汇总（代付已不是类目，仅作标记跟踪） -->
    <div v-if="daifu.count" class="daifu-strip" @click="goDaifu">
      <span class="ds-icon">🫶</span>
      <span class="ds-text">
        其中<b>代付（替老婆付）</b> ¥{{ money(daifu.total) }} · {{ daifu.count }} 笔
        <span class="ds-hint">（已按真实商户归类，此处仅按标记汇总）</span>
      </span>
      <span class="ds-link">查看明细 →</span>
    </div>

    <!-- 净资产趋势 -->
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">
          净资产趋势 <span class="pt-sub">月末资产 − 负债</span>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="!trendData.length" class="empty-tip" style="height: 300px">暂无数据</div>
        <v-chart v-else class="chart tall" :option="trendOption" autoresize />
      </div>
    </div>

    <!-- 月度收支 + 类目分布 -->
    <div class="two-col">
      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">月度收支</div>
        </div>
        <div class="panel-body">
          <div v-if="!monthlyData.length" class="empty-tip" style="height: 300px">暂无数据</div>
          <v-chart v-else class="chart" :option="monthlyOption" autoresize />
        </div>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="panel-title">
            类目分布
            <span v-if="drillRoot" class="pt-sub">
              / {{ drillRoot.name }}
              <a class="back-link" @click="drillRoot = null">← 返回</a>
            </span>
          </div>
          <el-radio-group v-model="catType" size="small">
            <el-radio-button value="expense">支出</el-radio-button>
            <el-radio-button value="income">收入</el-radio-button>
          </el-radio-group>
        </div>
        <div class="panel-body">
          <div v-if="!currentNodes.length" class="empty-tip" style="height: 300px">暂无数据</div>
          <div v-else class="cat-split">
            <div class="donut-wrap">
              <v-chart class="donut" :option="donutOption" autoresize />
              <div class="donut-center">
                <div class="dc-label">{{ catType === 'expense' ? '总支出' : '总收入' }}</div>
                <div class="dc-value">¥{{ compactMoney(breakdownTotal) }}</div>
              </div>
            </div>
            <div class="cat-list">
              <div
                v-for="(n, i) in currentNodes"
                :key="n.category_id ?? 'none'"
                class="cat-row"
                :class="{ clickable: drillRoot || n.children.length || n.category_id != null }"
                @click="onCatRowClick(n)"
              >
                <span class="dot" :style="{ background: barColor(i) }" />
                <span class="cat-name">
                  {{ n.name }}
                  <span v-if="!drillRoot && n.children.length" class="drill-hint">›</span>
                  <span v-else-if="n.category_id != null" class="jump-hint">↗</span>
                </span>
                <span class="cat-bar-track">
                  <span
                    class="cat-bar"
                    :style="{ width: (breakdownTotal ? (n.value / breakdownTotal) * 100 : 0) + '%', background: barColor(i) }"
                  />
                </span>
                <span class="cat-val amt">¥{{ money(n.value) }}</span>
                <span class="cat-pct">{{ breakdownTotal ? ((n.value / breakdownTotal) * 100).toFixed(0) : 0 }}%</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 二级分类排行（点击跳流水） -->
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">
          二级分类排行
          <span class="pt-sub">
            {{ catType === 'expense' ? '支出' : '收入' }} · 共 {{ leafRows.length }} 项，点柱查看对应流水
          </span>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="!leafTop.length" class="empty-tip" style="height: 260px">暂无数据</div>
        <v-chart
          v-else
          class="chart clickable-chart"
          :style="{ height: Math.max(260, leafTop.length * 26) + 'px' }"
          :option="leafBarOption"
          autoresize
          @click="onLeafClick"
        />
      </div>
    </div>

    <!-- Top 商户 -->
    <div class="panel">
      <div class="panel-head">
        <div class="panel-title">
          Top 交易方
          <span class="pt-sub">{{ catType === 'expense' ? '按支出' : '按收入' }} · 点柱查看对应流水</span>
        </div>
      </div>
      <div class="panel-body">
        <div v-if="!merchants.length" class="empty-tip" style="height: 260px">暂无数据</div>
        <v-chart
          v-else
          class="chart clickable-chart"
          :option="merchantOption"
          autoresize
          @click="onMerchantClick"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.page { width: 100%; }
.daifu-strip {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  margin-bottom: 18px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  cursor: pointer;
  font-size: 13px;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.daifu-strip:hover { border-color: var(--border-strong); background: var(--bg-muted); }
.ds-icon { font-size: 15px; }
.ds-text { color: var(--fg); }
.ds-text b { font-weight: 600; }
.ds-hint { color: var(--fg-muted); font-size: 12px; }
.ds-link { margin-left: auto; color: var(--accent); font-size: 12.5px; white-space: nowrap; }
.two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
@media (max-width: 940px) {
  .two-col { grid-template-columns: 1fr; }
}
.two-col .panel { margin-bottom: 16px; }
.chart { height: 300px; width: 100%; }
.chart.tall { height: 320px; }
.back-link {
  color: var(--accent);
  cursor: pointer;
  margin-left: 6px;
  font-weight: 500;
}
.back-link:hover { text-decoration: underline; }

/* 类目环 + 列表 */
.cat-split {
  display: grid;
  grid-template-columns: 200px 1fr;
  gap: 16px;
  align-items: center;
}
@media (max-width: 560px) {
  .cat-split { grid-template-columns: 1fr; }
}
.donut-wrap { position: relative; height: 200px; }
.donut { height: 200px; width: 100%; }
.donut-center {
  position: absolute; inset: 0;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  pointer-events: none;
}
.dc-label { font-size: 12px; color: var(--fg-muted); }
.dc-value { font-size: 18px; font-weight: 650; letter-spacing: -0.02em; }
.cat-list { display: flex; flex-direction: column; gap: 3px; max-height: 240px; overflow-y: auto; }
.cat-row {
  display: grid;
  grid-template-columns: 10px minmax(64px, 128px) 1fr auto auto;
  align-items: center;
  gap: 10px;
  padding: 5px 6px;
  border-radius: var(--radius-sm);
  font-size: 13px;
}
.cat-row.clickable { cursor: pointer; }
.cat-row.clickable:hover { background: var(--bg-muted); }
.dot { width: 8px; height: 8px; border-radius: 3px; }
.cat-name {
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  color: var(--fg);
}
.drill-hint { color: var(--fg-muted); margin-left: 2px; }
.jump-hint { color: var(--accent); margin-left: 2px; opacity: 0; transition: opacity 0.12s; }
.cat-row.clickable:hover .jump-hint { opacity: 1; }
.clickable-chart { cursor: pointer; }
.cat-bar-track {
  height: 6px; background: var(--bg-muted);
  border-radius: 4px; overflow: hidden;
}
.cat-bar { display: block; height: 100%; border-radius: 4px; }
.cat-val { color: var(--fg); font-weight: 500; text-align: right; min-width: 78px; }
.cat-pct { color: var(--fg-muted); font-size: 12px; width: 34px; text-align: right; }
.pos { color: var(--pos); }
.neg { color: var(--neg); }
</style>
