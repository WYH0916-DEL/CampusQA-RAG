<script setup lang="ts">
withDefaults(
  defineProps<{
    label: string
    tone?: 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'gold'
    dot?: boolean
  }>(),
  { tone: 'neutral', dot: true },
)
</script>

<template>
  <span class="chip" :class="`chip--${tone === 'neutral' ? 'muted' : tone}`">
    <span v-if="dot" class="chip-dot" aria-hidden="true" />
    <slot>{{ label }}</slot>
  </span>
</template>
