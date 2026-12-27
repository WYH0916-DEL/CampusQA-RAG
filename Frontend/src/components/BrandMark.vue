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
        <rect width="40" height="40" rx="11" fill="currentColor" />
        <path
          d="M7.5 12.5q6-2 12.5 2.5 6.5-4.5 12.5-2.5V28Q26 26 20 30.5 14 26 7.5 28zM20 15v15.5"
          fill="none"
          stroke="white"
          stroke-width="2.5"
          stroke-linejoin="round"
        />
        <circle cx="27.5" cy="7" r="3" fill="#ffbb68" />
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
  gap: 0.62rem;
  color: var(--forest);
}

.brand__mark {
  flex: none;
  width: 2.45rem;
  height: 2.45rem;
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
  font-size: 1.18rem;
  font-weight: 700;
  letter-spacing: -0.03em;
}

.brand__text small {
  margin-top: 0.18rem;
  color: var(--muted);
  font-size: 0.64rem;
  font-weight: 500;
  letter-spacing: 0.06em;
}

.brand--compact .brand__mark {
  width: 2.35rem;
  height: 2.35rem;
}

.brand--inverted .brand__text strong {
  color: #fff;
}

.brand--inverted .brand__text small {
  color: #cbd5e1;
}
</style>
