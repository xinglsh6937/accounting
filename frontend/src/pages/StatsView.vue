<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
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

use([
  LineChart,
  BarChart,
  PieChart,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
  CanvasRenderer,
])

interface MonthlyItem {
  year: number
  month: number
  label: string
  income: number
  expense: number
  net: number
}

interface CategoryItem {
  category_id: number | null
  name: string
  value: number
}

const monthRange = ref(12)
const monthlyData = ref<MonthlyItem[]>([])
const catType = ref<'expense' | 'income'>('expense')
const catYear = ref<number | null>(null)
const catMonth = ref<number | null>(null)
const categories = ref<CategoryItem[]>([])

const fmt = (n: number) =>
  n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

// 当前年月选项（过去 24 个月）
const monthOptions = computed(() => {
  const today = new Date()
  const opts = []
  for (let i = 0; i < 24; i++) {
    const d = new Date(today.getFullYear(), today.getMonth() - i, 1)
    opts.push({
      label: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`,
      year: d.getFullYear(),
      month: d.getMonth() + 1,
    })
  }
  return opts
})

const selectedMonthLabel = ref<string>('')

async function loadMonthly() {
  const { data } = await api.get(`/api/stats/monthly?months=${monthRange.value}`)
  monthlyData.value = data
}

async function loadCategories() {
  let url = `/api/stats/categories?type=${catType.value}`
  if (catYear.value && catMonth.value) {
    url += `&year=${catYear.value}&month=${catMonth.value}`
  }
  const { data } = await api.get(url)
  categories.value = data
}

watch(monthRange, loadMonthly)
watch([catType, selectedMonthLabel], () => {
  const opt = monthOptions.value.find((o) => o.label === selectedMonthLabel.value)
  catYear.value = opt?.year ?? null
  catMonth.value = opt?.month ?? null
  loadCategories()
})

onMounted(() => {
  loadMonthly()
  loadCategories()
})

const lineOption = computed(() => ({
  tooltip: {
    trigger: 'axis',
    formatter: (params: any[]) =>
      params
        .map((p: any) => `${p.marker}${p.seriesName}: ¥${fmt(p.value)}`)
        .join('<br/>'),
  },
  legend: { data: ['收入', '支出', '结余'], top: 0 },
  grid: { left: '3%', right: '3%', bottom: '3%', containLabel: true },
  xAxis: {
    type: 'category',
    data: monthlyData.value.map((d) => d.label),
    axisLabel: { rotate: 30, fontSize: 11 },
  },
  yAxis: { type: 'value', axisLabel: { formatter: (v: number) => `¥${v}` } },
  series: [
    {
      name: '收入',
      type: 'bar',
      data: monthlyData.value.map((d) => d.income),
      itemStyle: { color: '#18a058' },
    },
    {
      name: '支出',
      type: 'bar',
      data: monthlyData.value.map((d) => d.expense),
      itemStyle: { color: '#d03050' },
    },
    {
      name: '结余',
      type: 'line',
      data: monthlyData.value.map((d) => d.net),
      lineStyle: { width: 2 },
      itemStyle: { color: '#409eff' },
      smooth: true,
    },
  ],
}))

const pieOption = computed(() => ({
  tooltip: { trigger: 'item', formatter: '{b}: ¥{c} ({d}%)' },
  legend: { type: 'scroll', bottom: 0 },
  series: [
    {
      type: 'pie',
      radius: ['35%', '60%'],
      center: ['50%', '46%'],
      itemStyle: { borderRadius: 4 },
      label: { show: false },
      emphasis: { label: { show: true } },
      data: categories.value.map((c) => ({ name: c.name, value: c.value })),
    },
  ],
}))
</script>

<template>
  <div class="page">
    <h2>统计</h2>

    <!-- 月度趋势 -->
    <el-card shadow="never" class="chart-card">
      <template #header>
        <div class="card-header">
          <span>月度收支趋势</span>
          <el-radio-group v-model="monthRange" size="small">
            <el-radio-button :value="6">近 6 月</el-radio-button>
            <el-radio-button :value="12">近 12 月</el-radio-button>
            <el-radio-button :value="24">近 24 月</el-radio-button>
          </el-radio-group>
        </div>
      </template>
      <div v-if="monthlyData.length === 0" class="empty-tip">暂无数据</div>
      <v-chart v-else class="bar-chart" :option="lineOption" autoresize />
    </el-card>

    <!-- 类目分布 -->
    <el-card shadow="never" class="chart-card">
      <template #header>
        <div class="card-header">
          <span>类目分布</span>
          <div class="cat-filters">
            <el-radio-group v-model="catType" size="small">
              <el-radio-button value="expense">支出</el-radio-button>
              <el-radio-button value="income">收入</el-radio-button>
            </el-radio-group>
            <el-select
              v-model="selectedMonthLabel"
              placeholder="所有月份"
              size="small"
              clearable
              style="width: 130px"
            >
              <el-option
                v-for="opt in monthOptions"
                :key="opt.label"
                :label="opt.label"
                :value="opt.label"
              />
            </el-select>
          </div>
        </div>
      </template>
      <div v-if="categories.length === 0" class="empty-tip">暂无数据</div>
      <v-chart v-else class="pie-chart" :option="pieOption" autoresize />
    </el-card>
  </div>
</template>

<style scoped>
.page {
  max-width: 1100px;
  margin: 0 auto;
}
.chart-card {
  margin-bottom: 16px;
}
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.cat-filters {
  display: flex;
  gap: 8px;
  align-items: center;
}
.bar-chart {
  height: 340px;
  width: 100%;
}
.pie-chart {
  height: 360px;
  width: 100%;
}
.empty-tip {
  height: 280px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--el-text-color-placeholder);
}
</style>
