<script setup lang="ts">
withDefaults(
  defineProps<{
    rows?: number
    label?: string
  }>(),
  { rows: 5, label: '正在载入…' },
)
</script>

<template>
  <div class="loading-state" role="status" aria-live="polite" :aria-label="label">
    <div class="table-skeleton" aria-hidden="true">
      <div class="skeleton" />
      <div v-for="row in rows" :key="row" class="skeleton" :style="{ width: `${92 - row * 4}%` }" />
    </div>
    <span class="sr-only">{{ label }}</span>
  </div>
</template>

<style scoped>
.loading-state {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}
</style>
