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
        <path fill="currentColor" d="M1 12 39 5 14 20Z" />
        <path fill="#132965" d="M14 20 39 5 15 32Z" />
        <path fill="#3978ff" d="M17 22 39 5 31 31Z" />
        <path fill="#ff683c" d="M29 30 33 25 31 31Z" />
      </svg>
    </span>
    <span v-if="!compact" class="brand__text">
      <strong>CampusQA</strong>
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
  width: 2.2rem;
  height: 2.2rem;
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

.brand--compact .brand__mark {
  width: 2.35rem;
  height: 2.35rem;
}

.brand--inverted .brand__text strong {
  color: #fff;
}
</style>
