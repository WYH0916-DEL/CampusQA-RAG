<script setup lang="ts">
import AppIcon from '@/components/AppIcon.vue'

defineProps<{
  message: string
  requestId?: string | null
  code?: string | null
}>()

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <div class="error-state" role="alert">
    <span class="error-state__icon"><AppIcon name="alert-circle" :size="26" /></span>
    <div>
      <h3>暂时无法取得数据</h3>
      <p>{{ message }}</p>
      <p v-if="requestId" class="error-state__meta mono">requestId: {{ requestId }}</p>
      <p v-else-if="code" class="error-state__meta mono">code: {{ code }}</p>
    </div>
    <button type="button" class="btn btn-ghost btn-sm" @click="emit('retry')">
      <AppIcon name="refresh" :size="15" />
      重新载入
    </button>
  </div>
</template>

<style scoped>
.error-state {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 0.85rem;
  padding: 1.25rem;
  border: 1px solid #ebc8be;
  border-radius: var(--r-md);
  background: #fcf2ee;
}

.error-state__icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 2.9rem;
  height: 2.9rem;
  border-radius: 50%;
  color: var(--danger);
  background: var(--danger-soft);
}

.error-state h3 {
  font-size: 1rem;
}

.error-state p {
  max-width: 42rem;
  margin-top: 0.2rem;
  color: #6f4337;
  font-size: 0.84rem;
}

.error-state__meta {
  color: var(--muted) !important;
  font-size: 0.72rem !important;
}

.error-state > .btn {
  margin-left: auto;
}
</style>
