import type {
  ChatMessage,
  ChatSession,
  FavoriteItem,
  HotQuestion,
  KbDocument,
  PreviewPage,
  PreviewProfile,
  StageStep,
  Topic,
} from '@/types/domain'

/**
 * 仅用于预览的示意内容。所有渲染这些记录的页面都会显示
 * “开发预览 · 示意数据”横幅，且所有文档标题都带有“预览示例”。
 * 生产构建绝不会暴露预览会话入口（见 stores/auth.ts）。
 */

export const PREVIEW_BANNER = '开发预览 · 示意数据，不代表真实校园政策'

export const TOPICS: Topic[] = [
  {
    id: 'academic',
    name: '教务教学',
    description: '选课、考试、成绩与教学安排',
    icon: 'book',
    examples: ['缓考怎么办理？', '课程成绩在哪里查询？', '如何申请课程免修？'],
  },
  {
    id: 'scholarship',
    name: '奖助评优',
    description: '奖学金、助学金与评优政策',
    icon: 'star',
    examples: ['国家励志奖学金什么时候申请？', '奖学金评审需要哪些材料？', '助学金如何发放？'],
  },
  {
    id: 'student',
    name: '学籍管理',
    description: '转专业、休复学与学籍证明',
    icon: 'file',
    examples: ['本科生转专业需要什么条件？', '休学申请如何办理？', '学籍证明在哪里开具？'],
  },
  {
    id: 'campus',
    name: '校园服务',
    description: '校园卡、宿舍、场馆与网络',
    icon: 'compass',
    examples: ['校园卡丢失怎么补办？', '图书馆研讨间怎么预约？', '宿舍调换如何申请？'],
  },
  {
    id: 'career',
    name: '毕业就业',
    description: '毕业审核、学位与就业手续',
    icon: 'flag',
    examples: ['毕业生离校手续有哪些？', '就业协议如何办理？', '学位证领取需要注意什么？'],
  },
  {
    id: 'finance',
    name: '财务缴费',
    description: '学费、住宿费与票据',
    icon: 'layers',
    examples: ['学费怎么查询和缴纳？', '住宿费票据在哪里下载？', '缴费失败如何处理？'],
  },
]

export const DEPARTMENTS = ['教务处', '学生工作部', '财务处', '图书馆', '后勤保障部', '信息与网络中心']

export const HOT_QUESTIONS: HotQuestion[] = [
  { id: 'hot-01', question: '国家励志奖学金的申请时间和评审流程是什么？', topicId: 'scholarship', kind: 'hot' },
  { id: 'hot-02', question: '考试前因病无法参加，缓考如何办理？', topicId: 'academic', kind: 'hot' },
  { id: 'hot-03', question: '本科生转专业需要满足哪些条件？', topicId: 'student', kind: 'hot' },
  { id: 'hot-04', question: '校园卡丢失后如何挂失和补办？', topicId: 'campus', kind: 'hot' },
  { id: 'hot-05', question: '毕业生离校手续包括哪些环节？', topicId: 'career', kind: 'recommended' },
  { id: 'hot-06', question: '学费和住宿费的缴费时间与票据怎么查询？', topicId: 'finance', kind: 'recommended' },
]

function completedStages(): StageStep[] {
  return [
    { key: 'rewrite', state: 'done', note: '已补全主题并保留原问题' },
    { key: 'retrieve', state: 'done', note: '向量与全文候选融合' },
    { key: 'rerank', state: 'done', note: '保留 2 条高相关证据' },
    { key: 'generate', state: 'done', note: '按证据生成回答' },
    { key: 'verify', state: 'done', note: '引用与断言已校验' },
  ]
}

export const PREVIEW_SESSIONS: ChatSession[] = [
  {
    id: 'preview-scholarship',
    title: '国家励志奖学金申请',
    topicId: 'scholarship',
    isPinned: true,
    createdAt: '2026-12-18 09:12',
    updatedAt: '2026-12-22 10:26',
    preview: '国家励志奖学金一般什么时候申请？需要准备哪些材料？',
    messages: [
      {
        id: 'msg-s-1',
        role: 'user',
        content: '国家励志奖学金一般什么时候申请？需要准备哪些材料？',
        createdAt: '2026-12-22 10:24',
        status: 'done',
      },
      {
        id: 'msg-s-2',
        role: 'assistant',
        content:
          '国家励志奖学金按学年评审。示例文档显示，学校通常在**秋季学期开学后**启动申请，具体时间和材料以当年通知为准。[1]\n\n申请时一般需要：家庭经济困难认定相关材料、学习成绩证明、个人申请，以及学院通知的其他材料。[2]\n\n建议你先向所在学院确认本学年的通知清单，再按顺序准备。如果你愿意补充年级信息，我可以继续按示例文档为你梳理准备步骤。',
        createdAt: '2026-12-22 10:24',
        status: 'done',
        outcome: 'answered',
        citations: [
          {
            rank: 1,
            citationId: 'cite-s-1',
            documentId: 'doc-002',
            chunkId: 'chunk-demo-12',
            versionNo: 1,
            docTitle: '国家励志奖学金评审实施细则（预览示例）',
            section: '第二章 申请与评审',
            page: 2,
            pageEnd: 3,
            score: 0.87,
            excerpt: '示例证据：学校每学年组织一次评审，具体申请时间、材料清单和流程以当年通知为准。',
          },
          {
            rank: 2,
            citationId: 'cite-s-2',
            documentId: 'doc-002',
            chunkId: 'chunk-demo-16',
            versionNo: 1,
            docTitle: '国家励志奖学金评审实施细则（预览示例）',
            section: '第三章 材料提交',
            page: 4,
            score: 0.78,
            excerpt: '示例证据：申请人应按通知提交个人申请、成绩证明及家庭经济困难认定相关材料。',
          },
        ],
        stages: completedStages(),
        feedback: null,
      },
    ],
  },
  {
    id: 'preview-exam',
    title: '缓考办理流程',
    topicId: 'academic',
    isPinned: false,
    createdAt: '2026-12-20 14:05',
    updatedAt: '2026-12-20 14:06',
    preview: '考试前突发疾病无法参加，缓考怎么办理？',
    messages: [
      {
        id: 'msg-e-1',
        role: 'user',
        content: '考试前突发疾病无法参加，缓考怎么办理？',
        createdAt: '2026-12-20 14:05',
        status: 'done',
      },
      {
        id: 'msg-e-2',
        role: 'assistant',
        content:
          '因突发疾病等原因确实不能按时参加考试的，应尽快联系所在学院教务老师，按学校通知提交缓考申请及证明材料。[1]\n\n办理前请留意两个要点：先确认申请截止时间和受理方式，再核对证明材料要求。具体以你的学院通知和当前适用的课程考核办法为准。[2]',
        createdAt: '2026-12-20 14:06',
        status: 'done',
        outcome: 'answered',
        citations: [
          {
            rank: 1,
            citationId: 'cite-e-1',
            documentId: 'doc-001',
            chunkId: 'chunk-demo-08',
            versionNo: 2,
            docTitle: '本科生课程考核与缓考管理办法（预览示例）',
            section: '第二章 缓考申请条件',
            page: 2,
            pageEnd: 3,
            score: 0.91,
            excerpt: '示例证据：因突发疾病等特殊原因不能按时参加考试的，可按学校规定申请缓考并提交证明材料。',
          },
          {
            rank: 2,
            citationId: 'cite-e-2',
            documentId: 'doc-001',
            chunkId: 'chunk-demo-15',
            versionNo: 2,
            docTitle: '本科生课程考核与缓考管理办法（预览示例）',
            section: '第三章 办理流程',
            page: 4,
            pageEnd: 5,
            score: 0.82,
            excerpt: '示例证据：申请人应在学院通知的期限内提交申请，受理方式与材料要求以学院通知为准。',
          },
        ],
        stages: completedStages(),
        feedback: 'up',
      },
    ],
  },
  {
    id: 'preview-library',
    title: '图书馆研讨间预约',
    topicId: 'campus',
    isPinned: false,
    createdAt: '2026-12-21 16:40',
    updatedAt: '2026-12-21 16:41',
    preview: '图书馆研讨间怎么预约？',
    messages: [
      {
        id: 'msg-l-1',
        role: 'user',
        content: '图书馆研讨间怎么预约？',
        createdAt: '2026-12-21 16:40',
        status: 'done',
      },
      {
        id: 'msg-l-2',
        role: 'assistant',
        content:
          '示例文档给出的流程是：先查看可预约时段，选择研讨间并填写使用成员，确认后提交预约；预约前需要完成统一身份认证。[1]\n\n不过，示例文档没有提供具体开放时段和最长预约时长，现有证据不足以给出确定答案。建议查看图书馆入口的最新通知，或直接咨询图书馆服务台。',
        createdAt: '2026-12-21 16:41',
        status: 'done',
        outcome: 'partial',
        citations: [
          {
            rank: 1,
            citationId: 'cite-l-1',
            documentId: 'doc-007',
            chunkId: 'chunk-demo-03',
            versionNo: 1,
            docTitle: '图书馆研讨间预约规则（预览示例）',
            section: '第二章 预约流程',
            page: 2,
            score: 0.84,
            excerpt: '示例证据：预约流程包括选择空间与时段、登记成员、提交预约，入馆前需完成身份认证。',
          },
        ],
        stages: [
          { key: 'rewrite', state: 'done' },
          { key: 'retrieve', state: 'done', note: '两路召回共返回 11 条候选' },
          { key: 'rerank', state: 'done', note: '仅有 1 条达到重排阈值' },
          { key: 'generate', state: 'done' },
          { key: 'verify', state: 'done', note: '证据不足，回答明确标注限制' },
        ],
        feedback: null,
      },
    ],
  },
  {
    id: 'preview-refused',
    title: '校外人员能否申请校园卡',
    topicId: 'campus',
    isPinned: false,
    createdAt: '2026-12-19 11:02',
    updatedAt: '2026-12-19 11:03',
    preview: '校外来访人员可以申请校园卡吗？',
    messages: [
      {
        id: 'msg-r-1',
        role: 'user',
        content: '校外来访人员可以申请校园卡吗？',
        createdAt: '2026-12-19 11:02',
        status: 'done',
      },
      {
        id: 'msg-r-2',
        role: 'assistant',
        content:
          '当前知识库中的示例文档只说明了在校学生的校园卡挂失和补办流程，没有涉及校外来访人员办卡的内容，因此我不能据此给出肯定或否定的结论。\n\n建议你咨询校园卡服务中心或查看学校对外来访人员的入校说明。',
        createdAt: '2026-12-19 11:03',
        status: 'done',
        outcome: 'refused',
        citations: [],
        stages: [
          { key: 'rewrite', state: 'done' },
          { key: 'retrieve', state: 'done', note: '证据与问题主体不一致' },
          { key: 'rerank', state: 'skipped' },
          { key: 'generate', state: 'done' },
          { key: 'verify', state: 'done' },
        ],
        feedback: null,
      },
    ],
  },
]

export const PREVIEW_DOCUMENTS: KbDocument[] = [
  {
    id: 'doc-001',
    title: '本科生课程考核与缓考管理办法（预览示例）',
    department: '教务处',
    topicId: 'academic',
    versionLabel: '2026 修订 · 第 2 版',
    issuedOn: '2026-08-20',
    validFrom: '2026-09-01',
    validTo: null,
    updatedAt: '2026-12-18',
    pages: 12,
    chunkCount: 42,
    summary: '规定课程考核形式、缓考申请条件、提交材料、审批流程及补考安排。',
    source: '教务处 · 校务公开（预览占位）',
    owner: '教务处',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'PDF',
    docKind: 'policy',
    issuer: '教务处',
    chapters: [
      { title: '第一章 总则', page: 1 },
      { title: '第二章 缓考申请条件', page: 2 },
      { title: '第三章 办理流程', page: 4 },
      { title: '第四章 附则', page: 11 },
    ],
  },
  {
    id: 'doc-002',
    title: '国家励志奖学金评审实施细则（预览示例）',
    department: '学生工作部',
    topicId: 'scholarship',
    versionLabel: '2026 版 · 第 1 版',
    issuedOn: '2026-09-05',
    validFrom: '2026-09-05',
    validTo: '2027-08-31',
    updatedAt: '2026-12-16',
    pages: 8,
    chunkCount: 27,
    summary: '说明国家励志奖学金的申请条件、评审程序、材料要求和公示安排。',
    source: '学生工作部 · 资助管理（预览占位）',
    owner: '学生工作部',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'DOCX',
    docKind: 'policy',
    issuer: '学生工作部',
    chapters: [
      { title: '第一章 总则', page: 1 },
      { title: '第二章 申请与评审', page: 2 },
      { title: '第三章 材料提交', page: 4 },
      { title: '第四章 公示与监督', page: 6 },
    ],
  },
  {
    id: 'doc-003',
    title: '本科生转专业管理办法（预览示例）',
    department: '教务处',
    topicId: 'student',
    versionLabel: '2026 版 · 第 3 版',
    issuedOn: '2026-06-15',
    validFrom: '2026-07-01',
    validTo: null,
    updatedAt: '2026-12-12',
    pages: 10,
    chunkCount: 35,
    summary: '明确转专业的申请条件、时间安排、考核方式和学籍处理规则。',
    source: '教务处 · 学籍管理（预览占位）',
    owner: '教务处',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'PDF',
    docKind: 'policy',
    issuer: '教务处',
    chapters: [
      { title: '第一章 申请条件', page: 1 },
      { title: '第二章 工作流程', page: 4 },
      { title: '第三章 学籍处理', page: 8 },
    ],
  },
  {
    id: 'doc-004',
    title: '校园卡挂失与补办服务指南（预览示例）',
    department: '后勤保障部',
    topicId: 'campus',
    versionLabel: '2026-12 更新',
    issuedOn: '2026-12-01',
    validFrom: '2026-12-01',
    validTo: null,
    updatedAt: '2026-12-14',
    pages: 4,
    chunkCount: 12,
    summary: '介绍校园卡挂失渠道、补办材料、领取方式及常见问题。',
    source: '后勤保障部 · 校园卡服务中心（预览占位）',
    owner: '后勤保障部',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'PDF',
    docKind: 'guide',
    issuer: '信息化办公室',
    chapters: [
      { title: '一、挂失渠道', page: 1 },
      { title: '二、补办流程', page: 2 },
      { title: '三、常见问题', page: 3 },
    ],
  },
  {
    id: 'doc-005',
    title: '毕业生离校手续办理指引（预览示例）',
    department: '学生工作部',
    topicId: 'career',
    versionLabel: '2026 届 · 草案',
    issuedOn: '2026-12-20',
    validFrom: null,
    validTo: null,
    updatedAt: '2026-12-21',
    pages: 9,
    chunkCount: 24,
    summary: '汇总毕业离校环节、办理单位及材料清单（待发布）。',
    source: '学生工作部（预览占位）',
    owner: '学生工作部',
    parseStatus: 'ready',
    publishStatus: 'draft',
    fileType: 'DOCX',
    docKind: 'guide',
    issuer: '教务处',
    chapters: [
      { title: '一、离校总览', page: 1 },
      { title: '二、分项办理', page: 3 },
      { title: '三、离校清单', page: 7 },
    ],
  },
  {
    id: 'doc-006',
    title: '2026 年学生缴费须知（预览示例）',
    department: '财务处',
    topicId: 'finance',
    versionLabel: '2026 学年 · 第 1 版',
    issuedOn: '2026-08-10',
    validFrom: '2026-08-10',
    validTo: '2027-07-31',
    updatedAt: '2026-12-10',
    pages: 6,
    chunkCount: 19,
    summary: '说明学费、住宿费缴纳时间、支付渠道和电子票据查询方式。',
    source: '财务处 · 收费管理（预览占位）',
    owner: '财务处',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'PDF',
    docKind: 'reference',
    issuer: '财务处',
    chapters: [
      { title: '一、缴费安排', page: 1 },
      { title: '二、支付渠道', page: 2 },
      { title: '三、票据查询', page: 5 },
    ],
  },
  {
    id: 'doc-007',
    title: '图书馆研讨间预约规则（预览示例）',
    department: '图书馆',
    topicId: 'campus',
    versionLabel: '2026-11 版',
    issuedOn: '2026-11-01',
    validFrom: '2026-11-01',
    validTo: null,
    updatedAt: '2026-12-08',
    pages: 5,
    chunkCount: 15,
    summary: '说明研讨间的预约方式、使用要求及取消规则。',
    source: '图书馆 · 读者服务（预览占位）',
    owner: '图书馆',
    parseStatus: 'ready',
    publishStatus: 'published',
    fileType: 'PDF',
    docKind: 'policy',
    issuer: '图书馆',
    chapters: [
      { title: '第一章 预约方式', page: 1 },
      { title: '第二章 预约流程', page: 2 },
      { title: '第三章 使用规则', page: 4 },
    ],
  },
  {
    id: 'doc-008',
    title: '校园网络与统一身份认证使用说明（预览示例）',
    department: '信息与网络中心',
    topicId: 'campus',
    versionLabel: '2026 版 · 第 1 版',
    issuedOn: '2026-09-12',
    validFrom: null,
    validTo: null,
    updatedAt: '2026-12-22',
    pages: 14,
    chunkCount: 0,
    summary: '介绍校园网络接入、统一身份认证及密码找回方式。',
    source: '信息与网络中心（预览占位）',
    owner: '信息与网络中心',
    parseStatus: 'processing',
    publishStatus: 'draft',
    processingProgress: 68,
    parseMessage: '正在切分文本',
    fileType: 'PDF',
    docKind: 'reference',
    issuer: '教育部',
    chapters: [],
  },
  {
    id: 'doc-009',
    title: '学生宿舍调换申请说明（扫描件·预览示例）',
    department: '后勤保障部',
    topicId: 'campus',
    versionLabel: '2026 版',
    issuedOn: '2026-10-09',
    validFrom: null,
    validTo: null,
    updatedAt: '2026-12-21',
    pages: 0,
    chunkCount: 0,
    summary: '扫描件；等待重新上传含文本层的文件。',
    source: '后勤保障部（预览占位）',
    owner: '后勤保障部',
    parseStatus: 'failed',
    publishStatus: 'draft',
    parseMessage: '未提取到可用文本：系统不执行 OCR，请上传含文本层的 PDF、DOCX 或 PPTX。',
    fileType: 'PDF',
    docKind: 'form',
    issuer: '教务处',
    chapters: [],
  },
]

const SAMPLE_PAGES: Record<string, PreviewPage[]> = {
  'doc-001': [
    {
      page: 1,
      heading: '第一章 总则',
      paragraphs: [
        '【预览示例文本】本页用于展示 PDF 阅读视图、页码定位与文档目录联动，不代表学校正式文件。',
        '为规范本科课程考核管理，明确考核组织和成绩评定要求，结合学校教学安排制定本办法。',
      ],
    },
    {
      page: 2,
      heading: '第二章 缓考申请条件',
      paragraphs: [
        '学生因突发疾病或其他特殊原因确实不能按时参加考试的，应按照学院通知的期限和要求提出缓考申请。',
        '申请时应如实说明情况，并提交与申请事由相应的证明材料；材料的种类与提交方式以当次通知为准。',
        '【预览示例文本】这一页对应回答中的引用 [1]，可用于演示点击引用后定位原文页码。',
      ],
    },
    {
      page: 3,
      heading: '第二章 缓考申请条件（续）',
      paragraphs: [
        '学院收到申请后，按学校规定完成受理与审核。学生应及时关注审核结果和后续考试安排。',
      ],
    },
    {
      page: 4,
      heading: '第三章 办理流程',
      paragraphs: [
        '考生应先向所在学院确认申请时间、受理方式及需要提交的材料，再按要求办理。',
        '【预览示例文本】这一页对应回答中的引用 [2]，真实接口接入后此处展示服务端返回的原文片段。',
      ],
    },
  ],
  'doc-002': [
    {
      page: 1,
      heading: '第一章 总则',
      paragraphs: ['【预览示例文本】本页展示示例文档正文，不代表真实评审政策。'],
    },
    {
      page: 2,
      heading: '第二章 申请与评审',
      paragraphs: [
        '学校按学年组织国家励志奖学金评审，申请时间、材料清单和具体流程以当年通知为准。',
        '【预览示例文本】对应引用 [1]；请以学生工作部或所在学院发布的正式通知为准。',
      ],
    },
    {
      page: 3,
      heading: '第二章 申请与评审（续）',
      paragraphs: ['学院按通知要求组织材料初审，并按程序完成评审、公示与报送。'],
    },
    {
      page: 4,
      heading: '第三章 材料提交',
      paragraphs: [
        '申请人应按通知提交个人申请、成绩证明及家庭经济困难认定相关材料。',
        '【预览示例文本】对应引用 [2]；材料是否齐全、格式是否符合要求以当年通知为准。',
      ],
    },
  ],
  'doc-007': [
    {
      page: 1,
      heading: '第一章 预约方式',
      paragraphs: ['【预览示例文本】读者可通过图书馆提供的预约入口办理研讨间预约。'],
    },
    {
      page: 2,
      heading: '第二章 预约流程',
      paragraphs: [
        '预约流程包括查看可预约时段、选择研讨间、填写成员信息并提交预约。',
        '【预览示例文本】对应引用 [1]；具体开放时段和可预约时长以图书馆最新通知为准。',
      ],
    },
    {
      page: 4,
      heading: '第三章 使用规则',
      paragraphs: ['使用研讨间时应遵守图书馆空间管理规定，按时到场并按预约用途使用。'],
    },
  ],
}

export function getPreviewPages(document: KbDocument): PreviewPage[] {
  const curated = SAMPLE_PAGES[document.id]
  if (curated) return curated
  return [
    {
      page: 1,
      heading: document.chapters[0]?.title ?? '文档说明',
      paragraphs: [
        '【预览示例文本】当前为阅读界面演示，不代表真实政策原文。',
        `《${document.title}》的正式正文需由文件预览接口返回后在此渲染；当前视图仅用于确认阅读器布局和目录联动。`,
      ],
    },
    {
      page: 2,
      heading: document.chapters[1]?.title ?? '文档信息',
      paragraphs: [
        `责任部门：${document.department}`,
        `版本：${document.versionLabel}`,
        '正式接入后将按服务端返回的页码和原文片段展示内容，并提供引用定位。',
      ],
    },
  ]
}

export const PREVIEW_FAVORITES: FavoriteItem[] = [
  {
    id: 'fav-001',
    type: 'qa',
    title: '国家励志奖学金什么时候申请？',
    excerpt: '按学年评审，学校通常在秋季学期开学后启动申请，具体以当年通知为准。',
    savedAt: '2026-12-22 10:30',
    valid: true,
    sessionId: 'preview-scholarship',
  },
  {
    id: 'fav-002',
    type: 'document',
    title: '本科生课程考核与缓考管理办法（预览示例）',
    excerpt: '规定课程考核形式、缓考申请条件、提交材料、审批流程及补考安排。',
    savedAt: '2026-12-20 14:12',
    valid: true,
    documentId: 'doc-001',
  },
  {
    id: 'fav-003',
    type: 'qa',
    title: '缓考最晚什么时候可以申请？',
    excerpt: '原会话引用的文档版本已失效，收藏内容暂不可用。',
    savedAt: '2026-11-08 09:20',
    valid: false,
    invalidReason: '关联会话或文档版本已失效',
  },
]

export const PREVIEW_PROFILE: PreviewProfile = {
  nickname: '预览同学',
  username: 'preview-user',
  identityLabel: '本科生',
  studentNo: '2026····07',
  department: '示例学院',
  email: 'preview@example.invalid',
  notifications: true,
}

export function findTopic(topicId?: string | null): Topic | undefined {
  return TOPICS.find((topic) => topic.id === topicId)
}

export function topicName(topicId?: string | null): string {
  return findTopic(topicId)?.name ?? '综合咨询'
}

export function findDocument(documentId?: string | null): KbDocument | undefined {
  return PREVIEW_DOCUMENTS.find((document) => document.id === documentId)
}

export function cloneSessions(): ChatSession[] {
  return PREVIEW_SESSIONS.map((session) => ({
    ...session,
    messages: session.messages.map((message: ChatMessage) => ({
      ...message,
      citations: message.citations?.map((citation) => ({ ...citation })) ?? [],
      stages: message.stages?.map((stage) => ({ ...stage })) ?? [],
    })),
  }))
}
