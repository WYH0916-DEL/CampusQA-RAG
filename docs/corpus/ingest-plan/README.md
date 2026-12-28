# 候选语料预检分桶与批量入库清单（由 `scripts/corpus_preflight.py` 生成）

> 重新生成命令（纯标准库，仓库根目录执行）：`python scripts/corpus_preflight.py`
> 本目录文件均为 UTF-8 无 BOM、LF 换行；清单是预检候选，**不代表已完成 API-037 入库发布，也不直接构成 D-18 ≥30 份达标证明**。

## 1. 总体统计（250 份候选全覆盖）

- 候选总数：**250**（dgut-official 77 + batch2-DGLZR 57 + batch2-incc-11 14 + batch3-agent 102，统一用 `utf-8-sig` 读取以兼容 BOM）。
- `priority-manifest.csv`（优先直传候选）：**48** 份（目标规模 48，区间 42～50）。
- `form-manifest.csv`（空白表单模板，`docKind=form`）：**18** 份（仅作下载与全文搜索，不进 RAG 主检索，**绝不计入 ≥30 主指标**）。
- `deferred-or-excluded.csv`（延期或排除）：**184** 份。

| bucket | 数量 | 含义 |
|---|---:|---|
| `priority` | 48 | 优先直传候选清单 |
| `form` | 18 | 空白表单模板（仅下载用，不进 RAG 主检索、不计 ≥30 主指标） |
| `excluded_abolished` | 5 | 硬排除：已废止旧版 |
| `excluded_scan` | 5 | 硬排除：无文本层扫描件（不 OCR） |
| `excluded_privacy` | 11 | 硬排除：个人名单/人事任免等隐私或人事信息风险 |
| `needs_format_conversion` | 16 | 待 D5 格式转换（非 pdf/docx/pptx，不能直接走 API-032） |
| `excluded_outdated` | 1 | 硬排除：过旧年度报告等非现行依据 |
| `deferred_phone_review` | 3 | 待定备选：含公开手机号，需人工复核后决定是否作 guide 备选 |
| `deferred_time_limited` | 6 | 待定延期：仅特定届别/招生年度适用且未核 validTo |
| `deferred_pre2021` | 45 | 待定延期：2021 年前发布/成文且现行有效性待复核 |
| `deferred_missing_date` | 7 | 待定延期：缺少可核验 ISO 发布/成文日期 |
| `deferred_backup` | 85 | 扩容备选：符合准入但超出本轮优先清单规模（供人工核有效期后替补） |

## 2. 废止旧版硬排除（规则键断言唯一命中）

- `ABOLISH-DGLZR-33`：batch2-DGLZR 序号 **33**《东莞理工学院教职工周转住房管理办法》。已废止旧版：《东莞理工学院教职工周转住房管理办法》（莞工〔2015〕10号）被同批序号 29 《东莞理工学院公有住房管理办法》（莞工〔2022〕60号）第四十条明文同时废止，正式入库永不登记。 现行替代：batch2-DGLZR#29（莞工〔2022〕60号《东莞理工学院公有住房管理办法》）。
- `ABOLISH-INCC-9`：batch2-incc-11 序号 **9**《东莞理工学院本科学生辅修制管理办法》。已废止旧版：2021 年学院转载归档《东莞理工学院本科学生辅修制管理办法》旧版已被 2024-07-02 发布的《普通全日制本科生辅修制管理办法》取代废止，正式入库不登记旧版。 现行替代：2024 版辅修办法（https://jgy.dgut.edu.cn/info/1451/41613.htm；batch3-agent 另已收录 jwb 官方现行页 https://jwb.dgut.edu.cn/info/1211/21411.htm）。
- `ABOLISH-BASELINE-13`：dgut-official 序号 **13**《（莞工研〔2020〕12 号）东莞理工学院硕士学位授予工作细则（试行）》。已废止旧版：《硕士学位授予工作细则（试行）》（莞工研〔2020〕12号）被 batch2-DGLZR 序号 2 《东莞理工学院硕士学位授予工作规范》（莞工研〔2024〕12号，自 2025-01-01 施行）第四十四条明文废止。 现行替代：batch2-DGLZR#2（莞工研〔2024〕12号《东莞理工学院硕士学位授予工作规范》）。
- `ABOLISH-INCC-7`：batch2-incc-11 序号 **7**《东莞理工学院普通全日制学生学士学位授予实施细则》。已废止旧版：《东莞理工学院普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号，2020-11-06 印发）被 2026 年新版《东莞理工学院普通全日制本科生学士学位授予工作细则》第十三条明文废止（“原《东莞理工学院普通全日制学生学士学位授予实施细则》（莞工〔2020〕80号）同时废止”）。 现行替代：batch3-agent 内 2026 版学士学位授予工作细则（https://jwb.dgut.edu.cn/info/1211/33171.htm，第十三条明文废止莞工〔2020〕80号）。
- `ABOLISH-INCC-10`：batch2-incc-11 序号 **10**《东莞理工学院本科生课外实践学分管理办法（试行）》。已废止旧版：《东莞理工学院本科生课外实践学分管理办法（试行）》（莞工〔2020〕66号）已被 2024 版《东莞理工学院本科生课外实践学分管理办法》（莞工〔2024〕22号，2024-04-28 印发）明文废止（“原《东莞理工学院本科生课外实践学分管理办法（试行）》（莞工〔2020〕66号）同时废止”）。 现行替代：batch3-agent 内 2024 版本科生课外实践学分管理办法（莞工〔2024〕22号，https://www.dgut.edu.cn/gzzdhbnry.jsp?urltype=news.NewsContentUrl&wbtreeid=2692&wbnewsid=82672）。

替代现行版在池核验（均未被废止/版本重叠/格式门槛误排）：

- `ABOLISH-DGLZR-33` → `batch2-DGLZR:29`《东莞理工学院公有住房管理办法》（issuedOn=2022-10-13，bucket=`priority`，进入优先清单=true）。
- `ABOLISH-BASELINE-13` → `batch2-DGLZR:02`《东莞理工学院硕士学位授予工作规范》（issuedOn=2025-04-08，bucket=`priority`，进入优先清单=true）。
- `ABOLISH-INCC-9` → `batch3-agent:74`《东莞理工学院普通全日制本科生辅修制管理办法》（issuedOn=2024-07-02，bucket=`priority`，进入优先清单=true）。
- `ABOLISH-INCC-7` → `batch3-agent:67`《东莞理工学院普通全日制本科生学士学位授予工作细则》（issuedOn=2026-09-11，bucket=`priority`，进入优先清单=true）。
- `ABOLISH-INCC-10` → `batch3-agent:98`《东莞理工学院本科生课外实践学分管理办法》（issuedOn=2024-04-28，bucket=`priority`，进入优先清单=true）。

硬排除在 `title_groups`/重叠分组之前生效：incc #7（莞工〔2020〕80号）、incc #9（旧辅修）、incc #10（莞工〔2020〕66号）、DGLZR #33、基线 #13 共 **5** 份均不参与 `possibleVersionOverlap` 分组与延期；新规则仅命中 `batch2-incc-11` 序号 7/10（dgut-official 序号 7/9/10 是决算/任免文件，未写废止规则）。

## 3. 日期修正与手机号、来源 URL、厂商手册标记

| 批次 | 序号 | 原网页发布日期 | 清单 issuedOn | 依据 |
|---|---:|---|---|---|
| batch2-DGLZR | 21 | 2021-07-12 | 2025-01-09 | 备注中 PDF 成文日期覆盖【日期存疑】网页旧日期 |
| batch2-DGLZR | 24 | 2019-11-25 | 2023-03-20 | 备注中 PDF 成文日期覆盖【日期存疑】网页旧日期 |
| batch2-DGLZR | 25 | 2019-09-16 | 2023-03-20 | 备注中 PDF 成文日期覆盖【日期存疑】网页旧日期 |
| batch2-DGLZR | 26 | 2019-09-12 | 2023-05-16 | 备注中 PDF 成文日期覆盖【日期存疑】网页旧日期 |
| batch2-DGLZR | 56 | 2019-03-20 | 2019-03-20 | 核查确认发布/成文日期为 2019-03-20（网页日期，PDF 无单独落款成文日期） |

- 含公开手机号标记 `containsPublicPhone=true` 共 **3** 份（batch2-DGLZR #4、#39、#40，均经 pypdf 正文核实）：#39/#40 为具名工作人员手机号制度进待定备选桶，#4 作 guide 备选需人工确认电话时效；三者均不进优先清单。
- `sourceUrlWarning`：全部候选共 **1** 条，优先清单内 **0** 条。
- 部门映射到 `seed.py` 8 个真实部门名：共 **44** 条原始建议名与最终规范部门名不同，已在 `deptMappedFrom` 记录原名供人工复核。主题全部映射到 6 个真实 `TOPICS` 名称。
- 厂商数据库软件说明书（Nature/人大复印/HimmPat/知书等）在排序权重中额外降权 30 分，学校制度与校级服务指南优先；无发布日期的数据库手册仍按 `deferred_missing_date` 延期。

## 4. 去重与版本重叠核查

- 优先清单内重复 SHA256：**0**（全部对仓库实际文件重算 SHA256 校验一致）；因 SHA256 重复额外延期：**0**。
- 非表单候选池中规范化标题相同但 SHA256 不同的额外版本重叠延期：**0**。
- 第三批 `batch3-agent` 102 份均为 `pdf`/`docx` 交付（17 份原生附件 + 85 份 HTML 正文经 Chromium 转真实文本层 PDF，原 HTML 留存 `source-html/`），直接进入预检准入格式桶。
- 注意：相近但不同制度的标题文号和适用对象不同，不按标题相似度误并。

## 5. 与 D-18 ≥30 目标的关系（如实口径，不虚报达标）

- 优先候选共 **48** 份（目标 42～50 精选区间），主题分布：{"后勤": 10, "图书": 1, "学工": 5, "就业": 1, "教务": 31}（其中图书 `1` 份、就业 `1` 份）。默认 `validTo=""`、`longTermValidConfirmed=false`，脚本**绝不替人勾长期有效**。
- 当前默认参数下，`publishGateBlocker` 为空（元数据层面已具备直接发布条件）的有 **0** 份；还需人工补 `validTo` 或勾选 `longTermValidConfirmed=true` 的有 **48** 份（每行均写明 `需人工确认有效期或勾选长期有效并确认范围`）。
- 其中 **48** 份被标为 `suggestedLongTermCandidate=true`，供人工优先复核；人工确认后在 CSV 副本中改 `longTermValidConfirmed=true`（或填 `validTo`），发布时再显式加 `--scope-verified`。
- 即使 API-037 返回 200，D-18 的“≥30 份正式公开材料登记”仍须按基线 8.4 与复核人签字闭环；本清单不替代入库登记证据与复核签署。

## 6. 文件与批量 CLI 使用要点

- `repoFilePath` 统一为相对仓库根目录的 POSIX 路径（批次 1 取 `仓库路径` 列，批次 2/3 取 `docs/corpus/<batch>/files/<文件名>`）。
- `longTermValidConfirmed` 和 `validTo` 是给人工修改的确认列；CLI 未加 `--include-unconfirmed` 时默认跳过二者均未确认的非 form 行，未加 `--scope-verified` 时发布 body 的 `scopeVerified=false` 由服务端门禁拦截。
- 若人工修改本目录 CSV 的确认列，重跑 preflight 会按默认保守规则覆盖；请先把确认结果另存副本（如 `priority-manifest.confirmed.csv`）再交给 `batch_ingest_corpus.py`。
