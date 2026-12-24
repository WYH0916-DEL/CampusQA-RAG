<script setup lang="ts">
import AppIcon from '@/components/AppIcon.vue'

withDefaults(
  defineProps<{
    title: string
    description?: string
    icon?: string
    actionLabel?: string
  }>(),
  { description: '', icon: 'info', actionLabel: '' },
)

const emit = defineEmits<{ action: [] }>()
</script>

<template>
  <section class="empty-state" role="status">
    <span class="empty-state__icon"><AppIcon :name="icon" :size="22" /></span>
    <h3>{{ title }}</h3>
    <p v-if="description">{{ description }}</p>
    <button v-if="actionLabel" type="button" class="btn btn-ghost btn-sm" @click="emit('action')">
      {{ actionLabel }}
    </button>
  </section>
</template>

<style scoped>
.empty-state {
  display: grid;
  justify-items: center;
  gap: 0.4rem;
  padding: 1.4rem 1rem;
  border: 1px dashed var(--line);
  border-radius: var(--r-md);
  color: var(--ink-soft);
  text-align: center;
}

.empty-state__icon {
  display: grid;
  place-items: center;
  width: 2.4rem;
  height: 2.4rem;
  border-radius: 50%;
  color: var(--muted);
  background: var(--forest-soft, #eef5ef);
}

.empty-state h3 {
  margin: 0.15rem 0 0;
  font-size: 0.9rem;
}

.empty-state p {
  max-width: 30rem;
  margin: 0;
  font-size: 0.78rem;
  line-height: 1.65;
}

.empty-state .btn {
  margin-top: 0.35rem;
}
</style>
