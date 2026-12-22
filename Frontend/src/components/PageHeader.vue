<script setup lang="ts">
import { RouterLink } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'

defineProps<{
  title: string
  eyebrow?: string
  description?: string
  backTo?: string
  backLabel?: string
}>()
</script>

<template>
  <header class="page-heading">
    <div>
      <RouterLink v-if="backTo" :to="backTo" class="back-link">
        <AppIcon name="arrow-left" :size="15" />
        {{ backLabel || '返回' }}
      </RouterLink>
      <span v-if="eyebrow" class="eyebrow">{{ eyebrow }}</span>
      <h1>{{ title }}</h1>
      <p v-if="description">{{ description }}</p>
    </div>
    <div v-if="$slots.actions" class="page-heading__action">
      <slot name="actions" />
    </div>
  </header>
</template>
