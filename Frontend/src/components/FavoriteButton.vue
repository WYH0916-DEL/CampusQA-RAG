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
/** 单调递增操作代次：切换目标或发起新操作时递增，晚到的旧请求凭代次识别并丢弃，绝不污染当前目标。 */
let operationSeq = 0

interface OperationSnapshot {
  targetType: FavoriteTargetType
  targetId: string
  knownFavoriteId: string | undefined
  initiallySaved: boolean
}

watch(
  () => [props.favoriteId, props.initiallySaved, props.targetType, props.targetId],
  () => {
    operationSeq += 1
    currentFavoriteId.value = props.favoriteId
    saved.value = Boolean(props.favoriteId) || props.initiallySaved
    addIdempotencyKey = null
    pending.value = false
  },
)

const isPressed = computed(() => saved.value)
const label = computed(() => {
  if (pending.value) return '处理中…'
  return saved.value ? '已收藏' : '收藏'
})

function isOperationCurrent(seq: number, snap: OperationSnapshot): boolean {
  return seq === operationSeq && props.targetType === snap.targetType && props.targetId === snap.targetId
}

async function findOwnFavoriteId(
  seq: number,
  snap: OperationSnapshot,
): Promise<string | undefined> {
  if (snap.knownFavoriteId) return snap.knownFavoriteId
  if (!snap.initiallySaved) return undefined
  const pageSize = 100
  let page = 1
  for (;;) {
    // 查找只使用发起操作时的目标快照；每次 await 后先校验仍属当前目标，过期立即中止后续分页
    const result = await listFavorites({ targetType: snap.targetType, targetIds: [snap.targetId], page, pageSize })
    if (!isOperationCurrent(seq, snap)) return undefined
    const found = result.items.find((item) => item.targetId === snap.targetId)
    if (found) return found.id
    if (result.items.length === 0 || page * pageSize >= result.total) break
    page += 1
  }
  return undefined
}

async function handleAdd(seq: number, snap: OperationSnapshot): Promise<void> {
  const key = addIdempotencyKey ?? createIdempotencyKey()
  addIdempotencyKey = key
  try {
    const item = await createFavorite(snap.targetType, snap.targetId, key)
    if (!isOperationCurrent(seq, snap)) return
    addIdempotencyKey = null
    currentFavoriteId.value = item.id
    saved.value = true
    ElMessage.success('已加入收藏')
    emit('saved', item)
  } catch (error) {
    if (!isOperationCurrent(seq, snap)) return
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

async function handleRemove(seq: number, snap: OperationSnapshot): Promise<void> {
  try {
    const favoriteId = await findOwnFavoriteId(seq, snap)
    if (!isOperationCurrent(seq, snap)) return
    if (!favoriteId) {
      currentFavoriteId.value = undefined
      saved.value = false
      ElMessage.info('该收藏此前已取消，已同步状态')
      return
    }
    await cancelFavorite(favoriteId)
    if (!isOperationCurrent(seq, snap)) return
    currentFavoriteId.value = undefined
    saved.value = false
    ElMessage.success('已取消收藏')
    emit('removed', favoriteId)
  } catch (error) {
    if (!isOperationCurrent(seq, snap)) return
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
  const seq = ++operationSeq
  const snap: OperationSnapshot = {
    targetType: props.targetType,
    targetId: props.targetId,
    knownFavoriteId: currentFavoriteId.value,
    initiallySaved: saved.value,
  }
  if (auth.isPreview) {
    saved.value = !saved.value
    ElMessage.success(saved.value ? '已在本地预览中收藏' : '已取消本地预览收藏')
    return
  }
  pending.value = true
  try {
    if (saved.value) await handleRemove(seq, snap)
    else await handleAdd(seq, snap)
  } finally {
    if (seq === operationSeq) pending.value = false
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
