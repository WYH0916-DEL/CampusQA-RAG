<script setup lang="ts">
import { computed, ref } from 'vue'

import { apiGet } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_STATS } from '@/data/adminFixtures'
import { topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'

interface TopicStat {
  topicId: string
  count: number
}

interface OverviewData {
  questions: number
  activeUsers: number
  answerCoverage: number
  answeredRate: number
  satisfaction: number
  avgLatencyMs: number
  lowQualityOpen: number
  topics: TopicStat[]
}

interface TrendPoint {
  label: string
  questions: number
  answered: number
  coverage: number
}

interface SatisfactionData {
  up: number
  down: number
  unrated: number
  rate: number
}

function toDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

const today = new Date()
const weekAgo = new Date(today)
weekAgo.setDate(today.getDate() - 6)
const auth = useAuthStore()
const dateFrom = ref(toDay(weekAgo))
const dateTo = ref(toDay(today))

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

function unwrap(value: unknown): Record<string, unknown> {
  const raw = record(value)
  return raw.data && !Array.isArray(raw.data) ? record(raw.data) : raw
}

function numberValue(value: unknown): number {
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : 0
}

function asRate(value: unknown): number {
  const parsed = numberValue(value)
  return parsed > 1 ? parsed / 100 : parsed
}

function arrayField(value: unknown, keys: string[]): Record<string, unknown>[] {
  if (Array.isArray(value)) return value.map(record)
  const raw = record(value)
  for (const key of [...keys, 'items', 'data', 'records', 'list']) {
    const candidate = raw[key]
    if (Array.isArray(candidate)) return candidate.map(record)
  }
  return []
}

function normalizeOverview(value: unknown): OverviewData {
  const raw = unwrap(value)
  const topics = arrayField(raw.topics ?? raw.topicDistribution, ['topics', 'topicDistribution']).map((item) => ({
    topicId: String(item.topicId ?? item.topic ?? 'other'),
    count: numberValue(item.count ?? item.questions ?? item.value),
  }))
  return {
    questions: numberValue(raw.questions ?? raw.totalQuestions ?? raw.questionCount),
    activeUsers: numberValue(raw.activeUsers ?? raw.activeUserCount),
    answerCoverage: asRate(raw.answerCoverage ?? raw.coverage),
    answeredRate: asRate(raw.answeredRate ?? raw.successRate),
    satisfaction: asRate(raw.satisfaction ?? raw.satisfactionRate),
    avgLatencyMs: numberValue(raw.avgLatencyMs ?? raw.averageLatencyMs),
    lowQualityOpen: numberValue(raw.lowQualityOpen ?? raw.openQualityMarks),
    topics,
  }
}

function normalizeTrend(value: unknown): TrendPoint[] {
  return arrayField(value, ['trends', 'points']).map((item) => ({
    label: String(item.label ?? item.date ?? item.day ?? ''),
    questions: numberValue(item.questions ?? item.questionCount),
    answered: numberValue(item.answered ?? item.successCount),
    coverage: asRate(item.coverage ?? item.answerCoverage),
  }))
}

function normalizeSatisfaction(value: unknown): SatisfactionData {
  const raw = unwrap(value)
  return {
    up: numberValue(raw.up ?? raw.likes ?? raw.upCount),
    down: numberValue(raw.down ?? raw.dislikes ?? raw.downCount),
    unrated: numberValue(raw.unrated ?? raw.noVote ?? raw.unratedCount),
    rate: asRate(raw.rate ?? raw.satisfaction ?? raw.satisfactionRate),
  }
}

function rangeQuery(): string {
  return new URLSearchParams({ from: dateFrom.value, to: dateTo.value }).toString()
}

const overviewResult = useApiData<OverviewData>(async () => {
  if (auth.isPreview) return { ...PREVIEW_STATS.overview, topics: PREVIEW_STATS.topics.map((item) => ({ ...item })) }
  return normalizeOverview(await apiGet<unknown>(`/admin/stats/overview?${rangeQuery()}`))
})

const trendsResult = useApiData<TrendPoint[]>(async () => {
  if (auth.isPreview) return PREVIEW_STATS.trends.map((item) => ({ ...item }))
  return normalizeTrend(await apiGet<unknown>(`/admin/stats/trends?${rangeQuery()}`))
})

const satisfactionResult = useApiData<SatisfactionData>(async () => {
  if (auth.isPreview) return { ...PREVIEW_STATS.satisfaction }
  return normalizeSatisfaction(await apiGet<unknown>(`/admin/stats/satisfaction?${rangeQuery()}`))
})

const overview = computed(() => overviewResult.data.value)
const trendPoints = computed(() => trendsResult.data.value ?? [])
const satisfaction = computed(() => satisfactionResult.data.value)
const maxQuestions = computed(() => Math.max(1, ...trendPoints.value.map((point) => point.questions)))
const topicMax = computed(() => Math.max(1, ...(overview.value?.topics ?? []).map((item) => item.count)))
const topicTotal = computed(() => (overview.value?.topics ?? []).reduce((sum, item) => sum + item.count, 0))
const totalVotes = computed(() => (satisfaction.value ? satisfaction.value.up + satisfaction.value.down : 0))
const voteRate = computed(() => {
  const data = satisfaction.value
  if (!data || data.rate) return data?.rate ?? 0
  return totalVotes.value ? data.up / totalVotes.value : 0
})

function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`
}

function duration(ms: number): string {
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${ms} ms`
}

function barWidth(count: number): string {
  if (count <= 0) return '0%'
  return `${Math.max(5, Math.round((count / topicMax.value) * 100))}%`
}

function applyRange(): void {
  if (!dateFrom.value || !dateTo.value) return
  void overviewResult.reload()
  void trendsResult.reload()
  void satisfactionResult.reload()
}

function refresh(): void {
  applyRange()
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Quality & Operations"
      title="统计看板"
      description="指标来自真实问答审计口径，不把点击、点赞或引用率当作回答正确率。看板中的图表均附等价数据表，未评测的指标不推导、不用示例数代替。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="refresh">
          <AppIcon name="refresh" :size="15" />
          刷新全部
        </button>
      </template>
    </PageHeader>

    <div class="ap-toolbar st-range">
      <AppIcon name="calendar" :size="16" />
      <label for="stats-from" class="ap-muted">开始日期</label>
      <input id="stats-from" v-model="dateFrom" class="input" type="date" :max="dateTo" />
      <span class="ap-muted">至</span>
      <label for="stats-to" class="sr-only">结束日期</label>
      <input id="stats-to" v-model="dateTo" class="input" type="date" :min="dateFrom" />
      <button type="button" class="btn btn-primary btn-sm" @click="applyRange">应用</button>
      <span class="ap-muted st-range__hint">按北京时间自然日统计；本地预览数据不随日期筛选变化。</span>
    </div>

    <section class="ap-panel st-overview">
      <div class="ap-head">
        <div>
          <h2>核心指标</h2>
          <p>提问量、活跃用户、回答覆盖与满意度按当前选定时间范围汇总。</p>
        </div>
        <span class="ap-count">{{ dateFrom }} ～ {{ dateTo }}</span>
      </div>
      <ApiState :state="overviewResult.state" :api-ids="['API-072']" hint="统计总览接口尚未实现。" :rows="4" @retry="overviewResult.reload">
        <div v-if="overview" class="st-kpis">
          <article><span>提问量</span><strong>{{ overview.questions }}</strong><small>选定区间内已受理问题</small></article>
          <article><span>活跃用户</span><strong>{{ overview.activeUsers }}</strong><small>区间内有提问行为的用户</small></article>
          <article><span>回答覆盖率</span><strong>{{ percent(overview.answerCoverage) }}</strong><small>命中有效回答的占比</small></article>
          <article><span>满意率</span><strong>{{ percent(overview.satisfaction) }}</strong><small>有效投票口径</small></article>
          <article><span>平均响应耗时</span><strong>{{ duration(overview.avgLatencyMs) }}</strong><small>不包含网络排队</small></article>
          <article><span>待处理低质标记</span><strong>{{ overview.lowQualityOpen }}</strong><small>需要人工复核</small></article>
        </div>
      </ApiState>
    </section>

    <div class="st-grid">
      <section class="ap-panel">
        <div class="ap-head">
          <div>
            <h2>咨询趋势</h2>
            <p>柱高表示提问量，下方标注回答覆盖率；完整数值见等价数据表。</p>
          </div>
          <span class="ap-count">API-073</span>
        </div>
        <ApiState :state="trendsResult.state" :api-ids="['API-073']" hint="统计趋势接口尚未实现。" :rows="4" @retry="trendsResult.reload">
          <template v-if="trendPoints.length">
            <div class="st-bars" role="img" aria-label="按日提问量柱状图">
              <div v-for="point in trendPoints" :key="point.label" class="st-bar">
                <span class="st-bar__value">{{ point.questions }}</span>
                <div class="st-bar__track"><i :style="{ height: `${Math.max(4, Math.round((point.questions / maxQuestions) * 100))}%` }"></i></div>
                <span class="st-bar__label">{{ point.label }}</span>
                <span class="st-bar__coverage">{{ percent(point.coverage) }}</span>
              </div>
            </div>
            <details class="st-details">
              <summary>查看数据表</summary>
              <div class="table-scroll">
                <table class="data-table">
                  <thead><tr><th>日期</th><th>提问量</th><th>已回答</th><th>回答覆盖率</th></tr></thead>
                  <tbody>
                    <tr v-for="point in trendPoints" :key="`row-${point.label}`">
                      <td>{{ point.label }}</td><td>{{ point.questions }}</td><td>{{ point.answered }}</td><td>{{ percent(point.coverage) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </details>
          </template>
          <div v-else class="empty-block"><AppIcon name="chart" :size="30" class="empty-block__icon" /><h3>暂无趋势数据</h3><p>所选区间没有可统计的问答记录。</p></div>
        </ApiState>
      </section>

      <section class="ap-panel">
        <div class="ap-head">
          <div>
            <h2>主题分布</h2>
            <p>按咨询主题归类的问题量，用于定位知识缺口与语料建设优先级。</p>
          </div>
          <span class="ap-count">{{ overview?.topics?.length ?? 0 }} 个主题</span>
        </div>
        <template v-if="overview">
          <div v-if="overview.topics.length" class="st-topics">
            <div v-for="item in overview.topics" :key="item.topicId" class="st-topic">
              <div class="st-topic__head"><span>{{ topicName(item.topicId) }}</span><span>{{ item.count }} · {{ topicTotal ? percent(item.count / topicTotal) : '0.0%' }}</span></div>
              <div class="st-topic__track"><i :style="{ width: barWidth(item.count) }"></i></div>
            </div>
          </div>
          <div v-else class="empty-block"><AppIcon name="layers" :size="30" class="empty-block__icon" /><h3>暂无主题分布</h3><p>统计总览成功返回后会在此展示分类占比。</p></div>
        </template>
        <p v-else class="ap-muted">等待统计总览接口返回主题分布。</p>
      </section>
    </div>

    <section class="ap-panel st-satisfaction">
      <div class="ap-head">
        <div>
          <h2>满意度</h2>
          <p>赞 / 踩 / 未评；满意率的分母只取有效投票，未评不计入分母，也不把低投票量误读为高质量。</p>
        </div>
        <span class="ap-count">API-074</span>
      </div>
      <ApiState :state="satisfactionResult.state" :api-ids="['API-074']" hint="满意度统计接口尚未实现。" :rows="3" @retry="satisfactionResult.reload">
        <div v-if="satisfaction" class="st-sat">
          <div class="st-ring" :style="{ background: `conic-gradient(var(--forest) 0 ${Math.round(voteRate * 100)}%, #e7e0d2 ${Math.round(voteRate * 100)}% 100%)` }">
            <div><strong>{{ percent(voteRate) }}</strong><span>满意率</span></div>
          </div>
          <div class="st-sat__numbers">
            <div><span>有效投票</span><strong>{{ totalVotes }}</strong></div>
            <div><span>赞</span><strong>{{ satisfaction.up }}</strong></div>
            <div><span>踩</span><strong>{{ satisfaction.down }}</strong></div>
            <div><span>未评</span><strong>{{ satisfaction.unrated }}</strong></div>
          </div>
          <p class="ap-muted st-sat__note">有效投票 = 赞 + 踩；未评仅记录反馈缺失，不参与满意率计算。</p>
        </div>
      </ApiState>
    </section>

    <p class="ap-note">
      <AppIcon name="info" :size="15" />
      当前为契约占位阶段：接口未实现时展示 501 TODO 面板；本地预览模式只使用带标识的示意数据，不发起真实请求。
    </p>
  </div>
</template>

<style scoped>
.st-range {
  gap: 0.45rem;
}

.st-range .input {
  width: auto;
  padding: 0.4rem 0.55rem;
  font-size: 0.68rem;
}

.st-range__hint {
  margin-left: auto;
}

.st-overview {
  margin-bottom: 0.85rem;
}

.st-kpis {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 0.55rem;
}

.st-kpis article {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding: 0.75rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fffef9;
}

.st-kpis span {
  color: var(--muted);
  font-size: 0.65rem;
}

.st-kpis strong {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 1.15rem;
  line-height: 1.3;
}

.st-kpis small {
  color: var(--muted);
  font-size: 0.59rem;
  line-height: 1.55;
}

.st-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  align-items: start;
  gap: 0.85rem;
  margin-bottom: 0.85rem;
}

.st-bars {
  display: flex;
  align-items: flex-end;
  gap: 0.3rem;
  min-height: 12rem;
  padding: 0.8rem 0.3rem 0.2rem;
  border-bottom: 1px solid var(--line);
}

.st-bar {
  display: flex;
  flex: 1 1 0;
  flex-direction: column;
  align-items: center;
  gap: 0.3rem;
  min-width: 0;
}

.st-bar__value {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.58rem;
}

.st-bar__track {
  display: flex;
  align-items: flex-end;
  width: 100%;
  max-width: 1.8rem;
  height: 8rem;
  border-radius: 6px 6px 2px 2px;
  background: #f1ebde;
}

.st-bar__track i {
  display: block;
  width: 100%;
  min-height: 4px;
  border-radius: 6px 6px 2px 2px;
  background: linear-gradient(180deg, var(--forest-light, #5b8068), var(--forest));
}

.st-bar__label {
  color: var(--ink-soft);
  font-family: var(--font-mono);
  font-size: 0.58rem;
  white-space: nowrap;
}

.st-bar__coverage {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.55rem;
  white-space: nowrap;
}

.st-details {
  margin-top: 0.65rem;
  font-size: 0.68rem;
}

.st-details summary {
  width: fit-content;
  color: var(--forest);
  cursor: pointer;
}

.st-details .data-table {
  margin-top: 0.5rem;
}

.st-topics {
  display: grid;
  gap: 0.62rem;
}

.st-topic__head {
  display: flex;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.25rem;
  color: var(--ink-soft);
  font-size: 0.66rem;
}

.st-topic__head span:last-child {
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.6rem;
}

.st-topic__track {
  height: 0.46rem;
  overflow: hidden;
  border-radius: 99px;
  background: #f0eadb;
}

.st-topic__track i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--gold, #b29860), var(--forest));
}

.st-satisfaction {
  margin-bottom: 0.2rem;
}

.st-sat {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 1.2rem;
}

.st-ring {
  display: grid;
  width: 7.2rem;
  height: 7.2rem;
  flex: none;
  place-items: center;
  border-radius: 50%;
  background: conic-gradient(var(--forest) 0 90%, #e7e0d2 90% 100%);
}

.st-ring > div {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  width: 5.6rem;
  height: 5.6rem;
  border-radius: 50%;
  background: var(--surface);
}

.st-ring strong {
  color: var(--forest);
  font-family: var(--font-mono);
  font-size: 1rem;
}

.st-ring span {
  color: var(--muted);
  font-size: 0.6rem;
}

.st-sat__numbers {
  display: grid;
  grid-template-columns: repeat(4, minmax(4.2rem, 1fr));
  gap: 0.4rem;
  min-width: min(100%, 21rem);
  flex: 1 1 18rem;
}

.st-sat__numbers div {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding: 0.6rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 9px;
}

.st-sat__numbers span {
  color: var(--muted);
  font-size: 0.62rem;
}

.st-sat__numbers strong {
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 0.95rem;
}

.st-sat__note {
  flex: 1 1 13rem;
  max-width: 18rem;
}

@media (max-width: 1050px) {
  .st-grid {
    grid-template-columns: 1fr;
  }

  .st-kpis {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .st-kpis {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .st-range__hint {
    flex-basis: 100%;
    margin-left: 0;
  }

  .st-bars {
    gap: 0.15rem;
  }

  .st-bar__value,
  .st-bar__label,
  .st-bar__coverage {
    font-size: 0.5rem;
  }
}
</style>
