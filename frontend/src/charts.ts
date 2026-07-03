// 图表共享配置：配色、字体、tooltip、坐标轴——统一 Vercel 克制观感。

export const PALETTE = [
  '#0070f3', '#7c3aed', '#06b6d4', '#f5a623', '#e5484d',
  '#16a34a', '#db2777', '#0891b2', '#65a30d', '#9333ea',
]

export const POS = '#3f8f5f'
export const NEG = '#c05a53'
export const INK = '#171717'
export const MUTED = '#8f8f8f'
export const GRID = '#eaeaea'

const FONT =
  "'Geist', -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', sans-serif"

export const AXIS_TEXT = { color: MUTED, fontSize: 11, fontFamily: FONT }

export function money(n: number, digits = 0): string {
  return n.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

/** 紧凑金额：万 / 亿，用于坐标轴刻度 */
export function compactMoney(n: number): string {
  const abs = Math.abs(n)
  if (abs >= 1e8) return (n / 1e8).toFixed(1).replace(/\.0$/, '') + '亿'
  if (abs >= 1e4) return (n / 1e4).toFixed(1).replace(/\.0$/, '') + '万'
  return String(Math.round(n))
}

export const baseTooltip = {
  backgroundColor: 'rgba(23,23,23,0.92)',
  borderWidth: 0,
  padding: [8, 12],
  textStyle: { color: '#fff', fontSize: 12, fontFamily: FONT },
  extraCssText: 'border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,0.18);',
}
