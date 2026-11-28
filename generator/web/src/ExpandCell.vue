<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({ text: { type: String, default: '' } })
const expanded = ref(false)
const overflows = ref(false)
const textRef = ref(null)
let ro = null

function checkOverflow() {
  const el = textRef.value
  if (!el) return
  if (expanded.value) return
  overflows.value = el.scrollWidth > el.clientWidth + 1
}

function toggle() {
  expanded.value = !expanded.value
  if (!expanded.value) nextTick(checkOverflow)
}

onMounted(() => {
  nextTick(checkOverflow)
  if (typeof ResizeObserver !== 'undefined' && textRef.value) {
    ro = new ResizeObserver(() => checkOverflow())
    ro.observe(textRef.value)
  }
})

watch(() => props.text, () => {
  expanded.value = false
  nextTick(checkOverflow)
})

onBeforeUnmount(() => { ro?.disconnect() })
</script>

<template>
  <div class="cell-expand-wrap" :class="{ 'is-expanded': expanded }">
    <span ref="textRef" class="cell-expand-text" :title="text || '-'">{{ text || '-' }}</span>
    <a v-if="overflows || expanded" class="cell-expand-btn" @click="toggle">{{ expanded ? '收起' : '展开' }}</a>
  </div>
</template>
