export type Outcome = 'answered' | 'partial' | 'clarify' | 'refused' | 'unsupported'
export type MessageStatus = 'streaming' | 'done' | 'error' | 'cancelled'
export type FeedbackValue = 'up' | 'down' | null
export type ParseStatus = 'pending' | 'processing' | 'ready' | 'failed'
export type PublishStatus = 'draft' | 'published' | 'disabled' | 'deleted'

export type DocKind = 'policy' | 'guide' | 'reference' | 'form'
export type CitationDocKind = 'policy' | 'guide' | 'reference'

export interface Citation {
  rank: number
  citationId: string
  documentId: string
  chunkId: string
  versionNo: number
  docTitle: string
  section?: string | null
  page?: number | null
  pageEnd?: number | null
  score?: number | null
  excerpt?: string | null
  docKind?: CitationDocKind
  issuer?: string | null
}

/**
 * 引用证据抽屉的政策适用信息（03 L88-96）。
 * API-009/SSE 引用快照仅含文档/版本/页/摘录，政策字段由页面接入方按文档元数据传入；
 * 空 audiences 表示适用全部，两端均明确为空表示有效期不限。未传入的政策区或字段按缺失处理。
 */
export interface EvidencePolicyInfo {
  department?: string | null
  audiences?: string[]
  validFrom?: string | null
  validTo?: string | null
}

/** EvidenceDrawer `preview` 事件载荷：始终携带引用时点的 versionNo，防止把历史快照当当前版。 */
export interface EvidencePreviewJump {
  citationId: string
  documentId: string
  versionNo: number
  page: number | null
  pageEnd: number | null
  chunkId: string | null
}

export type StageKey = 'rewrite' | 'retrieve' | 'rerank' | 'generate' | 'verify'
export type StageState = 'pending' | 'active' | 'done' | 'skipped'

export interface StageStep {
  key: StageKey
  state: StageState
  note?: string
}

export interface ChatMessage {
  id: string
  clientRequestId?: string
  role: 'user' | 'assistant'
  content: string
  createdAt: string
  status: MessageStatus
  outcome?: Outcome | null
  citations?: Citation[]
  stages?: StageStep[]
  feedback?: FeedbackValue
  errorCode?: string | null
  requestId?: string | null
  interrupted?: boolean
  conversational?: boolean
  choices?: string[]
  /** 实时回答与历史回读都要提示用户内容被截断。 */
  truncated?: boolean
  finishReason?: string | null
}

export interface ChatSession {
  id: string
  title: string
  isPinned: boolean
  topicId?: string | null
  createdAt: string
  updatedAt: string
  preview: string
  messages: ChatMessage[]
  /** 仅用于预览的标记，表示历史记录中如何呈现回答被中断。 */
  interrupted?: boolean
}

export interface Topic {
  id: string
  name: string
  description: string
  icon: string
  examples: string[]
}

export interface HotQuestion {
  id: string
  question: string
  topicId: string
  kind: 'hot' | 'recommended'
}

export interface DocumentChapter {
  title: string
  page: number
}

export interface KbOption {
  id: string
  name: string
  sortOrder?: number
}

export interface TopicOption {
  id: string
  name: string
  sortOrder: number
}

export type RecommendationSource = 'hot' | 'topic' | 'preset'

/** API-012/013 推荐问题项（04 契约：id、question、topicId、source）。 */
export interface RecommendedQuestion {
  id: string
  question: string
  topicId: string
  source: RecommendationSource
}

/** API-027 `GET /kb/documents` 列表卡片 DTO（与后端 KbDocumentItem 及 docs/mock/kb-documents.json 一致）。 */
export interface KbDocumentItem {
  id: string
  title: string
  deptId: string
  deptName: string
  topicId: string
  topicName: string
  versionNo: number
  issuer?: string | null
  docKind?: DocKind
}

/** API-031 `GET /kb/search` 搜索项（04 契约字段；pageStart/pageEnd 可空，05 chunks.page_no 无法映射页码时可空）。 */
export interface KbSearchItem {
  documentId: string
  title: string
  chunkId: string
  section: string
  pageStart: number | null
  pageEnd: number | null
  snippet: string
  highlights?: number[][]
  docKind?: DocKind
}

export interface KbDocument {
  id: string
  title: string
  department: string
  topicId: string
  versionLabel: string
  issuedOn: string
  validFrom?: string | null
  validTo?: string | null
  updatedAt: string
  pages: number
  chunkCount: number
  summary: string
  source: string
  owner: string
  parseStatus: ParseStatus
  publishStatus: PublishStatus
  chapters: DocumentChapter[]
  parseMessage?: string
  processingProgress?: number
  fileType?: string
  docKind?: DocKind
  issuer?: string | null
}

export interface PreviewPage {
  page: number
  heading: string
  paragraphs: string[]
}

export interface FavoriteItem {
  id: string
  type: 'qa' | 'document'
  title: string
  excerpt: string
  savedAt: string
  valid: boolean
  invalidReason?: string
  sessionId?: string
  documentId?: string
}

export interface PreviewProfile {
  nickname: string
  username: string
  identityLabel: string
  studentNo: string
  department: string
  email: string
  notifications: boolean
}
