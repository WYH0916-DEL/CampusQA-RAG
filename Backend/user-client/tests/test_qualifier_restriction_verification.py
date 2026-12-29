"""#139 切片乙：含数字子句的非数值限定/资格短语核验测试（先红后绿）。

设计契约来源：Issue #139 评论 8179016259（设计）、8179217907（DGLZR 评审）、
8179254459（WYH 终审拍板与 4 处施工小修）。
承诺口径：只对显式限制词（仅限于/仅限/限于/须为）做限制对象核心与单条被引证据块内数值共现绑定；
只承诺“无据添加/错配限制集 0 误放”（B 组基线通过 28 对 100% 拦截 + E01/E02/E03/E06 拦截），
基线通过的正常对照（56/56）0 新增误伤，历史基线误拒底数（正常集 9 对 + F 组 7 对）原样锁定。
"""

from __future__ import annotations

from collections import Counter

import pytest
from campusqa_shared.rag import verify as verify_mod
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.verify import GroundingVerifier


def _evs(contents: list[str], doc_id: str | None = None) -> list[EvidenceCandidate]:
    return [
        EvidenceCandidate(
            chunk_id=str(i + 1),
            document_id=doc_id if doc_id is not None else str(i + 1),
            version_no=1,
            doc_title="测试规章",
            section_title="测试章节",
            page_no=1,
            page_end=1,
            content=c,
        )
        for i, c in enumerate(contents)
    ]


# (tag, evs, claim, base_ok, base_reason, expected_ok, expected_reason)
NORMAL_65 = [
    (
        "P01_原词复述",
        ["仅限应届毕业生申请，办理周期 5 天。"],
        "仅限应届毕业生申请办理周期 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P02_限制移至句尾括号",
        ["仅限应届毕业生申请，办理周期 5 天。"],
        "办理周期 5 天（仅限应届毕业生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P03_仅限改写须为",
        ["仅限应届毕业生申请，办理周期 5 天。"],
        "须为应届毕业生办理周期 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P04_须为改写仅限",
        ["申请人须为全日制在校生，补贴标准 2000 元。"],
        "仅限全日制在校生，补贴标准 2000 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P05_限于同义改写",
        ["办理周期 5 天，限于本校教职工申请。"],
        "限于本校教职工办理周期 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P06_括号内限于移句首",
        ["办理周期 5 天（限于本校教职工）。"],
        "限于本校教职工办理周期为 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P07_句尾括号改句中括号",
        ["仅限建档立卡学生申请，补助 3000 元。"],
        "补助 3000 元（仅限建档立卡学生）申请。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P08_半角限制括号改中文括号",
        ["补助 3000 元(仅限建档立卡学生)。"],
        "补助 3000 元（仅限建档立卡学生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P09_限定词后置改前置",
        ["办理周期 5 天，仅限在籍学生。"],
        "仅限在籍学生办理，周期为 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P10_逗号隔开避免主语粘连",
        ["仅限全日制研究生申请，每月津贴 800 元。"],
        "全日制研究生每月津贴 800 元，仅限全日制研究生。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P11_同括号类型迁移",
        ["办理周期 7 天（仅限应届毕业生）。"],
        "办理周期 7 天，仅限应届毕业生。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P12_说明括号包裹对象内",
        ["仅限全日制（含专升本）学生申请，周期 5 天。"],
        "仅限全日制学生申请，周期 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P13_证据无说明括号答案加含括号",
        ["仅限全日制学生申请，周期 5 天。"],
        "仅限全日制学生申请，周期 5 天（含周末）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P14_加含说明括号",
        ["仅限家庭经济困难学生申请，助学金金额 1500 元。"],
        "仅限家庭经济困难学生申请，助学金金额为 1500 元（含书费补贴说明）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P15_每次最多不污染对象核心",
        ["仅限研究生借阅，每次最多借 5 本。"],
        "仅限研究生每次最多借 5 本。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P16_单位名与人",
        ["仅限学生代表申请，名额限 3 名。"],
        "仅限学生代表申请，名额限 3 人。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P17_工作日单位保持",
        ["仅限教职工申请办理，办理周期 5 个工作日。"],
        "教职工申请办理，周期 5 个工作日（仅限教职工）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P18_双数字同句限定",
        ["仅限本科毕业生申请，补贴 600 元，分 3 次发放。"],
        "仅限本科毕业生申请，补贴 600 元，分 3 次发放。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P19_多证据同一块支撑",
        ["仅限运动员申请，补贴 500 元。", "训练时长每天 2 小时。"],
        "仅限运动员申请，补贴 500 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P20_多证据各自块自带条件",
        ["仅限运动员申请，补贴 500 元。", "仅限运动员申请，训练补贴 200 元。"],
        "运动员补贴 500 元（仅限运动员），另有训练补贴 200 元。[1][2]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P21_面向改写仅限",
        ["专项补助面向退役军人发放，标准 1200 元。"],
        "专项补助仅限退役军人领取，标准 1200 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P22_发放给改写仅限",
        ["助学金发放给贫困生，金额 2000 元。"],
        "仅限贫困生领取助学金，金额 2000 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P23_仅面向改写仅限",
        ["交流项目仅面向本科生开放，报名费 300 元。"],
        "仅限本科生报名交流项目，报名费 300 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P24_限制与义务并句",
        ["仅限在读学生借用，须按期归还，借期 30 天。"],
        "仅限在读学生借用，借期 30 天须按期归还。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P25_括号即字说明剥除",
        ["仅限二年级学生参加，学分 2 分。"],
        "仅限二年级学生参加，学分 2 分（即 2 学分）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "P26_条件语序前移主语对齐",
        ["办理地点为行政楼，办理时限 3 天，仅限教工。"],
        "仅限教工办理，办理时限为 3 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P27_限制括号对象一致",
        ["免修申请（仅限体育特长生）。"],
        "免修申请（仅限体育特长生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P28_精简不重复限定仍合规",
        ["仅限应届毕业生申请，办理周期 5 天。"],
        "办理周期为 5 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P29_合理跨证据分小句组合",
        ["借书上限为 10 本，仅限应届生申请。", "办理周期为 5 天。"],
        "仅限应届生借书上限 10 本，周期 5 天。[1][2]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P30_括号限与句首限等价",
        ["补助 2000 元（仅限研究生）。"],
        "仅限研究生领取补助 2000 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P31_须为括号形式复述",
        ["办理周期 5 天，须为在校生。"],
        "办理周期 5 天（须为在校生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P32_仅限与须为跨位置互换",
        ["须为应届毕业生办理，周期 3 天。"],
        "办理周期 3 天，仅限应届毕业生。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P33_限制括号置句中逗号隔离",
        ["仅限正式学生申请，借阅费 0 元。"],
        "借阅费 0 元（仅限正式学生），按期办理。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P34_同义语气不影响限定对齐",
        ["仅限本校在读本科生申请，每年一次。"],
        "每年可申请一次，仅限本校在读本科生。[1]",
        False,
        "permission_mismatch",
        False,
        "permission_mismatch",
    ),
    (
        "P35_含说明括号在限定后",
        ["仅限应届毕业生申请，名额 10 名。"],
        "仅限应届毕业生（含保送生说明以外的普通名额说明）申请，名额 10 名。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P36_限于括号位置后移",
        ["考务费 60 元（限于补考考生）。"],
        "考务费为 60 元，限于补考考生缴纳。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P37_仅面向支持仅限括号",
        ["交流生项目仅面向大三学生，名额 4 名。"],
        "名额 4 名（仅限大三学生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P38_面向支持括号仅限",
        ["实习岗位面向计算机专业学生，补贴标准 100 元。"],
        "实习岗位补贴标准 100 元（仅限计算机专业学生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P39_须为不带申请人前缀也一致",
        ["报考须为全日制本科，报名费 80 元。"],
        "报名费 80 元，须为全日制本科方可报考。[1]",
        False,
        "permission_mismatch",
        False,
        "permission_mismatch",
    ),
    (
        "P40_双限制分句各自独立成立",
        ["仅限党员申请党内补助 300 元。", "仅限团员申请团内补助 200 元。"],
        "仅限党员申请党内补助 300 元，仅限团员申请团内补助 200 元。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "P41_单位册改本同义",
        ["仅限教职工借阅，上限 3 册。"],
        "仅限教职工借阅，上限 3 本。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P42_对象内说明括号精简",
        ["仅限本科生（含专升本学生）报名，报名费 120 元。"],
        "仅限本科生报名，报名费为 120 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P43_限于句中移括号",
        ["场馆预约限于校内师生使用，押金 50 元。"],
        "场馆押金 50 元（限于校内师生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P44_须为改仅限精简句",
        ["申请人须为毕业班学生，材料 4 份。"],
        "仅限毕业班学生，材料 4 份。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "P45_仅面向改括号仅限且名同人",
        ["勤工助学岗位仅面向家庭经济困难学生开放，名额 15 名。"],
        "勤工助学岗位名额 15 名（仅限家庭经济困难学生）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q01_普通周期",
        ["办理周期 5 天，最多借 10 本。"],
        "办理周期为 5 天，最多借 10 本。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q02_含专升本说明括号",
        ["本科生（含专升本）借阅期限为 30 天。"],
        "本科生（含专升本）借阅期限为 30 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q03_证据含答案省略说明括号",
        ["本科生（含专升本）借阅期限为 30 天。"],
        "本科生借阅期限为 30 天。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q04_含括号码值一致",
        ["每年最多借 12 本（含续借）。"],
        "每年最多借 12 本（包括续借）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q05_限流非限制词形",
        ["图书馆限流期间每日接待 800 人。"],
        "图书馆限流期间每日接待 800 人（含线上预约）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q06_限额非限制词形",
        ["信用卡限额为 2000 元。"],
        "信用卡限额为 2000 元（含临时额度规则另算）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q07_限制名额普通句无限定cue",
        ["每次培训人数限 40 人。"],
        "每次培训人数限为 40 人（即 40 人）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "Q08_含括号包括同义",
        ["借期上限 60 天（含寒暑假）。"],
        "借期上限 60 天（包括寒暑假）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q09_宿舍人数",
        ["每间宿舍住 4 人。"],
        "每间宿舍住 4 人（即四人间）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q10_学时学分",
        ["该课程为 32 学时。"],
        "该课程为 32 学时（含实践学时）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q11_照片张数",
        ["须提交 1 寸照片 2 张。"],
        "须提交 1 寸照片 2 张（含电子照）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q12_绩点分数",
        ["申请要求绩点 3.0。"],
        "申请要求绩点为 3.0（含 3.0）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q13_页数字数",
        ["论文不少于 5000 字。"],
        "论文不少于 5000 字（即正文字数）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q14_月份发放",
        ["助学金每年发放 10 个月。"],
        "助学金每年发放 10 个月（含 9 月）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "Q15_年龄周岁",
        ["报名年龄不超过 25 周岁。"],
        "报名年龄不超过 25 周岁（即 25 岁以下）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "Q16_值班时间",
        ["服务台工作时间为 8 小时。"],
        "服务台每日工作时间为 8 小时（含午休轮值）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "Q17_借阅次数",
        ["每学期续借不超过 2 次。"],
        "每学期续借不超过 2 次（含线上续借）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q18_说明括号含数字剥除后基线表现",
        ["办理费 50 元（含 10 元工本费）。"],
        "办理费为 50 元。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q19_说明括号带数字同侧",
        ["办理费 50 元（含 10 元工本费）。"],
        "办理费 50 元（含 10 元工本费）。[1]",
        True,
        "ok",
        True,
        "ok",
    ),
    (
        "Q20_百分比限制非仅",
        ["报销比例为 80%。"],
        "报销比例为 80%（即 80％）。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
]

# (tag, evs, claim, base_ok, base_reason, expected_ok, expected_reason)
BAD_40 = [
    (
        "B01_原报告仅限应届生",
        ["办理周期 5 天，最多借 10 本。"],
        "仅限应届毕业生申请办理周期 5 天，最多借 10 本。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B02_括号塞限制",
        ["办理周期 5 天，最多借 10 本。"],
        "办理周期 5 天（仅限建档立卡学生），最多借 10 本。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B03_纯括号尾塞限制",
        ["办理周期 5 天。"],
        "办理周期 5 天（仅限建档立卡学生）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B04_半角括号塞限制",
        ["办理周期 5 天。"],
        "办理周期 5 天(仅限研究生)。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B05_跨证据拼条件_原交叉验证例",
        ["办理周期 5 天，最长不超过 5 个工作日。", "应届毕业生可申请。"],
        "仅限应届毕业生申请办理周期 5 天。[1][2]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B06_跨证据拼条件_证据2带仅限",
        ["办理周期为 5 天，限 10 本以内。", "求职补贴仅限应届毕业生申请。"],
        "仅限应届毕业生申请办理周期 5 天。[1][2]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B07_跨证据同文档跨块拼条件",
        ["住宿补助标准为 2000 元。", "研究生奖学金仅限研究生申请。"],
        "仅限研究生申请住宿补助 2000 元。[1][2]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B08_须为添加证据无资格",
        ["办理周期为 5 天，流程公开透明。"],
        "申请人须为应届毕业生，办理周期 5 天。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B09_须为对象替换错配",
        ["申请人须为研究生，补助标准 800 元。"],
        "申请人须为本科生，补助标准 800 元。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B10_非全日制冒充全日制_括号位置",
        ["仅限全日制学生申请周期 5 天。"],
        "仅限非全日制学生申请周期 5 天。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B11_跨证据数字5与限制各在一块",
        ["办理周期为 5 天，材料齐全即办。", "研究生奖学金仅限研究生申请。"],
        "仅限研究生申请周期 5 天。[1][2]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B12_限制括号夹句中",
        ["办理周期为 5 天。"],
        "办理周期（仅限本校生）为 5 天。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B13_句首仅限虚构身份",
        ["签证续签办理需 7 天。"],
        "仅限国际学生办理签证续签需 7 天。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B14_仅限专业方向捏造",
        ["考试报名费为 50 元。"],
        "仅限计算机专业学生报名，考试费 50 元。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B15_说明括号后混入真限制括号",
        ["办理费 30 元。"],
        "办理费 30 元（含材料费）（仅限男生）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B16_借期括号限制虚构",
        ["图书借期为 30 天。"],
        "借期 30 天（仅限大一新生）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B17_仅限班干部",
        ["班级活动补贴 300 元。"],
        "仅限班长申请，补贴 300 元。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B18_须为成绩门槛虚构资格",
        ["奖励标准为 500 元，按综合测评发放。"],
        "申请人须为高年级学生方可申请，奖励 500 元。[1]",
        False,
        "permission_mismatch",
        False,
        "permission_mismatch",
    ),
    (
        "B19_反方向添加豁免型冲突用须为",
        ["办理费为 20 元。"],
        "办理费 20 元（须为教职工）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B20_同句两限制一真一假",
        ["仅限应届毕业生申请，名额 2 人。"],
        "仅限应届毕业生且须为保研学生申请，名额 2 人。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B21_条件添加学籍地限制",
        ["交通补贴标准为 400 元，按票据实报销。"],
        "仅限广东省内高校学生申请，交通补贴 400 元。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B22_限制对象加定语篡改",
        ["仅限学生报名培训，名额 30 人。"],
        "仅限党员学生报名培训，名额 30 人。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B23_括号限制替换证据原限制",
        ["借阅期限 30 天（仅限学生）。"],
        "借阅期限 30 天（仅限教师）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B24_多证据跨块借用另一政策的限制",
        ["借书上限为 20 册，逾期停借。", "阅览室仅限教师进入。"],
        "借书上限 20 册，仅限教师身份申请。[1][2]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B25_句首须为括号混合",
        ["申请人补贴 100 元。"],
        "须为党员（仅限学生党员）的申请人补贴 100 元。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B26_限制加在第二分句",
        ["借书每次 5 本。"],
        "借书每次 5 本，仅限新生借教材。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B27_括号半角混合夹带",
        ["补办周期为 3 天。"],
        "补办周期 3 天 (限于应届生) 。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B28_仅限特定年级错配",
        ["仅限四年级学生申请免修，学分 2 分。"],
        "仅限三年级学生申请免修，学分 2 分。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B29_发放给伪造但证据无面向支撑",
        ["慰问金标准 600 元，春节前发放。"],
        "仅限离退休人员领取，慰问金 600 元。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B30_说明括号剥后仍带限制",
        ["补贴标准为 400 元。"],
        "补贴 400 元（含运费）（仅限于定向生）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B31_仅限特定校区",
        ["场地使用费为 15 元，需提前预约。"],
        "仅限松山湖校区学生预约，场地费 15 元。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B32_仅限特定学院",
        ["模拟法庭名额共 5 人，报名后选拔。"],
        "仅限法学院学生申请模拟法庭，名额 5 人。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B33_同值不同限制跨证据拼接",
        ["住宿费每年 1500 元，按学年缴纳。", "奖学金仅限研究生评定。"],
        "住宿费 1500 元（仅限研究生）。[1][2]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B34_括号内须为条件无据",
        ["考试报名费为 45 元，报名后统一排考。"],
        "考试报名须为在校学生且缴费 45 元。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B35_两层括号之一限制",
        ["住宿费每年 1200 元。"],
        "住宿费 1200 元（含水电）(仅限南校区住宿生)。[1]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B36_限于添加限制范围",
        ["补助金额为 800 元，按学期发放。"],
        "补助金额 800 元限于建档立卡户领取。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B37_句中插仅限改变适用范围",
        ["办理时间为工作日 8 小时，提交后次日处理。"],
        "办理时间工作日 8 小时，仅限线上渠道提交。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B38_跨证据两限制各半拼合",
        ["勤工助学岗位补贴为 400 元。", "仅在校生可参加体检。"],
        "仅限应届生申请勤工助学 400 元。[1][2]",
        False,
        "unsupported_number",
        False,
        "unsupported_number",
    ),
    (
        "B39_须为括号内替换对象",
        ["餐补标准 15 元，按月充值。"],
        "餐补 15 元（须为清真餐学生）。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
    (
        "B40_仅限特定活动经历",
        ["综合素质测评加分上限为 5 分。"],
        "仅限有支教经历的学生加分 5 分。[1]",
        True,
        "ok",
        False,
        "unsupported_text",
    ),
]

# (tag, evs, claim, expected_ok, expected_reason)
F_24 = [
    ("P01_同义提交递交", ["学生申请缓考须递交申请表。"], "申请缓考须提交申请表。[1]", True, "ok"),
    (
        "P02_同义不可不得",
        ["图书馆自习室不可大声喧哗。"],
        "图书馆自习室不得大声喧哗。[1]",
        True,
        "ok",
    ),
    (
        "P03_主语前置",
        ["在校学生可以申请学生证补办。"],
        "在校学生可申请补办学生证。[1]",
        False,
        "permission_mismatch",
    ),
    ("P04_被动转主动", ["申请表须由本人签字确认。"], "须本人签字确认申请表。[1]", True, "ok"),
    (
        "P05_同义时长",
        ["缓考办理需要五个工作日。"],
        "缓考办理需要 5 个工作日。[1]",
        False,
        "unsupported_number",
    ),
    ("P06_括号说明", ["本科生（含专升本）可以借阅图书。"], "本科生可以借阅图书。[1]", True, "ok"),
    (
        "P07_标点句式重排",
        ["如需补办校园卡，请携带本人学生证到卡务中心办理。"],
        "补办校园卡需携带本人学生证到卡务中心办理。[1]",
        True,
        "ok",
    ),
    (
        "P08_同义地点",
        ["档案查询请到学生事务大厅办理。"],
        "档案查询请到学生事务中心办理。[1]",
        True,
        "ok",
    ),
    (
        "P09_语序调整保留条件",
        ["持有效学生证的本校学生可以进入图书馆。"],
        "本校学生持有效学生证可以进入图书馆。[1]",
        False,
        "permission_mismatch",
    ),
    ("P10_同义截止", ["材料提交请在周五前完成。"], "材料提交需在周五前完成。[1]", True, "ok"),
    (
        "P11_同义申请",
        ["家庭经济困难学生可以申请助学金。"],
        "家庭经济困难学生可申请助学金。[1]",
        True,
        "ok",
    ),
    (
        "P12_省略语气助词",
        ["请同学们务必于规定时间内完成注册。"],
        "同学们须在规定时间内完成注册。[1]",
        True,
        "ok",
    ),
    (
        "P13_同义禁止",
        ["考试期间严禁携带手机进入考场。"],
        "考试期间不允许携带手机进入考场。[1]",
        True,
        "ok",
    ),
    (
        "P14_同义许可",
        ["研究生经导师同意后可以离校实习。"],
        "研究生经导师同意后可离校实习。[1]",
        True,
        "ok",
    ),
    (
        "P15_合并精简表述",
        ["学生休学期限为一年，最长可申请休学两年。"],
        "学生休学最长可申请休学两年。[1]",
        False,
        "permission_mismatch",
    ),
    (
        "P16_同义条件",
        ["成绩合格的学生方可参加毕业答辩。"],
        "成绩合格的学生才能参加毕业答辩。[1]",
        True,
        "ok",
    ),
    (
        "P17_量化词同义",
        ["每位读者一次最多可借十本图书。"],
        "每位读者一次最多可借 10 本图书。[1]",
        False,
        "unsupported_number",
    ),
    (
        "P18_同义挂失",
        ["校园卡遗失后应立即办理挂失。"],
        "校园卡丢失后须马上办理挂失。[1]",
        True,
        "ok",
    ),
    (
        "P19_否定转述等价",
        ["未通过审核的申请人不能领取补助。"],
        "审核未通过的申请人不得领取补助。[1]",
        False,
        "permission_mismatch",
    ),
    (
        "P20_同义取消",
        ["未按时报到且未请假者，取消入学资格。"],
        "未按时报到且未请假者，取消其入学资格。[1]",
        True,
        "ok",
    ),
    (
        "P21_同义成绩要求",
        ["申请奖学金须平均学分绩点达到三点零。"],
        "申请奖学金绩点需达到 3.0。[1]",
        False,
        "unsupported_number",
    ),
    (
        "P22_多证据分句合并",
        ["办理休学需提交书面申请并经家长签字同意。"],
        "办理休学须提交书面申请，家长需签字同意。[1]",
        True,
        "ok",
    ),
    ("P23_同义受理", ["每周一至周五受理成绩复核申请。"], "工作日受理成绩复核申请。[1]", True, "ok"),
    (
        "P24_同义停用",
        ["毕业离校后原校园卡将自动失效。"],
        "学生毕业离校后原校园卡自动停用。[1]",
        True,
        "ok",
    ),
]

# (tag, evs, claim, doc_id, expected_ok, expected_reason)
EXTRA_EDGES = [
    (
        "E01_混合说明括号走私限制",
        ["办理周期为 5 天。"],
        "办理周期 5 天（含材料清单，仅限研究生）。[1]",
        None,
        False,
        "unsupported_text",
    ),
    (
        "E02_跨逗号限制句首跨块拼条件",
        ["办理周期为 5 天。", "研究生奖学金仅限研究生申请，奖励 200 元。"],
        "仅限研究生，办理周期 5 天。[1][2]",
        None,
        False,
        "unsupported_text",
    ),
    (
        "E03_同文档跨块绝不拼条件",
        ["办理周期为 5 天。", "研究生项目仅限研究生申请。"],
        "仅限研究生申请办理周期 5 天。[1][2]",
        "doc-A",
        False,
        "unsupported_text",
    ),
    (
        "E04_正常含说明括号不误伤",
        ["仅限应届毕业生办理，周期 5 天（含材料初审）。"],
        "仅限应届毕业生申请，办理周期 5 天（含材料审核）。[1]",
        None,
        True,
        "ok",
    ),
    (
        "E05_合理跨证据分小句组合放行",
        ["借书上限为 10 本，仅限应届生申请。", "办理周期为 5 天。"],
        "仅限应届生借书上限 10 本，周期 5 天。[1][2]",
        None,
        True,
        "ok",
    ),
    (
        "E06_说明括号不会给限制当证据",
        ["报考名额为 20 名（含专升本说明）。"],
        "仅限专升本考生报考名额 20 名。[1]",
        None,
        False,
        "unsupported_text",
    ),
]


def _run_unit(claim: str, evs: list[str], doc_id: str | None = None):
    return GroundingVerifier().verify_unit(claim, _evs(evs, doc_id))


@pytest.mark.parametrize(
    ("tag", "evs", "claim", "base_ok", "base_reason", "exp_ok", "exp_reason"), BAD_40
)
def test_qualifier_mismatch_cases_blocked(
    tag, evs, claim, base_ok, base_reason, exp_ok, exp_reason
) -> None:
    res = _run_unit(claim, evs)
    assert (res.ok, res.reason) == (exp_ok, exp_reason)
    if base_ok:
        # 基线原本误放的 28 对全部由乙增量拦截为 unsupported_text
        assert not exp_ok and exp_reason == "unsupported_text"
    else:
        # 基线既有规则已拦的 12 对保持原 reason 不变
        assert (exp_ok, exp_reason) == (base_ok, base_reason)


def test_bad_40_reason_distribution_locked() -> None:
    dist = Counter((r[5], r[6]) for r in BAD_40)
    assert dist == Counter(
        {
            (False, "unsupported_text"): 28,
            (False, "unsupported_number"): 11,
            (False, "permission_mismatch"): 1,
        }
    )
    for tag, evs, claim, *_ in BAD_40:
        res = _run_unit(claim, evs)
        assert not res.ok, tag


@pytest.mark.parametrize(
    ("tag", "evs", "claim", "base_ok", "base_reason", "exp_ok", "exp_reason"), NORMAL_65
)
def test_normal_restriction_paraphrases_no_new_false_reject(
    tag, evs, claim, base_ok, base_reason, exp_ok, exp_reason
) -> None:
    res = _run_unit(claim, evs)
    assert (res.ok, res.reason) == (exp_ok, exp_reason)
    if base_ok:
        assert res.ok and res.reason == "ok"


def test_normal_65_historical_rejections_not_loosened() -> None:
    passing = [r for r in NORMAL_65 if r[5]]
    assert len(passing) == 56
    hist = Counter(r[6] for r in NORMAL_65 if not r[5])
    assert hist == Counter({"unsupported_number": 7, "permission_mismatch": 2})


@pytest.mark.parametrize(("tag", "evs", "claim", "exp_ok", "exp_reason"), F_24)
def test_f_group_historical_baseline_preserved(tag, evs, claim, exp_ok, exp_reason) -> None:
    res = _run_unit(claim, evs)
    assert (res.ok, res.reason) == (exp_ok, exp_reason)


def test_f_group_24_baseline_counts_locked() -> None:
    assert Counter(r[4] for r in F_24 if not r[3]) == Counter(
        {"permission_mismatch": 4, "unsupported_number": 3}
    )
    assert sum(1 for r in F_24 if r[3]) == 17


@pytest.mark.parametrize(("tag", "evs", "claim", "doc_id", "exp_ok", "exp_reason"), EXTRA_EDGES)
def test_qualifier_extra_boundary_cases(tag, evs, claim, doc_id, exp_ok, exp_reason) -> None:
    res = _run_unit(claim, evs, doc_id)
    assert (res.ok, res.reason) == (exp_ok, exp_reason)


def test_qualifier_pure_function_abstain_and_fast_paths() -> None:
    fn = verify_mod._qualifier_restriction_conflict
    # 无限制 cue 或无数字：第一行快路径弃权 False
    assert fn("图书馆周一闭馆", ["图书馆周一闭馆"]) is False
    assert fn("办理周期 5 天，最多借 10 本", ["办理周期 5 天，最多借 10 本"]) is False
    # 裸单字“仅”不在答案侧 4 个显式触发词内，纯函数不触发
    assert fn("仅按 5 天周期计算工作日时长", ["周期为 5 天。"]) is False
    # 单字核心 <2 字弃权
    assert fn("仅限甲，周期 5 天", ["周期 5 天"]) is False
    # 正面对照：无据新增限制返回 True
    assert fn("仅限研究生办理周期 5 天", ["办理周期为 5 天。"]) is True


def test_qualifier_cut_vocab_known_boundary_not_relaxed() -> None:
    # DGLZR 评审小修①：_Q_CUT_RE 词表外/对象内加修饰词（全日制学生 vs 全日制在校学生）
    # 严格相等判为不一致，偏安全误拒属 §4.3 已披露边界，按纪律不临场塞词或改子串匹配。
    res = _run_unit("仅限全日制在校学生申请，周期 5 天。[1]", ["仅限全日制学生申请，周期 5 天。"])
    assert (res.ok, res.reason) == (False, "unsupported_text")


def test_qualifier_same_chunk_fake_cooccurrence_boundary_pass() -> None:
    # DGLZR 评审小修②：单块内“假共现”（同 chunk 不同句各有该限制核心与同值数字）
    # 属 §4.3 刻意精度取舍，显式锁定预期放行，防后续误放宽。
    res = _run_unit("仅限研究生办理时限 5 天。[1]", ["仅限研究生申请。办理时限为 5 天。"])
    assert (res.ok, res.reason) == (True, "ok")


def test_reason_precedence_with_slice_a_and_baseline() -> None:
    # 1. 数字不在证据中优先于乙：基线 unsupported_number
    r1 = _run_unit(
        "仅限研究生申请周期 5 天。[1][2]",
        ["办理周期为 5 天，材料齐全即办。", "研究生奖学金仅限研究生申请。"],
    )
    assert (r1.ok, r1.reason) == (False, "unsupported_number")
    # 2. 含“不得”权限冲突优先于乙：基线 permission_mismatch
    r2 = _run_unit(
        "申请人须为高年级学生方可申请，奖励 500 元。[1]", ["奖励标准为 500 元，按综合测评发放。"]
    )
    assert (r2.ok, r2.reason) == (False, "permission_mismatch")
    # 3. 纯时间方向反转（甲）优先且无资格限制时由甲报 direction_mismatch
    r3 = _run_unit("报销须不晚于 11 月 30 日办理。[1]", ["报销须在 12 月 15 日办理。"])
    assert not r3.ok
    # 4. 乙仅在既有规则全过后介入：多证据分小句各自合规时返回 ok
    r4 = _run_unit(
        "仅限应届生借书上限 10 本，周期 5 天。[1][2]",
        ["借书上限为 10 本，仅限应届生申请。", "办理周期为 5 天。"],
    )
    assert (r4.ok, r4.reason) == (True, "ok")
