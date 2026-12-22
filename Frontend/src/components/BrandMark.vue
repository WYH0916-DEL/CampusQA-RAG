<script setup lang="ts">
withDefaults(
  defineProps<{
    compact?: boolean
    inverted?: boolean
  }>(),
  { compact: false, inverted: false },
)
</script>

<template>
  <span class="brand" :class="{ 'brand--compact': compact, 'brand--inverted': inverted }">
    <span class="brand__mark" aria-hidden="true">
      <svg viewBox="0 0 40 40" role="presentation">
        <rect width="40" height="40" rx="13" fill="currentColor" />
        <path d="M27 14.5a10 10 0 1 0 0 11" fill="none" stroke="#d9b36a" stroke-width="2.8" stroke-linecap="round" />
        <path d="M25 20l4 0M27 18l2 2l-2 2" fill="none" stroke="#fffdf8" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
    </span>
    <span v-if="!compact" class="brand__text">
      <strong>CampusQA</strong>
      <small>校园智能咨询</small>
    </span>
  </span>
</template>

<style scoped>
.brand {
  display: inline-flex;
  align-items: center;
  gap: 0.68rem;
  color: var(--forest);
}

.brand__mark {
  flex: none;
  width: 2.65rem;
  height: 2.65rem;
  color: var(--forest);
}

.brand__mark svg {
  width: 100%;
  height: 100%;
}

.brand__text {
  display: flex;
  flex-direction: column;
  line-height: 1.1;
}

.brand__text strong {
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 1.32rem;
  letter-spacing: -0.02em;
}

.brand__text small {
  margin-top: 0.27rem;
  color: var(--muted);
  font-size: 0.66rem;
  font-weight: 600;
  letter-spacing: 0.14em;
}

.brand--compact .brand__mark {
  width: 2.35rem;
  height: 2.35rem;
}

.brand--inverted .brand__text strong {
  color: #fffdf8;
}

.brand--inverted .brand__text small {
  color: #c1d2c7;
}
</style>
