<script setup lang="ts">
import { computed, ref } from 'vue'

import { apiGet } from '@/api/http'
import {
  formatGeneratedAt,
  formatNullableMs,
  formatRate,
  normalizeOverviewData,
  normalizeSatisfactionData,
  normalizeTrendsData,
  type OverviewViewData,
  type SatisfactionViewData,
  type TrendsViewData,
} from '@/api/statsTrace'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_STATS } from '@/data/adminFixtures'
import { topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'

type Granularity = 'day' | 'week'

function toDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

const today = new Date()
const weekAgo = new Date(today)
weekAgo.setDate(today.getDate() - 6)
const auth = useAuthStore()
const dateFrom = ref(toDay(weekAgo))
const dateTo = ref(toDay(today))
const granularity = ref<Granularity>('day')

function previewOverview(): OverviewViewData {
  const raw = PREVIEW_STATS.overview
  return {
    fromAt: dateFrom.value,
    toAt: dateTo.value,
    generatedAt: '',
    questionCount: raw.questions,
    activeUsers: raw.activeUsers,
    successCount: 1240,
    coveredCount: Math.round(1240 * raw.answerCoverage),
    coverage: raw.answerCoverage,
    refusedCount: 58,
    refusalRate: 58 / 1240,
    errorCount: 12,
    cancelledCount: 20,
    streamingCount: 0,
    avgLatencyMs: raw.avgLatencyMs,
    topicCounts: PREVIEW_STATS.topics.map((item) => ({
      topicId: item.topicId,
      topicName: topicName(item.topicId),
      count: item.count,
    })),
  }
}

function previewTrends(): TrendsViewData {
  return {
    granularity: granularity.value,
    generatedAt: '',
    items: PREVIEW_STATS.trends.map((item) => ({
      start: item.label,
      questionCount: item.questions,
      successCount: item.answered,
      coveredCount: Math.round(item.answered * item.coverage),
      coverage: item.coverage,
    })),
  }
}

function previewSatisfaction(): SatisfactionViewData {
  const raw = PREVIEW_STATS.satisfaction
  const validVotes = raw.up + raw.down
  return {
    generatedAt: '',
    up: raw.up,
    down: raw.down,
    unrated: raw.unrated,
    validVotes,
    questionCount: validVotes + raw.unrated,
    satisfaction: validVotes > 0 ? raw.up / validVotes : null,
  }
}

function rangeQuery(): string {
  return new URLSearchParams({ from: dateFrom.value, to: dateTo.value }).toString()
}

const overviewResult = useApiData<OverviewViewData>(async () => {
  if (auth.isPreview) return previewOverview()
  return normalizeOverviewData(await apiGet<unknown>(`/admin/stats/overview?${rangeQuery()}`))
})

const trendsResult = useApiData<TrendsViewData>(async () => {
  if (auth.isPreview) return previewTrends()
  const params = new URLSearchParams({
    from: dateFrom.value,
    to: dateTo.value,
    granularity: granularity.value,
  })
  return normalizeTrendsData(await apiGet<unknown>(`/admin/stats/trends?${params.toString()}`), granularity.value)
})

const satisfactionResult = useApiData<SatisfactionViewData>(async () => {
  if (auth.isPreview) return previewSatisfaction()
  return normalizeSatisfactionData(await apiGet<unknown>(`/admin/stats/satisfaction?${rangeQuery()}`))
})

const overview = computed(() => overviewResult.data.value)
const trendPoints = computed(() => trendsResult.data.value?.items ?? [])
const satisfaction = computed(() => satisfactionResult.data.value)
const maxQuestions = computed(() => Math.max(1, ...trendPoints.value.map((point) => point.questionCount)))
const topicMax = computed(() => Math.max(1, ...(overview.value?.topicCounts ?? []).map((item) => item.count)))
const topicTotal = computed(() => (overview.value?.topicCounts ?? []).reduce((sum, item) => sum + item.count, 0))
const totalVotes = computed(() => satisfaction.value?.validVotes ?? 0)
const satRingValue = computed(() => {
  const value = satisfaction.value?.satisfaction ?? null
  return value === null ? 0 : Math.max(0, Math.min(1, value))
})
const satRingDeg = computed(() => `${Math.round(satRingValue.value * 100)}%`)
const generatedAtLabel = computed(() => {
  const stamp = overview.value?.generatedAt || trendsResult.data.value?.generatedAt || satisfaction.value?.generatedAt || ''
  return formatGeneratedAt(stamp)
})

function topicLabel(item: { topicId: string | null; topicName: string | null }): string {
  if (item.topicName) return item.topicName
  if (item.topicId === null) return '其他（未归类）'
  return auth.isPreview ? topicName(item.topicId) : `主题 #${item.topicId}`
}

function barWidth(count: number): string {
  if (count <= 0) return '0%'
  return `${Math.max(5, Math.round((count / topicMax.value) * 100))}%`
}

function applyRange(): void {
  if (!dateFrom.value || !dateTo.value) return
  if (dateFrom.value > dateTo.value) return
  void overviewResult.reload()
  void trendsResult.reload()
  void satisfactionResult.reload()
}

function changeGranularity(next: Granularity): void {
  if (granularity.value === next) return
  granularity.value = next
  void trendsResult.reload()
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
      description="指标来自真实问答审计口径，排除已删会话；错误与取消不计入覆盖率分母。比率分母为零显示横线，未评测的指标不推导、不用示例数代替。"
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
      <button type="button" class="btn btn-primary btn-sm" data-testid="apply-range" @click="applyRange">应用</button>
      <span class="ap-muted st-range__hint">
        按北京时间自然日（含起止日）统计；数据更新时间：{{ generatedAtLabel }}
        <template v-if="auth.isPreview"> · 本地预览示意数据不随日期筛选变化</template>
      </span>
    </div>

    <section class="ap-panel st-overview">
      <div class="ap-head">
        <div>
          <h2>核心指标</h2>
          <p>提问量、活跃用户、回答覆盖与满意度按当前选定时间范围汇总，卡片同步展示分子/分母。</p>
        </div>
        <span class="ap-count">{{ dateFrom }} ～ {{ dateTo }}</span>
      </div>
      <ApiState :state="overviewResult.state" :api-ids="['API-072']" hint="统计总览加载失败，请重试。" :rows="4" @retry="overviewResult.reload">
        <div v-if="overview" class="st-kpis" data-testid="overview-kpis">
          <article>
            <span>提问量</span>
            <strong data-testid="question-count">{{ overview.questionCount }}</strong>
            <small>有效提问轮次（已排除软删会话）</small>
          </article>
          <article>
            <span>活跃用户</span>
            <strong data-testid="active-users">{{ overview.activeUsers }}</strong>
            <small>区间内有提问的用户去重</small>
          </article>
          <article>
            <span>回答覆盖率</span>
            <strong data-testid="coverage-value">{{ formatRate(overview.coverage) }}</strong>
            <small>有据 {{ overview.coveredCount }} / 成功终态 {{ overview.successCount }}</small>
          </article>
          <article>
            <span>拒答率</span>
            <strong data-testid="refusal-value">{{ formatRate(overview.refusalRate) }}</strong>
            <small>明确拒答 {{ overview.refusedCount }} / 成功终态 {{ overview.successCount }}</small>
          </article>
          <article>
            <span>平均响应耗时</span>
            <strong data-testid="avg-latency-value">{{ formatNullableMs(overview.avgLatencyMs) }}</strong>
            <small>仅统计成功终态且记录耗时的样本</small>
          </article>
          <article>
            <span>错误 / 取消</span>
            <strong data-testid="error-cancel-value">{{ overview.errorCount }} / {{ overview.cancelledCount }}</strong>
            <small>进行中 {{ overview.streamingCount }} 轮，均不进覆盖率分母</small>
          </article>
        </div>
      </ApiState>
    </section>

    <div class="st-grid">
      <section class="ap-panel">
        <div class="ap-head">
          <div>
            <h2>咨询趋势</h2>
            <p>柱高表示提问量，下方标注回答覆盖率；无成功终态的桶覆盖率为 —。</p>
          </div>
          <div class="st-granularity" role="group" aria-label="趋势粒度">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :class="{ 'is-active': granularity === 'day' }"
              data-testid="granularity-day"
              @click="changeGranularity('day')"
            >按日</button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              :class="{ 'is-active': granularity === 'week' }"
              data-testid="granularity-week"
              @click="changeGranularity('week')"
            >按周</button>
          </div>
        </div>
        <ApiState :state="trendsResult.state" :api-ids="['API-073']" hint="统计趋势加载失败，请重试。" :rows="4" @retry="trendsResult.reload">
          <template v-if="trendPoints.length">
            <div class="st-bars" role="img" aria-label="提问量与回答覆盖率柱状图">
              <div v-for="point in trendPoints" :key="point.start" class="st-bar">
                <span class="st-bar__value">{{ point.questionCount }}</span>
                <div class="st-bar__track"><i :style="{ height: `${point.questionCount > 0 ? Math.max(4, Math.round((point.questionCount / maxQuestions) * 100)) : 0}%` }"></i></div>
                <span class="st-bar__label">{{ point.start.slice(5) || point.start }}</span>
                <span class="st-bar__coverage">{{ formatRate(point.coverage) }}</span>
              </div>
            </div>
            <details class="st-details">
              <summary>查看数据表（{{ trendsResult.data.value?.granularity === 'week' ? '按周' : '按日' }}，周一起算）</summary>
              <div class="table-scroll">
                <table class="data-table">
                  <thead><tr><th>起始日</th><th>提问量</th><th>成功终态</th><th>有据数</th><th>回答覆盖率</th></tr></thead>
                  <tbody>
                    <tr v-for="point in trendPoints" :key="`row-${point.start}`">
                      <td>{{ point.start }}</td><td>{{ point.questionCount }}</td><td>{{ point.successCount }}</td><td>{{ point.coveredCount }}</td><td>{{ formatRate(point.coverage) }}</td>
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
            <p>按提问主主题归类（每次提问计一次），未归类问题计入其他。</p>
          </div>
          <span class="ap-count">{{ overview?.topicCounts.length ?? 0 }} 个分类</span>
        </div>
        <template v-if="overview && !overviewResult.state.loading">
          <div v-if="overview.topicCounts.length" class="st-topics">
            <div v-for="item in overview.topicCounts" :key="item.topicId ?? 'other'" class="st-topic">
              <div class="st-topic__head"><span>{{ topicLabel(item) }}</span><span>{{ item.count }} · {{ topicTotal ? formatRate(item.count / topicTotal) : '—' }}</span></div>
              <div class="st-topic__track"><i :style="{ width: barWidth(item.count) }"></i></div>
            </div>
          </div>
          <div v-else class="empty-block"><AppIcon name="layers" :size="30" class="empty-block__icon" /><h3>暂无主题分布</h3><p>当前所选时间范围内暂无主题归类提问。</p></div>
        </template>
        <p v-else class="ap-muted">主题分布随统计总览一同加载。</p>
      </section>
    </div>

    <section class="ap-panel st-satisfaction">
      <div class="ap-head">
        <div>
          <h2>满意度</h2>
          <p>赞 / 踩 / 未评；满意率 = 赞 ÷（赞 + 踩），未评不计入分母，改票与撤票实时反映。</p>
        </div>
        <span class="ap-count">API-074</span>
      </div>
      <ApiState :state="satisfactionResult.state" :api-ids="['API-074']" hint="满意度统计加载失败，请重试。" :rows="3" @retry="satisfactionResult.reload">
        <div v-if="satisfaction" class="st-sat" data-testid="satisfaction-panel">
          <div class="st-ring" :style="{ background: `conic-gradient(var(--forest) 0 ${satRingDeg}, #e7e0d2 ${satRingDeg} 100%)` }">
            <div><strong data-testid="satisfaction-rate">{{ formatRate(satisfaction.satisfaction) }}</strong><span>满意率</span></div>
          </div>
          <div class="st-sat__numbers">
            <div><span>有效投票</span><strong data-testid="valid-votes">{{ totalVotes }}</strong></div>
            <div><span>赞</span><strong data-testid="up-count">{{ satisfaction.up }}</strong></div>
            <div><span>踩</span><strong data-testid="down-count">{{ satisfaction.down }}</strong></div>
            <div><span>未评</span><strong data-testid="unrated-count">{{ satisfaction.unrated }}</strong></div>
          </div>
          <p class="ap-muted st-sat__note">
            有效投票 = 赞 + 踩 = {{ totalVotes }}；未评 {{ satisfaction.unrated }} 条仅记录反馈缺失。
            {{ satisfaction.satisfaction === null ? '当前无有效投票，满意率显示为横线而非 0%。' : '' }}
            线上满意率与覆盖率不能替代离线 Hit@5 或人工正确率；离线评测卡独立按批次展示（未评测不显示假分数）。
          </p>
        </div>
      </ApiState>
    </section>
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

.st-granularity {
  display: inline-flex;
  gap: 0.25rem;
}

.st-granularity .is-active {
  border-color: var(--forest);
  color: var(--forest);
  font-weight: 600;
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
  max-width: 22rem;
  line-height: 1.65;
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
