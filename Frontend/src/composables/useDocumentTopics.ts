import { onMounted, ref } from 'vue'
import { fetchTopics } from '@/api/knowledge'
import { TOPICS } from '@/data/fixtures'

export function useDocumentTopics(preview: boolean) {
  const topics = ref<Array<{ id: string; name: string }>>([])
  const topicError = ref('')
  const topicLoading = ref(false)
  async function loadTopics() {
    if (topicLoading.value) return
    topicLoading.value = true
    topicError.value = ''
    try {
      const options = preview ? TOPICS : await fetchTopics()
      const seen = new Set<string>()
      topics.value = options.filter(({ id, name }) => {
        if (!name.trim() || seen.has(id)) return false
        seen.add(id)
        return true
      })
      if (!topics.value.length) topicError.value = '暂无可用主题，请先启用主题。'
    } catch {
      topicError.value = '加载主题失败。'
    } finally {
      topicLoading.value = false
    }
  }
  onMounted(loadTopics)
  const topicLabel = (id: string) => topics.value.find(item => item.id === id)?.name
  return { topics, topicLabel, topicLoading, topicError, loadTopics }
}
