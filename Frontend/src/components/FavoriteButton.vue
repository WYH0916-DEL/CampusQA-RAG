<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  cancelFavorite,
  createFavorite,
  createIdempotencyKey,
  listFavorites,
  type FavoriteTargetType,
  type FavoriteViewRecord,
} from '@/api/favorites'
import { ApiError } from '@/api/http'
import AppIcon from '@/components/AppIcon.vue'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const props = withDefaults(
  defineProps<{
    targetType: FavoriteTargetType
    targetId: string
    favoriteId?: string
    initiallySaved?: boolean
  }>(),
  { favoriteId: undefined, initiallySaved: false },
)

const emit = defineEmits<{
  saved: [item: FavoriteViewRecord]
  removed: [favoriteId: string]
}>()

const auth = useAuthStore()
const pending = ref(false)
const currentFavoriteId = ref<string | undefined>(props.favoriteId)
const saved = ref(Boolean(props.favoriteId) || props.initiallySaved)
/** 同一次收藏意图在网络/5xx 失败后的重试沿用同一 UUID，避免重复建行；成功或 4xx 后重置。 */
let addIdempotencyKey: string | null = null

watch(
  () => [props.favoriteId, props.initiallySaved, props.targetType, props.targetId],
  () => {
    currentFavoriteId.value = props.favoriteId
    saved.value = Boolean(props.favoriteId) || props.initiallySaved
    addIdempotencyKey = null
  },
)

const isPressed = computed(() => saved.value)
const label = computed(() => {
  if (pending.value) return '处理中…'
  return saved.value ? '已收藏' : '收藏'
})

async function findOwnFavoriteId(): Promise<string | undefined> {
  if (currentFavoriteId.value) return currentFavoriteId.value
  if (!saved.value) return undefined
  const pageSize = 100
  let page = 1
  for (;;) {
    const result = await listFavorites({ targetType: props.targetType, page, pageSize })
    const found = result.items.find((item) => item.targetId === props.targetId)
    if (found) {
      currentFavoriteId.value = found.id
      return found.id
    }
    if (result.items.length === 0 || page * pageSize >= result.total) break
    page += 1
  }
  return undefined
}

async function handleAdd(): Promise<void> {
  const key = addIdempotencyKey ?? createIdempotencyKey()
  addIdempotencyKey = key
  try {
    const item = await createFavorite(props.targetType, props.targetId, key)
    addIdempotencyKey = null
    currentFavoriteId.value = item.id
    saved.value = true
    ElMessage.success('已加入收藏')
    emit('saved', item)
  } catch (error) {
    // 4xx 业务拒绝后更换下一次用户点击的键；网络/5xx 保留键供安全重试。
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
      addIdempotencyKey = null
    }
    if (error instanceof ApiError && error.code === 'MESSAGE_NOT_READY') {
      ElMessage.warning('该回答尚未生成完成，暂不能收藏')
    } else if (error instanceof ApiError && error.status === 404) {
      ElMessage.warning('目标内容已不存在或不可查看，无法收藏')
    } else {
      notifyApiError(error, '收藏')
    }
  }
}

async function handleRemove(): Promise<void> {
  try {
    const favoriteId = await findOwnFavoriteId()
    if (!favoriteId) {
      saved.value = false
      ElMessage.info('该收藏此前已取消，已同步状态')
      return
    }
    await cancelFavorite(favoriteId)
    currentFavoriteId.value = undefined
    saved.value = false
    ElMessage.success('已取消收藏')
    emit('removed', favoriteId)
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      currentFavoriteId.value = undefined
      saved.value = false
      ElMessage.info('该收藏此前已取消，已同步状态')
      return
    }
    notifyApiError(error, '取消收藏')
  }
}

async function toggle(): Promise<void> {
  if (pending.value || !props.targetId) return
  if (auth.isPreview) {
    saved.value = !saved.value
    ElMessage.success(saved.value ? '已在本地预览中收藏' : '已取消本地预览收藏')
    return
  }
  pending.value = true
  try {
    if (saved.value) await handleRemove()
    else await handleAdd()
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <button
    type="button"
    class="btn btn-sm favorite-btn"
    :class="isPressed ? 'btn-soft favorite-btn--saved' : 'btn-ghost'"
    :disabled="pending || !targetId"
    :aria-pressed="isPressed"
    :aria-label="isPressed ? '取消收藏' : '添加收藏'"
    @click.stop="toggle"
  >
    <AppIcon name="bookmark" :size="15" />
    <span>{{ label }}</span>
  </button>
</template>

<style scoped>
.favorite-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
}

.favorite-btn--saved {
  color: var(--forest);
  font-weight: 600;
}
</style>
