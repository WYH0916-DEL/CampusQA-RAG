import { defineStore } from 'pinia'
import { reactive, watch } from 'vue'
import { useAuthStore } from './auth'

function initialLists() {
  return {
    history: { page: 1, keyword: '', appliedKeyword: '', scope: 'all' as 'all' | 'pinned' | 'unfinished' },
    favorites: { page: 1, keyword: '', appliedKeyword: '', typeFilter: 'all' as 'all' | 'qa' | 'document' },
  }
}

// Keep private searches in memory only, scoped to this signed-in user.
export const useListContext = defineStore('listContext', () => {
  const auth = useAuthStore()
  const lists = reactive(initialLists())
  watch(() => auth.user?.id, () => {
    const fresh = initialLists()
    Object.assign(lists.history, fresh.history)
    Object.assign(lists.favorites, fresh.favorites)
  }, { flush: 'sync' })
  return lists
})
