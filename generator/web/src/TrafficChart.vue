<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

echarts.use([LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const props = defineProps({
  samples: { type: Array, required: true },
  interfaceName: String,
  dark: Boolean,
})
const root = ref(null)
let chart, resizeObserver
const format = value => value >= 1048576 ? `${(value / 1048576).toFixed(1)} MiB/s` : `${(value / 1024).toFixed(1)} KiB/s`

function update() {
  if (!chart) return
  const textColor = props.dark ? '#a9aeb8' : '#86909c'
  const lineColor = props.dark ? '#333335' : '#e5e6eb'
  const splitColor = props.dark ? '#2a2a2c' : '#edf0f4'
  chart.setOption({
    animationDuration: 250,
    backgroundColor: 'transparent',
    color: ['#165dff', '#00b42a'],
    tooltip: {
      trigger: 'axis',
      valueFormatter: format,
      backgroundColor: props.dark ? '#232324' : '#ffffff',
      borderColor: lineColor,
      textStyle: { color: props.dark ? '#f2f3f5' : '#1d2129' },
    },
    legend: { top: 0, data: ['下行', '上行'], textStyle: { color: textColor } },
    grid: { left: 78, right: 24, top: 42, bottom: 34 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: props.samples.map(x => x.time),
      axisLabel: { color: textColor, interval: 9 },
      axisLine: { lineStyle: { color: lineColor } },
    },
    yAxis: {
      type: 'value',
      min: 0,
      axisLabel: { formatter: format, color: textColor },
      splitLine: { lineStyle: { color: splitColor } },
    },
    series: [
      { name: '下行', type: 'line', smooth: true, symbol: 'none', areaStyle: { opacity: 0.1 }, data: props.samples.map(x => x.rx) },
      { name: '上行', type: 'line', smooth: true, symbol: 'none', areaStyle: { opacity: 0.1 }, data: props.samples.map(x => x.tx) },
    ],
  })
}

onMounted(() => {
  chart = echarts.init(root.value)
  resizeObserver = new ResizeObserver(() => chart?.resize())
  resizeObserver.observe(root.value)
  update()
})
watch(() => [props.samples, props.dark], update, { deep: true })
onBeforeUnmount(() => { resizeObserver?.disconnect(); chart?.dispose() })
</script>

<template>
  <div class="panel">
    <div class="section-bar">
      <h2>网络流量 · {{ interfaceName }}</h2>
      <span class="subtle">最近 5 分钟 · 每 5 秒采样</span>
    </div>
    <div ref="root" style="width:100%;height:280px" role="img" aria-label="网络上下行速度折线图" />
  </div>
</template>
