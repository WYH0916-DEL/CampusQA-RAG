<script setup lang="ts">
import { useListContext } from '@/stores/listContext'
import { computed, ref, toRefs, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { cancelFavorite, listFavorites, type FavoritePageResult } from '@/api/favorites'
import { ApiError } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_FAVORITES } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { FavoriteItem } from '@/types/domain'
import { notifyApiError } from '@/utils/feedback'

const PAGE_SIZE = 20
const auth = useAuthStore()
const items = ref<FavoriteItem[]>([])
const total = ref(0)
const { page: currentPage, keyword, appliedKeyword, typeFilter } = toRefs(useListContext().favorites)
const removedPreview = new Set<string>()
const removingId = ref<string | null>(null)

const { state, data, reload } = useApiData<FavoritePageResult>(async () => {
  const targetType =
    typeFilter.value === 'all' ? undefined : typeFilter.value === 'qa' ? 'message' : 'document'
  if (auth.isPreview) {
    const matched = PREVIEW_FAVORITES.filter(
      (item) => !removedPreview.has(item.id) && (typeFilter.value === 'all' || item.type === typeFilter.value)
        && `${item.title} ${item.excerpt}`.toLowerCase().includes(appliedKeyword.value.toLowerCase()),
    ).map((item) => ({ ...item, targetId: item.documentId ?? '' }))
    const start = (currentPage.value - 1) * PAGE_SIZE
    return {
      items: matched.slice(start, start + PAGE_SIZE),
      page: currentPage.value,
      pageSize: PAGE_SIZE,
      total: matched.length,
    }
  }
  return listFavorites({ targetType, keyword: appliedKeyword.value, page: currentPage.value, pageSize: PAGE_SIZE })
})

watch(
  data,
  (value) => {
    items.value = value?.items ?? []
    total.value = value?.total ?? 0
    if (value && currentPage.value > totalPages.value) currentPage.value = totalPages.value
  },
  { immediate: true },
)

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)))

watch([currentPage, typeFilter, appliedKeyword, () => auth.user?.id], () => {
  void reload()
})

function setTypeFilter(value: 'all' | 'qa' | 'document'): void {
  if (typeFilter.value === value) return
  typeFilter.value = value
  currentPage.value = 1
}

function search() {
  appliedKeyword.value = keyword.value.trim()
  currentPage.value = 1
}

function reset() {
  keyword.value = ''
  typeFilter.value = 'all'
  search()
}

function targetRoute(item: FavoriteItem): string {
  if (!item.valid) return '#'
  if (item.type === 'document') return item.documentId ? `/kb/${item.documentId}` : '/kb'
  return item.sessionId ? `/chat/${item.sessionId}` : '/chat'
}

async function remove(item: FavoriteItem): Promise<void> {
  if (removingId.value) return
  removingId.value = item.id
  if (auth.isPreview) {
    removedPreview.add(item.id)
    await reload()
    ElMessage.success('已在本地预览中取消收藏')
    removingId.value = null
    return
  }
  try {
    await cancelFavorite(item.id)
    await reload()
    ElMessage.success('已取消收藏')
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      await reload()
      ElMessage.info('该收藏已不存在，列表已刷新')
      return
    }
    notifyApiError(error, '取消收藏')
  } finally {
    removingId.value = null
  }
}
</script>

<template>
  <div class="favorites-page">
    <PageHeader title="我的收藏">
      <template #actions>
        <RouterLink to="/kb" class="btn btn-soft">
          <AppIcon name="book" :size="17" />
          浏览知识库
        </RouterLink>
      </template>
    </PageHeader>

    <div class="favorites-toolbar panel">
      <form class="search-box" role="search" @submit.prevent="search">
        <AppIcon name="search" :size="18" class="search-box__icon" />
        <input
          v-model="keyword"
          class="input"
          type="search"
          placeholder="搜索问题、回答或文档标题"
          aria-label="搜索收藏"
          maxlength="80"
          @input="!keyword && appliedKeyword && search()"
        />
        <button class="btn btn-primary btn-sm" type="submit">搜索</button>
      </form>
      <div class="segmented" role="tablist" aria-label="收藏类型">
        <button
          v-for="option in [
            { id: 'all', label: '全部' },
            { id: 'qa', label: '问答' },
            { id: 'document', label: '文档' },
          ]"
          :key="option.id"
          type="button"
          role="tab"
          class="segmented__item"
          :class="{ 'is-active': typeFilter === option.id }"
          :aria-selected="typeFilter === option.id"
          @click="setTypeFilter(option.id as 'all' | 'qa' | 'document')"
        >
          {{ option.label }}
        </button>
      </div>
      <span v-if="!state.loading && !state.error" class="result-count" aria-live="polite">共 {{ total }} 条收藏</span>
    </div>

    <ApiState
      :state="state"
      :api-ids="['API-016']"
      :hint="'暂时打不开收藏夹，请稍后重试。'"
      @retry="reload"
    >
      <div v-if="items.length" class="favorite-grid">
        <article
          v-for="item in items"
          :key="item.id"
          class="favorite-card panel"
          :class="{ 'is-invalid': !item.valid }"
        >
          <div class="favorite-card__top">
            <span class="favorite-type" :class="`favorite-type--${item.type}`">
              <AppIcon :name="item.type === 'qa' ? 'chat' : 'book'" :size="15" />
              {{ item.type === 'qa' ? '问答收藏' : '文档收藏' }}
            </span>
            <StatusChip v-if="!item.valid" label="暂不可用" tone="warn" />
          </div>
          <h2>{{ item.title }}</h2>
          <p v-if="item.excerpt">{{ item.excerpt }}</p>
          <div v-if="!item.valid && item.invalidReason" class="invalid-reason">
            <AppIcon name="alert-triangle" :size="14" />
            {{ item.invalidReason }}
          </div>
          <footer class="favorite-card__footer">
            <span class="saved-at"
              ><AppIcon name="clock" :size="13" /> 收藏于 {{ item.savedAt }}</span
            >
            <div class="favorite-actions">
              <RouterLink v-if="item.valid" :to="targetRoute(item)" class="btn btn-ghost btn-sm">
                {{ item.type === 'qa' ? '查看会话' : '打开文档' }}
                <AppIcon name="arrow-right" :size="14" />
              </RouterLink>
              <button
                type="button"
                class="btn btn-ghost btn-sm bookmark-remove"
                :disabled="!!removingId"
                @click="remove(item)"
              >
                <AppIcon name="bookmark" :size="14" />
                {{ removingId === item.id ? '处理中…' : '取消收藏' }}
              </button>
            </div>
          </footer>
        </article>
      </div>

      <div v-else-if="appliedKeyword || typeFilter !== 'all'" class="empty-block">
        <span class="empty-block__icon"><AppIcon name="search" :size="23" /></span>
        <h3>没找到符合条件的收藏</h3>
        <p>换个关键词，或查看全部收藏。</p>
        <button type="button" class="btn btn-soft btn-sm" @click="reset">
          清除筛选
        </button>
      </div>

      <div v-else class="empty-block">
        <span class="empty-block__icon"><AppIcon name="bookmark" :size="23" /></span>
        <h3>把有用的内容留在这里</h3>
        <p>在回答或文档页面点击收藏，下次就能快速找到。</p>
        <RouterLink to="/kb" class="btn btn-primary btn-sm">去知识库看看</RouterLink>
      </div>

      <div v-if="total > PAGE_SIZE" class="pagination-bar" aria-label="收藏分页">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          data-testid="fav-prev-page"
          :disabled="currentPage <= 1 || state.loading"
          @click="currentPage -= 1"
        >
          上一页
        </button>
        <span class="pagination-info"
          >第 {{ currentPage }} / {{ totalPages }} 页 · 共 {{ total }} 条</span
        >
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          data-testid="fav-next-page"
          :disabled="currentPage >= totalPages || state.loading"
          @click="currentPage += 1"
        >
          下一页
        </button>
      </div>
    </ApiState>
  </div>
</template>

<style scoped>
.favorites-page {
  animation: rise-in 0.35s ease both;
}

.favorites-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.8rem;
  padding: 0.8rem;
  margin-bottom: 1rem;
}

.search-box {
  display: flex;
  gap: 0.5rem;
  align-items: center;
  min-width: 0;
  position: relative;
  flex: 1 1 16rem;
  max-width: 28rem;
}

.search-box__icon {
  position: absolute;
  top: 50%;
  left: 0.78rem;
  z-index: 1;
  color: var(--muted);
  transform: translateY(-50%);
  pointer-events: none;
}

.search-box .input {
  flex: 1 1 0;
  min-width: 0;
  padding-left: 2.35rem;
  background: var(--surface-soft);
}

.search-box button {
  flex: none;
  white-space: nowrap;
  min-height: 2.5rem;
}

.segmented {
  display: inline-flex;
  gap: 0.12rem;
  padding: 0.22rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-soft);
}

.segmented__item {
  padding: 0.4rem 0.75rem;
  border-radius: 7px;
  color: var(--muted);
  font-size: 0.78rem;
  font-weight: 600;
}

.segmented__item.is-active {
  color: var(--forest);
  background: var(--surface);
  box-shadow: 0 1px 5px rgb(38 49 39 / 9%);
}

.result-count {
  margin-left: auto;
  color: var(--muted);
  font-size: 0.75rem;
}

.favorite-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.8rem;
}

.favorite-card {
  display: flex;
  flex-direction: column;
  padding: 1.15rem;
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease,
    transform 0.16s ease;
}

.favorite-card:hover {
  border-color: var(--line-strong);
  box-shadow: var(--shadow-md);
  transform: translateY(-2px);
}

.favorite-card.is-invalid {
  background: var(--warn-soft);
}

.favorite-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.favorite-type {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--muted);
  font-size: 0.69rem;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.favorite-type--qa {
  color: var(--forest);
}

.favorite-type--document {
  color: var(--accent);
}

.favorite-card h2 {
  margin: 0.7rem 0 0.4rem;
  font-size: 1.04rem;
  line-height: 1.55;
}

.favorite-card p {
  flex: 1;
  margin: 0;
  color: var(--ink-soft);
  font-size: 0.82rem;
  line-height: 1.75;
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.invalid-reason {
  display: flex;
  align-items: flex-start;
  gap: 0.35rem;
  margin-top: 0.7rem;
  padding: 0.45rem 0.55rem;
  border-radius: 8px;
  color: #8d5e26;
  background: #fbefdb;
  font-size: 0.7rem;
  line-height: 1.55;
}

.invalid-reason :deep(svg) {
  flex: none;
  margin-top: 0.08rem;
}

.favorite-card__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.95rem;
  padding-top: 0.72rem;
  border-top: 1px solid var(--line);
}

.saved-at {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.favorite-actions {
  display: flex;
  align-items: center;
  gap: 0.1rem;
}

.bookmark-remove {
  color: var(--muted);
}

.pagination-bar {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 0.8rem;
  margin-top: 1.1rem;
}

.pagination-info {
  color: var(--muted);
  font-size: 0.78rem;
}

@media (max-width: 760px) {
  .favorite-grid {
    grid-template-columns: 1fr;
  }

  .result-count {
    width: 100%;
    margin-left: 0;
  }
}
</style>
