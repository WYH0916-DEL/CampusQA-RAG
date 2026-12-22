export type Outcome = 'answered' | 'partial' | 'clarify' | 'refused' | 'unsupported'
export type MessageStatus = 'streaming' | 'done' | 'error' | 'cancelled'
export type FeedbackValue = 'up' | 'down' | null
export type ParseStatus = 'pending' | 'processing' | 'ready' | 'failed'
export type PublishStatus = 'draft' | 'published' | 'disabled' | 'deleted'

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
