# 第三批正式归档（`batch3-agent`）合并排除明细与废止证据说明

本文件合并 S1（图书馆+就业，原 29 份候选的未纳入明细）与 S2（学工/保卫/财务/招生/教务替代渠道，原 77 份候选的未纳入明细）两路临时交付的 `notes.md` 原文内容（保留全部完整 URL 与原因，原 notes 内部“第 X 节”交叉引用请对照本文件对应大节内原编号小节），并补充本次正式归档阶段的交叉去重、4 份失效补贴办法剔除、`batch2-incc-11` #7/#10 废止证据与教务处新旧域名说明。

## 1. S1 排除明细（图书馆 + 就业片区，原文完整并入）

### 未纳入项与抓取质量说明（图书馆 + 就业片区）

生成时间：2026-12-28 23:41:25（Asia/Shanghai，UTC+8）

本文件只记录被排除或未纳入的资料与链接，均**未**写入 `catalog.csv` 和 `files/`。链接中的个人手机号已脱敏展示。

#### 1. 与既有 148 份语料查重结果

- 基线来源：`git show origin/main:` 读取的三份 `catalog.csv`——`dgut-official`（77 条，24 列）、`batch2-DGLZR`（57 条，15 列）、`batch2-incc-11`（14 条，15 列），合计 **148** 条，按 `utf-8-sig` 解码。
- 比对键：① `SHA256`（文件原始字节哈希）；② 规范化 URL（协议/主机小写、去 fragment，并同时做精确串与去 query 两种比对，覆盖 `附件地址`/`附件下载URL`/`来源页面`）；③ 规范化标题（去首尾空白、标点、`【东莞市】`类前缀后比对）。
- 结果：本批入选 **29** 份与 148 份在 SHA256、附件/来源 URL、规范化标题三个维度 **重复均为 0**；批内 29 份之间同三项重复也均为 **0**。抓取候选复核过程中亦未发现命中 148 份基线的重复项（0 条因 148 查重剔除）。

#### 2. 隐私红线剔除（含个人手机号）

- 共剔除 **3** 份（2 份 HTML 正文、1 份 PDF 手册）；校验位有效的 18 位身份证号在候选正文中命中 **0** 次。
  - `关于做好2021年“三支一扶”工作的通知` — https://job.dgut.edu.cn/xxzx/inform/1f5lgjm04d78v.xhtml ：正文末段联系人李春志个人手机号 135****9795，排除。
  - `用人单位常见咨询问题汇总` — https://job.dgut.edu.cn/jyzd/question/1iss82fc36nlj.xhtml ：正文含11位手机号 198****7355，排除。
  - `机械工程学院学生办事操作指南`（41 页 PDF）— https://jxx.dgut.edu.cn/__local/5/C9/7D/DB857CD4ACEC447EC8F9FB64A45_2DF27924_42BE5B.pdf ：含 2 个个人手机号（`137****0093`、`137****1608`），且为日常请假/教务/就业混合的综合学生手册（就业流程图仅第 31–33 页约 3 页），双重原因排除。
- 保留项中凡出现 `0769-...`、`020-...` 或校内办公座机号码，均属于公开办公座机，已在 `备注` 统一注明“含公开办公电话”。

#### 3. 扫描件 / 无文本层 PDF 剔除

- `CNKI总库升级-使用指南（2024）.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20241012/1728719113179025016.pdf （来源页 https://lib.dgut.edu.cn/info/71619.jspx ）：下载字节 2,449,961 B，共 7 页，但 `pypdf` 逐页抽取非空白字符数为 **0**、中文字符数为 **0**，判定为纯图片扫描件，按要求**不做 OCR、不纳入**。
- 累计经过 `pypdf` 实测下载的 PDF 共 13 个（含上述扫描件），最终入选 4 个；其余未纳入 PDF 明细见下：
  - `纬度学术资源使用指南.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20240409/1712651585552096484.pdf ：10 页，中文 1222 字，中文占比 0.743；挂载页为已过试用期的试用数据库（标注试用期至 2024/2025 年），避免过期试用资源指南挤占正式语料。
  - `2024【HimmPat】分析操作手册（新版本）.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20241029/1730191775248094816.pdf ：70 页，中文 9204 字，中文占比 0.495；中文字符占非空白比例为 0.495（未达 >0.5 红线）。
  - `壹专利操作手册.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20240325/1711350914769074310.pdf ：77 页，中文 10077 字，中文占比 0.483；挂载页为已过试用期的试用数据库（标注试用期至 2024/2025 年），避免过期试用资源指南挤占正式语料。
  - `壹专利IP账号-CARSI用户资源访问指南.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20240325/1711351110921013543.pdf ：3 页，中文 356 字，中文占比 0.673；挂载页为已过试用期的试用数据库（标注试用期至 2024/2025 年），避免过期试用资源指南挤占正式语料。
  - `星火科研助手使用说明2025.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20250318/1742264812623089063.pdf ：8 页，中文 940 字，中文占比 0.810；挂载页为已过试用期的试用数据库（标注试用期至 2024/2025 年），避免过期试用资源指南挤占正式语料。
  - `Kopernio-详细操作版.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20210424/1619233823440087195.pdf ：15 页，中文 370 字，中文占比 0.543；2020 年浏览器插件宣传/操作材料（来源页为资讯宣传标题），工具版本时效较旧。
  - `东莞理工学院CNKI知网资源介绍（2024）.pdf` — https://lib.dgut.edu.cn/uploads/1/file/20241012/1728718473654014772.pdf ：10 页，中文 3965 字，中文占比 0.735；内容为各子库出版量/收录年限等产品说明汇编，非管理办法或操作指南（虽有文本层，按内容性质不收）。

#### 4. 标题硬排除：名单 / 公示 / 获奖 / 候选人等

- 在已抓取的详情页候选集中，标题命中 `名单|公示|拟聘|拟录用|拟录取|获奖|候选人|成绩公示|分数线` 且未计入其他先行隐私类别的共 **12** 个（互不重叠计数）：
  - 东莞理工学院2021年应届毕业生到国家（地方）基层项目就业奖励拟发放人员名单公示 — https://job.dgut.edu.cn/zlxz/1fhsdm41qcd2j.xhtml
  - 东莞理工学院2022届毕业生求职创业补贴拟发放人员名单公示 — https://job.dgut.edu.cn/zlxz/1fhsfnbipra8h.xhtml
  - 2020届毕业生求职创业补贴发放公布名单 — https://job.dgut.edu.cn/zlxz/1eq7e8v6586ul.xhtml
  - 关于2022届毕业生基层就业奖励名单的公示 — https://job.dgut.edu.cn/xxzx/inform/1gf29cqf5a1o7.xhtml
  - 第二届全国大学生职业规划大赛东莞理工学院优秀组织单位和优秀指导老师公示 — https://job.dgut.edu.cn/xxzx/inform/1j10h9jprjbui.xhtml
  - 全国首届大学生职业规划大赛东莞理工学院优秀组织单位和优秀指导老师公示 — https://job.dgut.edu.cn/xxzx/inform/1i13u65c8hs7d.xhtml
  - 关于2023届毕业生基层就业奖励名单的公示 — https://job.dgut.edu.cn/xxzx/inform/1hf3sik6ach5c.xhtml
  - 采购项目中标公示（东莞理工学院2023级学生就业学习平台服务采购项目） — https://job.dgut.edu.cn/xxzx/inform/1h8ln8rl0elv2.xhtml
  - 采购项目中标公示（东莞理工学院2023年就业系统审批推送逻辑与数据导出优化升级服务采购项目） — https://job.dgut.edu.cn/xxzx/inform/1h4l90en9r5d6.xhtml
  - 采购项目中标公示（东莞理工学院2024届毕业生资源信息手册设计与制作服务采购项目） — https://job.dgut.edu.cn/xxzx/inform/1h3rcv8tr63nq.xhtml
  - 采购项目中标公示（东莞理工学院2023届毕业生就业质量报告调研与编制服务采购项目） — https://job.dgut.edu.cn/xxzx/inform/1h3rcjuobfarp.xhtml
  - 关于2023届毕业生基层就业奖励名单的公示 — https://jcxy.dgut.edu.cn/info/1316/2002.htm

#### 5. 空白表单 / 模板 / 联系汇总表 / 毕业生资源信息表页面

- 页面级未纳入 **15** 个（标题为申请表/登记汇总表/资源信息表/联系人表等，未与上一节名单公示重复计数）：
  - 东莞理工学院2021届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1ej25sn0eockq.xhtml
  - 2020届毕业生信息资源简表 — https://job.dgut.edu.cn/zlxz/1dmnudduoniqd.xhtml
  - 2019届毕业生资源信息 — https://job.dgut.edu.cn/zlxz/1dljqe58fg9s7.xhtml
  - 东莞理工学院2018届毕业生资源信息 — https://job.dgut.edu.cn/zlxz/1dljpngk1o6fm.xhtml
  - 东莞理工学院2027届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1k0a1n76hf05r.xhtml
  - 东莞理工学院2027届毕业生资源信息介绍 — https://job.dgut.edu.cn/zlxz/1k0a0s6l66j0k.xhtml
  - 东莞理工学院2027届毕业生就业工作人员联系汇总表 — https://job.dgut.edu.cn/zlxz/1k09umijjf7um.xhtml
  - 东莞理工学院2026届毕业生就业工作人员联系汇总表 — https://job.dgut.edu.cn/zlxz/1j4cdpmmirtse.xhtml
  - 东莞理工学院2026届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1j4cd2sbkrar5.xhtml
  - 东莞理工学院2025届毕业生就业工作人员联系表 — https://job.dgut.edu.cn/zlxz/1i6h858gede8d.xhtml
  - 东莞理工学院2025届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1i6h8371rsl0h.xhtml
  - 东莞理工学院2024届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1h38masul5t5d.xhtml
  - 东莞理工学院2024届毕业生就业工作人员联系汇总表 — https://job.dgut.edu.cn/zlxz/1h38m8a7cs6q8.xhtml
  - 东莞理工学院2023届毕业生就业工作人员联系表 — https://job.dgut.edu.cn/zlxz/1gcb0qqnnj39e.xhtml
  - 东莞理工学院2023届毕业生资源信息表 — https://job.dgut.edu.cn/zlxz/1gcb0t3r0m8um.xhtml
- 此外，从正文页面上看到但**未下载**的表单/旧格式附件（仅作备选线索记录，不进 files）：
  - 毕业年度困难高校毕业生求职创业补贴申请表.doc（空白申请表 + 旧.doc格式） — https://job.dgut.edu.cn/zcfg/resource/58c873bd998939a43784d561fb909380.doc
  - 小微企业招用应届高校毕业生社会保险补贴申领表.doc（空白申领表 + 旧.doc格式） — https://job.dgut.edu.cn/zcfg/resource/ae3a4476dc82f9b13ee9c28caacb7efb.doc
  - 普通高等学校应届毕业生告知承诺书.doc（空白承诺书 + 旧.doc格式） — https://job.dgut.edu.cn/zcfg/resource/a058375411a0b2ec324e7ed610644c2a.doc
  - 电子就业协议上报操作（院校端）.doc（旧.doc二进制格式不在本批 pdf/docx/pptx/html 原始格式范围内） — https://job.dgut.edu.cn/zlxz/resource/cad0ed0ff23cf2ed31ca3a2143cd2b5b.doc
  - 20201006校园招聘流程.doc（旧.doc格式；被3个办事流程页重复挂载，且页面正文为图片） — https://job.dgut.edu.cn/bslc/resource/1663f0bfc6f9e84e4cada709f686478f.doc
  - 收录引用检索委托单2023.doc（委托表单 + 旧.doc格式） — https://lib.dgut.edu.cn/uploads/1/file/20231114/1699950569292047136.doc
  - 2026届毕业生离校退宿检查表（本科生）.doc（检查表 + 旧.doc格式；2026离校HTML正文仍保留） — https://xsc.dgut.edu.cn/bgfw/tzgg/resource/2d6d24aaded142f3ca0655be9d3d7681.doc
  - 2026届毕业生离校手续办理一览表.doc（表单 + 旧.doc格式） — https://xsc.dgut.edu.cn/bgfw/tzgg/resource/75194077a7fc5e67c99a2d0cf9c23f1b.doc

#### 6. 企业招聘公告、招聘会/宣讲会/供需见面会邀请与新闻通知、采购与赛事活动排除

- 本批已抓取详情页中按标题性质归入此类（招聘邀请函、参会通知、招聘会新闻、采购询价/中标、大赛活动、导师选聘、宣讲培训新闻等）排除 **31** 个（不与名单公示、表单页、隐私剔除重复计数）：
  - 东莞理工学院校园招聘企业操作流程 — https://job.dgut.edu.cn/zlxz/1hpd8d2up70t5.xhtml
  - 东莞理工学院2023届毕业生就业质量报告调研与编制服务采购项目询价通知书 — https://job.dgut.edu.cn/xxzx/inform/1h2fkd7vfhp88.xhtml
  - 东莞理工学院2024届毕业生资源信息手册设计与制作服务采购项目询价通知书 — https://job.dgut.edu.cn/xxzx/inform/1h2fk38fkvrs.xhtml
  - 恢复线下|东莞地区专场招聘会邀请函 — https://job.dgut.edu.cn/xxzx/inform/1goq1bo3m34oc.xhtml
  - 关于延期举办广东省2023届普通高校毕业生供需见面活动东莞地区专场的通知 — https://job.dgut.edu.cn/xxzx/inform/1gi0887na7lsc.xhtml
  - 关于开展2023届毕业生秋季校园招聘活动的通知 — https://job.dgut.edu.cn/xxzx/inform/1gcboiksmg406.xhtml
  - 广东省2022届普通高校毕业生系列供需见面活动21地市区域系列大型公益网络招聘活动​——东莞专场邀请函 — https://job.dgut.edu.cn/xxzx/inform/1fsnasd1g47b9.xhtml
  - 关于开展2022年春季学期校园招聘活动的通知 — https://job.dgut.edu.cn/xxzx/inform/1fsna4rqgqvo6.xhtml
  - 广东省2022届普通高校毕业生供需见面活动东莞地区专场邀请函 — https://job.dgut.edu.cn/xxzx/inform/1fi8fql1tr4h2.xhtml
  - 东莞理工学院2022届毕业生校园招聘活动邀请函 — https://job.dgut.edu.cn/xxzx/inform/1ffecshn5fomk.xhtml
  - 疫情防控常态化下线下校园招聘会用人单位参会须知 — https://job.dgut.edu.cn/xxzx/inform/1f0q0kvv8nf6h.xhtml
  - 关于举办我校2020-2021学年 大学生职业生涯规划比赛的通知 — https://job.dgut.edu.cn/xxzx/inform/1eu0c4ulchmb2.xhtml
  - 广东省2021届普通高校毕业生供需见面活动东莞地区专场邀请函​ — https://job.dgut.edu.cn/xxzx/inform/1emhebg8o7orp.xhtml
  - 邀请函 | 东城街道“国企+名企”专场2020年高校毕业生线下招聘会 — https://job.dgut.edu.cn/xxzx/inform/1ecrqb36s8tv2.xhtml
  - 邀请函|东城街道“国企+名企”专场2020年高校毕业生线下招聘会 — https://job.dgut.edu.cn/xxzx/inform/1ecpegqne5sns.xhtml
  - 东莞理工学院校园招聘操作流程（2026年8月更新） — https://job.dgut.edu.cn/bslc/1k15ip3824f7k.xhtml
  - 东莞理工学院校园招聘操作流程 — https://job.dgut.edu.cn/bslc/1ffho1fh1dujq.xhtml
  - 校园招聘会参会流程 — https://job.dgut.edu.cn/bslc/1ek5bf38mnoss.xhtml
  - 校园宣讲会申请流程 — https://job.dgut.edu.cn/bslc/1ek5bec7thlsp.xhtml
  - 招聘信息发布流程 — https://job.dgut.edu.cn/bslc/1ek5bd2cos1f4.xhtml
  - 关于开展2024届毕业生秋季校园招聘活动的通知 — https://job.dgut.edu.cn/xxzx/inform/1h94kovd3m9m2.xhtml
  - 东莞理工学院2023级学生就业学习平台服务采购项目询价通知书 — https://job.dgut.edu.cn/xxzx/inform/1h595ploni5gf.xhtml
  - 东莞理工学院2023年就业系统审批推送逻辑与数据导出优化升级服务采购项目询价通知书 — https://job.dgut.edu.cn/xxzx/inform/1h3rd8lpf543i.xhtml
  - “就业集市”服务多！这里的毕业生“赶集”忙 — https://job.dgut.edu.cn/xxzx/inform/1h1j54h7cjva8.shtml
  - 关于开展东莞理工学院生涯教育与就业指导导师选聘工作的通知 — https://jcxy.dgut.edu.cn/info/1316/18112.htm
  - 东莞理工学院2025年春季学期系列专场招聘活动 — https://jcxy.dgut.edu.cn/info/1316/15982.htm
  - 东莞理工学院2025年春季学期系列专场招聘活动 莞城校区 专场 — https://jcxy.dgut.edu.cn/info/1316/15952.htm
  - 用人单位邀请函丨东莞理工学院春季学期专场招聘会 — https://jcxy.dgut.edu.cn/info/1316/2502.htm
  - 关于开展2024年春季学期校园招聘活动的通知 — https://jcxy.dgut.edu.cn/info/1316/2462.htm
  - 首届全国大学生职业规划大赛东莞理工学院选拔赛正式启动 — https://jcxy.dgut.edu.cn/info/1316/2012.htm
  - 用人单位邀请函丨广东省2024届普通高校毕业生系列供需见面活动——东莞地区专场 — https://jcxy.dgut.edu.cn/info/1316/1762.htm

#### 7. 图片型 HTML 正文（HTML 中文字符 <300，无法作为可读文本层正文）

- 归入此类未纳入详情页共 **43** 个（已排除前面标题黑名单类别）。其中**政策法规/办事流程整页贴图**尤其可惜，列出明确政策类页面如下：
  - 普通高校学生自主创业政策公告 — https://job.dgut.edu.cn/zcfg/1g0ekhghkh1im.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 关于印发《2022年广东省高校毕业生就业创业十大行动方案》的通知 — https://job.dgut.edu.cn/zcfg/1g0b6btoebd19.xhtml （正文大图 11 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 关于印发《2021年广东省高校毕业生就业创业十大行动方案》的通知 — https://job.dgut.edu.cn/zcfg/1g06smqbstjrs.xhtml （正文大图 12 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 图解《2026年广东省高校毕业生就业创业十大行动方案》（2026年6月更新） — https://job.dgut.edu.cn/zcfg/1jq6bq593osg8.xhtml （正文大图 1 张，HTML 抽取中文 6 字；纯图片政策不伪造文本、不 OCR）
  - 图解《广东省“三支一扶”高校毕业生国家助学贷款代偿办法》（2024年12月--2029年12月） — https://job.dgut.edu.cn/zcfg/1iul2t6898mds.xhtml （正文大图 1 张，HTML 抽取中文 124 字；纯图片政策不伪造文本、不 OCR）
  - 高校毕业生等青年就业创业政策汇编（2024年） — https://job.dgut.edu.cn/zcfg/1iulfhru1k8b3.xhtml （正文大图 1 张，HTML 抽取中文 26 字；纯图片政策不伪造文本、不 OCR）
  - 《东莞市创新人才引进培养暂行办法》(东人社发〔2022〕18号) — https://job.dgut.edu.cn/zcfg/1g2odvr81gak1.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - ​《东莞市本科生引进培养暂行办法》（东人社发〔2022〕17号） — https://job.dgut.edu.cn/zcfg/1g2odpbhpqafu.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 普通高校毕业生基层就业政策公告 — https://job.dgut.edu.cn/zcfg/1g0ekj7flr06p.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 普通高校学生应征入伍政策公告 — https://job.dgut.edu.cn/zcfg/1g0ekikr372f0.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 普通高校毕业生就业服务公告 — https://job.dgut.edu.cn/zcfg/1g0eki39iu767.xhtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
  - 【东莞市】关于明确新疆、西藏等高原边远艰苦地区服役的义务兵家庭优待金发放标准的通知 — https://job.dgut.edu.cn/zcfg/1e4qcosqt6kia.shtml （正文大图 1 张，HTML 抽取中文 0 字；纯图片政策不伪造文本、不 OCR）
- 其余归入图片/短正文类别的页面（如图片型资源信息表、联系人图片页、正文不足 300 中文字的短通知等）：
  - 其余 31 条概览：2023-2024第二学期就业指导课任课教师教学大纲（https://job.dgut.edu.cn/zlxz/1hqr5di87trg0.xhtml）；2022-2023第二学期就业指导课任课教师教学大纲（https://job.dgut.edu.cn/zlxz/1h0h83dk4ghpq.xhtml）；东莞理工学院2021届毕业生就业工作联系人（https://job.dgut.edu.cn/zlxz/1ej25vhqvqag6.xhtml）；2020-2021学年第一学期《就业指导》任课教师大纲（https://job.dgut.edu.cn/zlxz/1eke2i10cl074.xhtml）；2019-2020学年第二学期《就业指导》课任课教师教学（https://job.dgut.edu.cn/zlxz/1e709r0f3seom.xhtml）；电子就业协议书操作说明（院校端）（https://job.dgut.edu.cn/zlxz/1dp8edshe4i5j.xhtml）；2019-2020学年第一学期《就业指导》课任课教师教学（https://job.dgut.edu.cn/zlxz/1dn94919lsum8.xhtml）；2019届毕业生网上办理改派操作指南（https://job.dgut.edu.cn/zlxz/1dljq8p1pfjpn.xhtml）；档案和户口是一回事吗？（https://job.dgut.edu.cn/jyzd/question/1dljr04if5a30.xhtml）；东莞理工学院就业指导与服务中心办邮箱是多少？（https://job.dgut.edu.cn/answer/1dljp6o7kg7cg.xhtml）；【东莞市】东莞市人力资源局创业场地租金补贴办法（https://job.dgut.edu.cn/cyzd/1e5fg9vn6sf4h.xhtml）；【东莞市】东莞市人力资源局创业带动就业补贴办法（https://job.dgut.edu.cn/cyzd/1e5fh0vcho1j0.xhtml）；【东莞市】东莞市人力资源和社会保障局一次性创业资助办法（https://job.dgut.edu.cn/cyzd/1e5fifgq14ods.xhtml）；海南省2018年省外高校毕业生接收函（https://job.dgut.edu.cn/zcfg/1e4qcpboqq7j4.shtml）；深圳市人力资源和社会保障局关于做好我市毕业生接收工作有关（https://job.dgut.edu.cn/zcfg/1e4qcpbp859qu.shtml） ……

#### 8. 内容重叠、历史过时或非规则正文（候选池剩余项）

- 已抓取详情页中未被前述各类排除且未入选的剩余 **24** 个，典型原因及代表 URL：
  - 高校毕业生就业创业政策汇编（精简版） — https://job.dgut.edu.cn/zcfg/1e8r8q3i78bbl.xhtml （HTML中文 5626 字）
  - 关于开展2022届毕业生基层就业奖励申请工作的通知 — https://job.dgut.edu.cn/xxzx/inform/1gcblih7e76oh.xhtml （HTML中文 962 字）
  - 学生常见咨询问题汇总 — https://job.dgut.edu.cn/answer/1iss73h5nm3hf.xhtml （HTML中文 331 字）
  - 求职前的资料准备 — https://job.dgut.edu.cn/jyzd/msjq/1dljt3usioorl.xhtml （HTML中文 414 字）
  - 【东莞市】东莞市人力资源局高校毕业生自主创业社会保险补贴办法 — https://job.dgut.edu.cn/zcfg/1e4qcpbmn3ieb.shtml （HTML中文 1270 字）
  - 【东莞市】东莞市人力资源局普通高等学校及职业院校在校生自主参训补贴办法 — https://job.dgut.edu.cn/zcfg/1e4qcpbn52h96.shtml （HTML中文 869 字）
  - 西藏自治区教育厅关于接收2018年区外普通高等学校毕业生来藏就业有关事项的函 — https://job.dgut.edu.cn/zcfg/1e4qcpbo6b5jf.shtml （HTML中文 1090 字）
  - 教育部关于做好 2019 届全国普通高等学校 毕业生就业创业工作的通知 — https://job.dgut.edu.cn/zcfg/1e4qcpbpo2tt5.shtml （HTML中文 3357 字）
  - 关于做好我校2020年毕业生就业方案和就业信息报送工作的通知 — https://job.dgut.edu.cn/xxzx/inform/1e8644d286g42.xhtml （HTML中文 2240 字）
  - 馆藏情况 — https://lib.dgut.edu.cn/node/620.jspx （HTML中文 316 字）
  - 移动图书馆 — https://lib.dgut.edu.cn/node/622.jspx （HTML中文 347 字）
  - 科技查新 — https://lib.dgut.edu.cn/node/627.jspx （HTML中文 642 字）
  - 参考咨询联盟 — https://lib.dgut.edu.cn/node/658.jspx （HTML中文 332 字）
  - 中国图书馆分类法 — https://lib.dgut.edu.cn/node/702.jspx （HTML中文 1455 字）
  - 评议中心简介 — https://lib.dgut.edu.cn/node/703.jspx （HTML中文 370 字）
  - 开放时间 — https://lib.dgut.edu.cn/node/708.jspx （HTML中文 352 字）
  - 求是读书计划 — https://lib.dgut.edu.cn/node/715.jspx （HTML中文 1373 字）
  - 党建版“超星歌德电子书借阅机”入驻图书馆啦 — https://lib.dgut.edu.cn/info/72016.jspx （HTML中文 755 字）
  - 找本书干货食用——秒变资源利用高手 — https://lib.dgut.edu.cn/info/71848.jspx （HTML中文 601 字）
  - 图书馆毕业离校指南 — https://lib.dgut.edu.cn/info/72215.jspx （HTML中文 419 字）
  - 如何在校外访问学校图书馆数字资源 — https://lib.dgut.edu.cn/info/71710.jspx （HTML中文 316 字）
  - 开通“找本书”图书荐购系统服务 — https://lib.dgut.edu.cn/info/71867.jspx （HTML中文 375 字）
  - 我校荣获“广东省高校毕业生就业创业工作示范单位” — https://jcxy.dgut.edu.cn/info/1316/1992.htm （HTML中文 582 字）
  - 部门职责 — https://jcxy.dgut.edu.cn/bmjjlj/bmzz.htm （HTML中文 509 字）
- 其他已明确核实的重叠/内容取舍说明（部分属上面已入选页面的备选版本）：
  - `图书馆毕业离校指南`（HTML，2023-05-25）https://lib.dgut.edu.cn/info/72215.jspx ：正文与已入选的 2025 落款 DOCX《2025届毕业生离校图书清还指引》章节和措辞实质重复，保留更新的 DOCX，不重复收 HTML。
  - `移动图书馆`（node/622）与 `移动图书馆（超星）`（info/72231）：保留内容更全、含续借/文献传递步骤的后一页 HTML；`开放时间`（node/708）与 `开馆时间`（node/619）主题重叠且中文字符占比 49.2%，只保留信息更全的 `开馆时间`；`如何在校外访问学校图书馆数字资源`（info/71710）与 `校外访问`（node/637）重叠，保留后者完整版。
  - `科技查新`（node/627，HTML 中文约 646 字）：正文主要是校外合作查新站暂停受理后的外馆地址/电话目录，本馆操作条款少，故不作为本馆规则正文收录。
  - `高校毕业生就业创业政策汇编（精简版）`（2020-08-10）与 `关于做好我校2020年毕业生就业方案和就业信息报送工作的通知`（2020-05-13）：前者含多项 2020 年到期旧口径，后者为 2020 届旧报到证/就业方案口径且已被 2026 届离校与去向登记通知覆盖，为避免问答误导未收。
  - `求职前的资料准备`（2019）与 `档案和户口是一回事吗？`（118 中文字）：前者偏通用求职建议而非政策/办事规则，后者 HTML 正文不足 300 中文字，均未收。
  - 图书馆馆际互借专页 `https://lib.dgut.edu.cn/node/623.jspx`：HTML 正文仅约百字简介，不满足 HTML ≥300 中文字门槛，未单独收录（文献传递与互借规则由读秀服务说明和电子资源细则覆盖）。

#### 9. 域名外链接、不可达与访问受限记录

- `401 / 403 / 验证码 / 跳转登录`：**0 次**（未遇到，也未做任何绕过）。网络超时重试：**0 次**。
- HTTP 404 共 **5** 次（详见下方），均未收入：
  - http://xsc.dgut.edu.cn/job/ 与 https://xsc.dgut.edu.cn/job/ ：就业网首页标注的“旧网站入口”实测 404。
  - http://xsc.dgut.edu.cn/job/xzzq/resource/1fa08ee351184f5a1ade8cf723a0d630.pdf ：详情页挂载的《2019届毕业生网上办理改派操作指南.pdf》，下载实测 404（死链），故无法做文本层校验、未收。
  - http://xsc.dgut.edu.cn/job/zcfg/resource/affe7f20a377767d6981c81fb7eaeb84.pdf ：深圳人社毕业生接收通知附件 PDF 实测 404，未收。
  - https://job.dgut.edu.cn/zcfg/1e5fg9vn6sf4h.xhtml ：将创业指导栏目文章 ID 误拼到政策法规目录路径的探测请求 404，正式抓取均从列表页真实 `<a href>` 获取，该错误地址未纳入。
- 非 `*.dgut.edu.cn` 外部附件/外链按纪律不下载：
  - 非 *.dgut.edu.cn 的外部IP下载地址（自主创业社保补贴申领表），不跟随下载 — http://219.130.55.157/download15/index.htm
  - 非 *.dgut.edu.cn 的外部IP下载地址（灵活就业补贴申领表），不跟随下载 — http://219.130.55.157/download28/index.htm
  - 外链到微信公众号文章而非学校域名附件直链，未跟随下载 — https://mp.weixin.qq.com/s?__biz=MzI2MjIwNzg3MQ==（jcxy 2024春季校园招聘通知内附件链接）
  - 另有个别政策解读页附有指向 `hrss.gd.gov.cn` 等外部政府站的“政策原文”链接：本批只收 `*.dgut.edu.cn` 上的完整可读 HTML 正文，不跨站抓取外部网页。
- `.doc`（旧 Word 二进制）未作为本批 `原始格式` 收录：任务给定的 `原始格式` 枚举为 `pdf/docx/pptx/html`，且多数 `.doc` 为空白申请表/承诺书，故未强行转后缀或伪造。

#### 10. HTML 正文保存与建议转 PDF 说明

- 本批 HTML 候选保存的是服务器返回的**完整原始 HTML 字节**，未删改内容、未改扩展名冒充 PDF；`附件下载URL` 填同一网页 URL，并在备注注明 `HTML正文同源URL`。`SHA256` 与 `文件大小KB` 均按保存的原始 HTML 字节计算。
- `文本层情况` 中的中文字数与占比是从原始 HTML 解析出正文容器（图书馆 `div.art` 或数据库正文 `dl`、就业网 `.article-content`、就业服务中心 `.v_news_content`、学工部 `.newsContent`），并剥离 `script/style/nav`、页眉页脚及分享组件后统计的。
- 后续若需把 HTML 转为 PDF 入库：建议使用 Chromium 无头打印（按正文容器裁剪或注入仅保留正文的 CSS、开启背景图形），页脚附加来源 URL 与采集日期；**转换后必须重新计算文件字节 SHA256 与大小，更新 `原始格式=pdf`、`文件大小KB`、`SHA256`，并用 `pypdf` 重新做文本层、隐私和 148+本批查重**。切勿保留原 HTML 的 SHA256。

## 2. S2 排除明细（学工 / 保卫 / 财务 / 招生 / 教务替代渠道，原文完整并入）

### CampusQA-RAG 临时语料批次 A2：排除与核验 notes

- 采集与请求窗口：约 `2026-12-28 23:20` 至 `2026-12-28 23:41:05`（Asia/Shanghai，UTC+8）；日志记录请求 `249` 次（不含极少量首页结构探针的重复缓存读取）。说明文档生成于 `2026-12-28 23:50:29 +0800`。
- 边界：全部产物仅写入 `C:\Users\ASUS\AppData\Local\Temp\corpus-agent-s2\`；抓取脚本与缓存放于同级 `corpus-agent-s2-work\`；仓库 `D:\课程作业\软件项目实践\CampusQA-RAG` 仅用 `git show origin/main:...` 与 `git ls-tree` 只读查重，未修改工作区、未 commit/push。
- 礼貌与边界纪律：各域名请求间隔 ≥1.25 秒，普通超时 15 秒、超时最多重试 1 次，普通 Chrome UA；遇到 403 立即记录跳过，不更换代理、不绕过 WAF、不登录内网。

#### 1. 正文候选 URL 排除分类计数（互斥、可复算）

统计池口径：本轮各真实栏目 1～3 页列表解析出的详情 URL（规范化 `xsc` 的 http/https 差异）与补充检索/主站汇编详情 URL 取并集去重，共 **359** 个 URL。其中 **76** 个唯一来源页面对应产出本批 77 份文件（`2026年本科新生缴费须知`同一来源页同时产出 HTML 正文 1 份和其 PDF 附件正文 1 份），其余 **283** 个未收 URL 按主因互斥归入下表（合计严格等于 283）。

| 排除主因类别 | URL 数 | 代表例（每类最多2例） |
| --- | --- | --- |
| 择优未收备选（与已收制度重叠、偏内部管理、时间戳疑迁移或次要旧指引） | 71 | 广东省本专科学生资助政策简介（2023年6月）：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/guojiazhengce/1icnfkfon1ib2.xhtml><br>广东省本专科学生资助政策简介（2022年3月）：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/guojiazhengce/1icnfj2drsiq1.xhtml> |
| 新闻通稿/招聘/风采/考试考务与日常事务通知 | 69 | 【国奖风采，榜样力量】青春无限好，奋斗正当时——化学工程与能源技术学院胡嘉漫：<https://xsc.dgut.edu.cn/xueshengzizhu/jzxj/guojiajiangzhuxuejin/1id3l8mbe4ja.xhtml><br>【国奖风采，榜样力量】用汗水换来的喜悦最精彩——电子工程与智能化学院邱俊铭：<https://xsc.dgut.edu.cn/xueshengzizhu/jzxj/guojiajiangzhuxuejin/1id3l7vas1tk0.xhtml> |
| 已知旧版/旧年度口径过时（质量优先替代） | 35 | 东莞理工学院优秀学生奖学金评定办法：<https://xsc.dgut.edu.cn/xsgl/gzzd/1alp6tudk88mm.xhtml><br>东莞理工学院先进班集体、优秀大学生标兵、优秀大学生、优秀学生干部评选办法：<https://xsc.dgut.edu.cn/xsgl/gzzd/1alp66a6bqgvj.xhtml> |
| 名单/公示/获奖/成绩及录取类（标题或内容红线） | 25 | 2020年国家奖学金获奖学生风采展（五）：<https://xsc.dgut.edu.cn/xueshengzizhu/jzxj/guojiajiangzhuxuejin/1icndootool9c.xhtml><br>2020年国家奖学金获奖学生风采展（四）：<https://xsc.dgut.edu.cn/xueshengzizhu/jzxj/guojiajiangzhuxuejin/1icndo249ublf.xhtml> |
| 批内同题/同正文重复（跨栏目或跨站仅留一稿） | 21 | 东莞理工学院家庭经济困难学生认定工作实施办法：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/xuexiaozhengce/1j96cusce26fk.xhtml><br>​东莞理工学院勤工助学管理办法：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/xuexiaozhengce/1icnenq7u4uu8.xhtml> |
| 空白表单/审批表/登记表/模板类 | 13 | 东莞理工学院勤工助学申请表：<https://bwc.dgut.edu.cn/info/1068/5737.htm><br>退伍复学学生免修公共体育、军事技能和军事理论课申请表：<https://bwc.dgut.edu.cn/info/1068/5417.htm> |
| 职工内部财务事务流程/税务公式或短页（非学生缴费制度） | 13 | 工资薪金个人所得税计算公式：<https://cwc.dgut.edu.cn/info/1027/1322.htm><br>查询19-21年项目明细账（项目流水）流程：<https://cwc.dgut.edu.cn/info/1026/1312.htm> |
| 明文废止/试行期届满/明文自动失效 | 11 | 东莞理工学院学生资助工作实施办法：<https://xsc.dgut.edu.cn/xsgl/gzzd/1i0amvdcfmpcf.xhtml><br>东莞理工学院课程分数补偿管理办法（试行）：<https://jwb.dgut.edu.cn/info/1211/6621.htm> |
| HTML正文不足300字或正文为图片流程（不OCR） | 9 | 东莞理工学院学生工作管理系统勤工助学功能模块操作指南（简易版）：<https://xsc.dgut.edu.cn/xueshengzizhu/qgzx/1icnbqj7oatdu.xhtml><br>学生心理咨询工作流程：<https://xsc.dgut.edu.cn/bgfw/bslc/1agtumi7m3fp2.shtml> |
| 基线重复（SHA256/URL/规范化标题/资源签名） | 5 | 东莞理工学院安全管理工作规定：<https://bwc.dgut.edu.cn/info/1064/4517.htm><br>东莞理工学院大型活动安全管理规定：<https://bwc.dgut.edu.cn/info/1064/5477.htm> |
| 非目标制度正文（旧汇编/附件问答/链接说明/培训幻灯片） | 4 | 广东省高校学生资助政策热点问答：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/guojiazhengce/1icnf65vifis9.xhtml><br>东莞理工学院财务制度选编：<https://cwc.dgut.edu.cn/info/1027/1054.htm> |
| 非校级法规转载（国家法律/教育部规章/省条例） | 4 | 高等学校消防安全管理规定：<https://bwc.dgut.edu.cn/info/1063/2855.htm><br>中华人民共和国消防法：<https://bwc.dgut.edu.cn/info/1063/2853.htm> |
| 附件URL返回404且HTML无有效正文 | 2 | 财教〔2021〕310号财政部 教育部 人力资源社会保障部 退役军人部 中央军委国防动员部关于印发《学生资助资金管理办法》的通知：<https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/guojiazhengce/1icnfjnaan0sj.xhtml><br>生源地信用助学贷款政策：<https://xsc.dgut.edu.cn/xueshengzizhu/zxdk/daikuanzhiyin/1icncl3icbg66.xhtml> |
| 扫描件无文本层（pypdf抽取0中文字，不OCR） | 1 | 线上收费系统学生使用说明：<https://cwc.dgut.edu.cn/info/1040/1792.htm> |

**表内合计：283 个未收 URL。**

关于“择优未收备选”一类（71 条）的具体口径：主要是标题/结构看似办法但属于内部教师/项目治理重叠版本、旧政策简介、次要办事指引，或网页时间戳呈 `2017-12-05`/`2017-11` 批量迁移特征且无红头落款可校正的备选页；本批已有更新、落款更清楚的同类现行正文，质量优先不凑数。

##### 明文废止 / 自动失效 / 试行期届满的 11 份重点文件明细（对应上表该类 11 条）

| URL | 排除依据 |
| --- | --- |
| https://xsc.dgut.edu.cn/xsgl/gzzd/1i0amvdcfmpcf.xhtml | 被 2025《本科学生资助工作实施办法》明文废止：莞工学〔2021〕20号 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2682&wbnewsid=53642 | 被 2024《本科课程考核管理规定》明文废止：莞工〔2020〕100号 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=82682 | 2024学籍规定（莞工〔2024〕36号）已被 jwb 2026-09-11 新版学籍规定明文废止（同条还废止2021版莞工〔2021〕12号） |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2682&wbnewsid=53492 | 2020《普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号）已被 2026《学士学位授予工作细则》明文废止 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=54192 | 2019《本科学生辅修制管理办法》（莞工教〔2019〕238号）已被 2024《普通全日制本科生辅修制管理办法》明文废止 |
| https://jwb.dgut.edu.cn/info/1211/6651.htm | 正文明文写明《...课程免听、免修及分数补偿办法（试行）》（莞工教〔2022〕1号）已于2024年1月11日0时起自动失效 |
| https://jwb.dgut.edu.cn/info/1211/6621.htm | 《课程分数补偿管理办法（试行）》2023-05-06印发，附则试行两年，至2025-05已届满 |
| https://jwb.dgut.edu.cn/info/1211/6641.htm | 《全日制本科毕业生分段审核办法（试行）》（教务〔2022〕71号，2022-11-08）附则试行两年，已届满 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2682&wbnewsid=82592 | 《微专业建设与管理办法（试行）》（莞工教〔2024〕145号，2024-11-18）附则试行两年，截至采集日2026-12-28已届满 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2682&wbnewsid=53602 | 《通识教育课程模块建设专家小组组长遴选与管理办法（试行）》（莞工〔2021〕15号）附则试行4年，至2025年已届满 |
| https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=69642 | 《广东医科大学-东莞理工学院联合学士学位项目学生管理办法（试行）》（莞工〔2023〕55号）试行期两年已届满 |

##### 已知明文废止旧版中，基线 148 份已含旧件的替代提醒

只读 `git show` 抽取基线附件文本核对后确认，基线中下列文件本身属于已被新规则明文废止的旧版（本批**未**把这些旧件重复收录，而是收了现行替代新版，并在新件备注中写明替代关系；后续若并入主库建议同步清理或标记旧件）：

| 基线文件 | 基线版本 | 本批现行替代件 |
| --- | --- | --- |
| batch2-incc-11 `07_东莞理工学院普通全日制学生学士学位授予实施细则.docx` | 2020-11-06印发（莞工〔2020〕80号），已被2026细则明文废止 | A2批次 `东莞理工学院普通全日制本科生学士学位授予工作细则`（jwb，2026-09-11） |
| batch2-incc-11 `09_东莞理工学院本科学生辅修制管理办法.docx` | 旧辅修莞工教〔2019〕238号，已被2024办法明文废止 | `东莞理工学院普通全日制本科生辅修制管理办法`（jwb，2024-07-02） |
| batch2-incc-11 `10_东莞理工学院本科生课外实践学分管理办法（试行）.pdf` | 莞工〔2020〕66号，已被2024办法明文废止 | `东莞理工学院本科生课外实践学分管理办法`（www汇编红头，2024-04-28；规范化标题与基线仅差“（试行）”，属明文替代关系） |
| batch2-incc-11 `08_东莞理工学院课程免听、成绩认定和缓考的管理规定.docx` | 正文仍用教务处/早期学籍依据的早期版本 | `东莞理工学院本科生课程免听和缓考管理规定`（教务〔2024〕6号，2024-09-01；标题口径已调整） |

#### 2. 附件级与下载阶段核验计数（独立于上表 URL 口径，不与上表相加）

| 项目 | 数量 | 说明 |
| --- | --- | --- |
| 计划下载并实际尝试请求的附件 URL | 16 | 全部为官方 `*.dgut.edu.cn` 附件或内嵌 PDF URL |
| 附件 HTTP 404 | 2 | 见第3节 404 列表 |
| 成功下载并取得原文件字节 | 14 | 13 个 PDF + 1 个 DOCX |
| 成功下载后因质量红线剔除 | 2 | 1 个纯扫描 PDF（无文本层）+ 1 个培训PPT导出PDF（非制度条款且满页第三方模板水印） |
| 最终入库附件文件 | 12 | 11 PDF + 1 DOCX；与独立终检 `by_format` 一致 |
| 已剔除的空白表/审批表/模板类附件链接（未下载） | 15 | 跨候选页去重附件URL数；示例：附件2.东莞理工学院学生缓交学费住宿费申请表.xlsx；附件1.东莞理工学院会议费预算审批表.doc；附件2.东莞理工学院会议费决算表.doc；附件1.东莞理工学院接待审批表.doc；附件2.东莞理工学院接待清单.doc |
| 已识别的与基线同源/同URL附件链接（未下载） | 7 | 其中5个为2024三二分段简章页所挂附件（与基线资源哈希文件名完全一致，仅栏目路径前缀不同），另2个为保卫部安全管理规定/大型活动规定内嵌PDF |
| 外部非 `dgut.edu.cn` 域附件链接（按域边界未下载） | 1 | xsc 省级资助办法页外链至 `http://www.gd.gov.cn/attachment/0/605/605304/4850055.docx`；因该页 HTML 已含完整办法正文，改收 HTML |
| 含具名个人手机号/身份证而剔除的文件数 | 0 | 见第4节隐私专项说明 |

#### 3. 403 / 404 / 不可达与异常响应 URL 列表

**未恢复或按纪律跳过的状态码失败（3 个 URL）：**

1. `https://jwc.dgut.edu.cn/` — HTTP **403**（本任务实测 1 次，立即跳过；委派方已实测 `http://jwc.dgut.edu.cn/` 也是 403，故未再重复请求或绕过）。
2. `https://xsc.dgut.edu.cn/xueshengzizhu/zxdk/daikuanzhiyin/resource/69bb57655de64e5765a1a957dc062d46.pdf` — HTTP **404**（《生源地信用助学贷款政策》宣传PDF附件失效；页面正文仅为入口壳，未收）。
3. `https://xsc.dgut.edu.cn/xueshengzizhu/zzzc/guojiazhengce/resource/931ec89bb7ba198686384a752605b5b6.pdf` — HTTP **404**（财教〔2021〕310号 PDF 附件失效；HTML 壳无足够正文，未收）。

**非 403 的异常/可达性说明：**

- `https://cwc.dgut.edu.cn/system/_content/download.jsp?urltype=news.DownloadAttachUrl&owner=1541915422&wbfileid=CDEA5F09B21502ECB6FFB1B7FBA34E0E`：实测对该完整链接返回 HTTP 200，但响应体是 3831 字节的 HTML 包装页（`<!DOCTYPE` 开头）而非 PDF 文件。未做会话绕过；改用页面源码公开的 `__local` 内嵌 PDF URL 下载到原文件，随后文本层检查确认其为扫描件并剔除。该响应 HTTP 200，故未计入 HTTP 错误日志，但下载脚本魔数检查捕获其为 HTML 包装并拒存。
- `https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2672&wbnewsid=53402`：首轮读取超时 1 次（Read timed out，15s），随后重新请求成功（可达）；该页《招生宣传奖励办法（试行）》因面向校内单位宣传考核奖励、非考生招生制度而择优未收。无未恢复的 ConnectionError 超时。

完整 `download.jsp` 长链接由本机缓存脚本记录于 `corpus-agent-s2-work/fetch_log.jsonl`（该次 HTTP 200 未报错，HTML包装特征由下载脚本魔数检查捕获并拒存为附件）。

补充：`https://dorm.dgut.edu.cn/` 返回宿舍管理系统 SPA 前端壳（正文仅“正在加载系统资源，请耐心等待”），静态 HTML 无公开制度列表；未登录、未逆向接口，宿舍规章改用学工部公开《学生社区管理规定（修订）》正文。

#### 4. 隐私扫描结果（具名手机号 / 身份证）

- 对全部 77 份入库文件的正文抽取文本（HTML 还额外扫描剥除 script/style 后的整页文本）扫描 18 位身份证正则 `\d{17}[\dXx]` 和 11 位手机号正则 `1[3-9]\d{9}`。
- **18 位身份证命中：0。**
- **因具名个人手机号/身份证剔除的文件：0。**
- 唯一含手机段号码的入库件为保卫部 `东莞理工学院突发事件应急处置办法`（A2-020），共 5 个不同号码：
  - `18925896177`、`13728181608`：原文紧邻标签为“安全保卫部（武装部）报警电话（莞城校区/松山湖校区）”；
  - `13528565247`、`18588795243`：原文紧邻标签为“学校医务室电话 / 松山湖卫生所”；
  - `13798931968`：原文紧邻标签为“莞城人民医院电话”。
  均为机构公开应急/值班电话且上下文无个人姓名，判定为**非具名个人手机号**，予以保留并在 catalog 备注及本节明示。若主库隐私策略采取“凡 11 位手机号一律拒收”的更严口径，可将 A2-020 一键剔除（本批会相应减少 1 份 `policy`）。
- `学生医保相关事项说明` 末尾证明示例中的身份证号码为 `4409XXXX890606XXXX` 掩码样式，非真实号码，予以保留并备注。
- 其余 0769 座机、招生咨询/传真/监督热线均作为公开办公电话保留。

#### 5. 教务处 jwc 403 与替代公开渠道执行情况

- `jwc.dgut.edu.cn`（含委派方提供的历史信息）已确认 403，本任务仅记录 1 次请求，不做任何 WAF 绕过。
- **替代渠道一（官方新站，校主页直接链接）**：从 `https://www.dgut.edu.cn/` 首页“教育教学/本科生教育”链接解析到 `http://jwb.dgut.edu.cn/`，自动跳转 `https://jwb.dgut.edu.cn/`（站名“教务部（招生办公室）网站”）。这是学校官方现行教务公开站点，非镜像绕过。遍历其“教务与学籍管理” `gzzd/jwyxjgl.htm`、“实践教学与实验室管理” `gzzd/sjjxysysgl.htm`、“教学建设与改革” `gzzd/jxjsygg.htm`、“教学评价与奖惩” `gzzd/jxpjyjc.htm`、“教学工作规范” `gzzd/jxgzgf.htm`、“办事指南/教务” `bszn/jwk.htm` 等栏目（1～3页）。
- **替代渠道二（主站公开站内搜索 + 规章制度汇编）**：从主站 HTML/JS 读出公开搜索页 `/aop_views/search/modules/resultpc/soso.html` 及其公开查询端点 `POST /aop_component/webber/search/search/search/queryPage`（前端自带公开游客参数 `owner=1824388899`、`token=tourist`，`showId=d6549d1c2330dce2798a9c36bcf62ab5`）。检索了 `学籍管理办法`、`学位授予实施细则`、`选课管理办法`、`课程考核管理办法`、`重修管理办法`、`转学转专业管理办法`、`学籍`、`学位授予`、`选课`、`课程考核`、`重修`、`转专业`、`辅修`、`课程免听` 等词，并遍历 `https://www.dgut.edu.cn/List_zhglj.jsp?urltype=tree.TreeTempUrl&wbtreeid=2692`（本科生教育/教学管理汇编列表页）与 `gzzdhbnry.jsp` 详情页。
- **主站搜索发现的旧版陷阱**：主站搜索结果仍把 2024 学籍规定（`wbnewsid=82682`）排在前列，但其正文已被 jwb 2026-09-11 新版明文废止，因此未收旧版；同理主站 2020 学位实施细则旧页（`wbnewsid=53492`）未收。主站汇编中的《考试管理规定（修订）》亦被 jwb 2024 课程考核规定明文废止，未收。
- **二级学院转载**：由于教务部官方新站 `jwb` 和主站汇编已提供足够多的一级官方正文，本批未采用二级学院转载页，故无需额外用“转载但 issuer 写校级”的特殊处理（所有 issuer 仍按红头/落款/官方发布机构填写）。
- **检索无独立现行正文的主题**：未检索到独立的校级《选课管理办法》公开正文（主站精确搜索 `选课管理办法` 为 0 条，jwb 制度栏目无此标题；选课相关规则散见 2026 学籍规定与课程建设/学分认定办法）。学工方面未找到独立公开的现行《综合素质测评办法》正文；学工公开栏目的《优秀学生奖学金评定办法》正文落款自 **2006-09-01** 起施行，而 2026-12 最新奖学金公示援引的是《优秀学生奖学金评选办法》，二者名称与版本关系不一致，故质量优先不收 2006 旧版。此外 2026 台湾学测生简章虽为当年现行文件，但正式标题含硬性排除词“成绩”（“考试学科能力**成绩**”），按标题红线未收。

#### 6. 其他关键排除与去重证据摘要

- **扫描件剔除 1 份**：`https://cwc.dgut.edu.cn/info/1040/1792.htm` 的 `线上收费系统学生使用说明` 内嵌 PDF（`https://cwc.dgut.edu.cn/__local/C/5F/F9/46D713AF99F2E6F75372B8BBF08_2399A08A_CDD07.pdf`）共 7 页，`pypdf` 抽取中文 **0** 字、非空文本页 **0**，确认纯扫描件，未 OCR，排除。
- **非制度正文下载后剔除 1 份**：`2021年东莞理工学院大创项目财务报销常见问题分享会` PDF（来源页 `https://cwc.dgut.edu.cn/info/1028/1221.htm`）虽能抽出文字，但属于培训幻灯片且多页含第三方 PPT 模板网站版权水印，非报销制度条款正文，主动不收。
- **标题含“公示”剔除**：`【收费公开】东莞理工学院教育收费公示栏`（`https://cwc.dgut.edu.cn/info/1027/1692.htm`）标题命中“公示”硬红线，未下载其 PDF、未收录。学生收费标准与退费规则已由《教育收费管理办法》正文覆盖。
- **基线 148 份查重**：三份 catalog 分别为 77、57、14 条（合计 148，SHA256 各 148 个不重复）。本批 77 个文件 SHA256 互不相同且 0 个命中基线；`附件下载URL` 完整 URL 与基线 0 重合；进一步按附件资源签名（文件名哈希/`wbfileid`）比对基线附件 URL，本批 77 条下载 URL 与基线命中 **0**；规范化标题与基线精确规范化值 0 重合（唯一需要人工知悉的近似是上文说明的 2024 课外实践学分新办法与基线已废止 2020 试行版仅差“（试行）”字样）。
- **批内重复处理**：家庭经济困难认定同文两页（`1j0vqa50njtu8` 与 `1j96cusce26fk`）、勤工助学同文两页（`1i0amqk05q76f` 与 `1icnenq7u4uu8`）、2025 实习办法在 jwb（`32081`）与主站汇编（`wbnewsid=82482`）同文，均只保留一稿；其他跨栏目同题列表 URL 在分类表中归入“批内重复”。

## 3. 本次正式归档新剔除的 4 份已失效补贴办法（未进入 `files/` 与 `catalog.csv`）

以下 4 份在 S1 临时交付中虽写入 `catalog.csv`（备注首句标 `【历史失效政策】`），但正文条款均明确**有效期至 2020-12-31**，不能作为现行补贴申领依据。本次第三批正式归档在合并入口处将其整体剔除，不复制进 `docs/corpus/batch3-agent/files/`，也不写入正式 `catalog.csv`（因此也不会进入任何预检优先清单）；原始 HTML 仍只留存于临时采集目录 `corpus-agent-s1/files/`，正式归档不留副本以免误用。

| 原 S1 文件名 | 标题 | 原网页 URL | 网页发布日期 | 剔除原因 |
|---|---|---|---|---|
| `A1-019_东莞市人力资源和社会保障局毕业年度困难高校毕业生求职创业补贴办法.html` | 东莞市人力资源和社会保障局毕业年度困难高校毕业生求职创业补贴办法 | https://job.dgut.edu.cn/zcfg/1e5fjddorr2es.xhtml | 2020-04-30 | 原文明确有效期至 2020-12-31（【历史失效政策】原文第九条明确有效期至2020-12-31，仅作reference历史政策参考，申领须核对现行政策），已到期失效，不进入第三批正式候选 |
| `A1-020_东莞市人力资源和社会保障局应届高校毕业生基层就业补贴办法.html` | 东莞市人力资源和社会保障局应届高校毕业生基层就业补贴办法 | https://job.dgut.edu.cn/zcfg/1e4qcpbm1u890.shtml | 2020-04-01 | 原文明确有效期至 2020-12-31（【历史失效政策】东人社发〔2019〕53号，原文第十条明确有效期至2020-12-31，仅作reference历史政策参考），已到期失效，不进入第三批正式候选 |
| `A1-021_东莞市人力资源局高校毕业生灵活就业社会保险补贴办法.html` | 东莞市人力资源局高校毕业生灵活就业社会保险补贴办法 | https://job.dgut.edu.cn/zcfg/1e4qcpbnmkh4o.shtml | 2019-11-13 | 原文明确有效期至 2020-12-31（【历史失效政策】原文第十条明确有效期至2020-12-31，仅作reference历史政策参考），已到期失效，不进入第三批正式候选 |
| `A1-022_东莞市人力资源和社会保障局小微企业招用应届高校毕业生社会保险补贴办法.html` | 东莞市人力资源和社会保障局小微企业招用应届高校毕业生社会保险补贴办法 | https://job.dgut.edu.cn/zcfg/1e4qcpbm4oint.shtml | 2020-03-31 | 原文明确有效期至 2020-12-31（【历史失效政策】东人社发〔2019〕54号，原文第十一条明确有效期至2020-12-31，仅作reference历史政策参考），已到期失效，不进入第三批正式候选 |

另请知悉：S1 保留项中就业类仍有部分 2018/2019 发布或 2022 届专项的 `reference`/`policy` 材料（已在本批 README 第五节和预检 `deferred_pre2021`/`deferred_time_limited` 分桶标注），问答时应优先采用 2026 全国就业创业政策清单、2025 广东省/东莞市更新清单等较新文件。

## 4. `batch2-incc-11` #7 与 #10 被本批新版明文废止的证据说明

### 4.1 `batch2-incc-11` 序号 7（`07_东莞理工学院普通全日制学生学士学位授予实施细则.docx`，莞工〔2020〕80号）

- 旧版信息：标题《东莞理工学院普通全日制学生学士学位授予实施细则》，正文落款/印发 **2020-11-06**，文号 **莞工〔2020〕80号**（旧 catalog 备注未写该文号，仅写“明确废止莞工〔2017〕73号旧细则”；SHA256 `bd447e9a854ee06d5016859113451268cb49050f21eea1dd058bd1bc6053cc9c`）。注意正文里另有“教务〔2020〕80号”卓越班文件（`B3-077_东莞理工学院全日制本科生卓越班学生的选拔和退出管理办法`，发文号字头不同、制度不同），废止匹配只认完整标题与规则键。
- 旧清单去向：在原 42 份 `priority-manifest.csv` 中**原本就不包含 #7**（其旧分桶为 `deferred_pre2021`）；本次新增硬规则 `ABOLISH-INCC-7`（`batch=batch2-incc-11`、`filePrefix=07_`、`matchToken=学士学位授予实施细则`、`seq=7` 唯一命中断言）将其从 `deferred_pre2021` 升级为 `excluded_abolished`，永久不登记。
- 明文废止方（本批新版）：本批 **`B3-067`**《东莞理工学院普通全日制本科生学士学位授予工作细则》（教务部新站 `jwb` 官方正文，发布/施行口径 2026-09-11，来源页面 URL：<https://jwb.dgut.edu.cn/info/1211/33171.htm>）**第十三条**原文：
  > 第十三条 本细则自发文之日起施行，原《东莞理工学院普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号）同时废止，以往有关文件规定与本细则不一致的，以本细则为准；如遇上级政策调整，按新政策执行。
- 新版归属与预检结果：`B3-067` 在候选池中，`possibleVersionOverlap=false`，且已进入新 `priority-manifest.csv`。

### 4.2 `batch2-incc-11` 序号 10（`10_东莞理工学院本科生课外实践学分管理办法（试行）.pdf`，莞工〔2020〕66号）

- 旧版信息：标题《东莞理工学院本科生课外实践学分管理办法（试行）》，文号 **莞工〔2020〕66号**，成文 2020-08-19（旧 catalog 序号 10，原分桶同样为 `deferred_pre2021`，**不在**旧 42 份优先清单）。本次硬规则 `ABOLISH-INCC-10`（`batch=batch2-incc-11`、`filePrefix=10_`、`matchToken=莞工〔2020〕66号`、`seq=10` 唯一命中断言）将其列入 `excluded_abolished`。
- 明文废止方（本批新版）：本批 **`B3-098`**《东莞理工学院本科生课外实践学分管理办法》（红头 **莞工〔2024〕22号**，落款 2024-04-28，来源页面 URL：<https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=82672>）**第二十四条**原文：
  > 第二十四条 本办法自发文之日起施行，原《东莞理工学院本科生课外实践学分管理办法（试行）》（莞工〔2020〕66号）同时废止。其它文件中有关条款与本办法不一致的，以本办法为准。
- 重叠误排防护：`normalize_title_key` 会剥去“（试行）”，若 incc #10 参与规范化标题分组，二者会被判同题版本重叠；当前 `corpus_preflight.py` 在构建 `title_groups` **之前**即剔除所有 `ABOLISHED_RULES` 命中的行，因此 `B3-098` 的 `possibleVersionOverlap=false`、未被延期，并进入新 `priority-manifest.csv`。
- 同批顺带补强：原有 `ABOLISH-INCC-9`（incc #9 旧辅修）规则不变，本批亦收录了 2024 现行版《普通全日制本科生辅修制管理办法》（**`B3-074`**，<https://jwb.dgut.edu.cn/info/1211/21411.htm>，**第三十三条**明文废止原《东莞理工学院本科学生辅修制管理办法》（莞工教〔2019〕238号）），已进入新优先清单。

### 4.3 规则边界防误伤确认

- 新两条规则严格限定 `batch == "batch2-incc-11"`、对应 `filePrefix` 与标题/备注文号词，并断言命中行 `序号` 等于 7 / 10。
- 主干 `dgut-official` 序号 **7/9/10** 分别是 2025 部门决算 PDF 与两份人事任免 PDF（已因扫描/隐私或非正文原因在预检排除），**未**对其设置任何废止规则；单测逐一断言 `find_abolished_rule("dgut-official", seq 7/9/10)` 返回 `None`。

## 5. 教务处旧域名 `jwc` 403 与新站 `jwb` 已采说明

- 旧域名 `https://jwc.dgut.edu.cn/`（含 `http://` 变体）实测返回 **HTTP 403**（WAF/站点访问限制），采集侧未换代理、未绕过 WAF、未登录内网，仅记录一次即跳过（见上方第 2 节 S2 原 notes 第 3、5 节）。
- 从学校主站 `https://www.dgut.edu.cn/` 首页“教育教学/本科生教育”链接解析到官方现行教务站点 **`https://jwb.dgut.edu.cn/`**（站名“教务部（招生办公室）网站”），完成公开栏目遍历与正文采集（教务与学籍管理、实践教学与实验室管理、教学建设与改革、教学评价与奖惩、教学工作规范、教务办事指南等），本批 `jwb` 来源正文已全部转为可检索 PDF 归档（含 `B3-067` 2026 学士学位细则、`B3-074` 2024 辅修办法、`B3-068` 2026 学籍管理规定）。
- 同时辅以校主站 `www.dgut.edu.cn` 规章制度汇编红头公开正文（`gzzdhbnry.jsp`）补齐部分红头文号与落款日期；主站搜索排名靠前的旧版陷阱已避开：2024 学籍规定（`wbnewsid=82682`，已被 2026 学籍规定废止）未收、2020 学位实施细则旧页（`wbnewsid=53492`，已被 2026 细则废止）未收、旧《考试管理规定（修订）》（已被 2024 课程考核规定废止）未收。
