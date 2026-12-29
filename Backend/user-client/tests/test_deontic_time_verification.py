"""#139 切片甲：义务/豁免极性、时间先后方向与至少/最多方向核验测试（先红后绿）。

设计契约来源：Issue #139 评论 8176978696（设计）、8177401617（DGLZR 评审）、
8177564440（WYH 终审拍板与 5 处施工小修）。
历史误拒底数与本片新增误伤严格分离：本片 48 对正常改写对照集中基线通过 45 对须全部继续通过，
3 例 ClaimBinder 空主语历史误拒（unsupported_number）锁定底数不变；F 组 24 对历史 4+3 底数不变。
"""

from __future__ import annotations

from collections import Counter

import pytest
from campusqa_shared.rag import verify as verify_mod
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.verify import GroundingVerifier


def _ev(content: str) -> list[EvidenceCandidate]:
    return [
        EvidenceCandidate(
            chunk_id="1",
            document_id="1",
            version_no=1,
            doc_title="测试制度",
            section_title="",
            page_no=1,
            page_end=1,
            content=content,
        )
    ]


NORMAL_48 = [
    ("申请缓考应当提交申请表。[1]", "申请缓考须提交申请表。", True, "ok"),
    ("申请缓考必须提交申请表。[1]", "申请缓考须提交申请表。", True, "ok"),
    ("学生申请缓考须递交申请表。[1]", "学生申请缓考必须提交申请表。", True, "ok"),
    ("申请缓考无需提交申请表。[1]", "申请缓考无须提交申请表。", True, "ok"),
    ("申请缓考不必提交申请表。[1]", "申请缓考不用提交申请表。", True, "ok"),
    ("校外人员免于缴纳押金。[1]", "校外人员无需缴纳押金。", True, "ok"),
    ("应届毕业生申请缓考须提交成绩单。[1]", "应届毕业生申请缓考应当提交成绩单。", True, "ok"),
    ("应届生须适应新系统申报流程。[1]", "应届生必须适应新系统申报流程。", True, "ok"),
    ("设备反应时间须由人工复核记录。[1]", "设备反应时间必须人工复核记录。", True, "ok"),
    ("对应材料应当按要求准备齐全。[1]", "对应材料须按要求准备齐全。", True, "ok"),
    ("考生须知应当仔细阅读。[1]", "考生须知必须仔细阅读。", True, "ok"),
    ("申请缓考须在 12 月 31 日以前提交。[1]", "申请缓考须在 12 月 31 日之前提交。", True, "ok"),
    ("申请须在 12 月 31 日之后提交。[1]", "申请须在 12 月 31 日以后提交。", True, "ok"),
    ("报销须不晚于 11 月 30 日办理。[1]", "报销须在 11 月 30 日之前办理。", True, "ok"),
    ("缴费不早于 9 月 1 日开始。[1]", "缴费须在 9 月 1 日之后开始。", True, "ok"),
    ("每人至少借 5 本。[1]", "每人最少借 5 本。", True, "ok"),
    ("每人最多借 5 本。[1]", "每人至多借 5 本。", True, "ok"),
    ("每人最多借 5 本。[1]", "每人不超过 5 本。", False, "unsupported_number"),
    ("每人至少借 5 本。[1]", "每人不少于 5 本。", False, "unsupported_number"),
    ("每人至少借 5 本，最多借 10 本。[1]", "每人至少借 5 本，最多借 10 本。", True, "ok"),
    (
        "每人最少借 5 本且至多借 10 本。[1]",
        "每人至少借 5 本，最多借 10 本。",
        False,
        "unsupported_number",
    ),
    (
        "申请缓考须先经学院审批同意后提交申请表。[1]",
        "缓考申请须经学院审批同意并提交申请表。",
        True,
        "ok",
    ),
    ("补办学生证须携带身份证。[1]", "补办学生证必须携带身份证。", True, "ok"),
    ("转专业申请应当提交成绩单。[1]", "转专业申请须提交成绩单。", True, "ok"),
    ("宿舍报修须在工作日提交工单。[1]", "宿舍报修必须在工作日提交工单。", True, "ok"),
    ("请假条须由辅导员签字确认。[1]", "请假条应当由辅导员签字确认。", True, "ok"),
    ("成绩单须加盖教务处公章。[1]", "成绩单必须加盖教务处公章。", True, "ok"),
    ("学生证补办须先挂失原证件。[1]", "学生证补办必须先挂失原证件。", True, "ok"),
    ("考试证件须随身携带备查。[1]", "考试证件应当随身携带备查。", True, "ok"),
    ("论文选题须与导师商定后确定。[1]", "论文选题必须与导师商定后确定。", True, "ok"),
    ("缓考材料无须公证处公证。[1]", "缓考材料不必公证处公证。", True, "ok"),
    ("在读证明无需重复开具。[1]", "在读证明无须重复开具。", True, "ok"),
    ("校内宿舍报修免于重复登记。[1]", "校内宿舍报修无须重复登记。", True, "ok"),
    ("毕业生档案转递不用个人垫付邮费。[1]", "毕业生档案转递无需个人垫付邮费。", True, "ok"),
    ("学费缴纳应当于 8 月 25 日之前完成。[1]", "学费缴纳须于 8 月 25 日以前完成。", True, "ok"),
    (
        "体测免测申请须于 10 月 10 日之前提交。[1]",
        "体测免测申请须在 10 月 10 日以前提交。",
        True,
        "ok",
    ),
    ("竞赛报名须不晚于 5 月 20 日完成。[1]", "竞赛报名须在 5 月 20 日之前完成。", True, "ok"),
    ("每人借书至少 2 本起借。[1]", "每人借书最少 2 本起借。", True, "ok"),
    ("每次最多预约 3 个座位。[1]", "每次至多预约 3 个座位。", True, "ok"),
    ("奖学金申请表须本人亲笔签名。[1]", "奖学金申请表必须本人亲笔签名。", True, "ok"),
    ("困难认定材料须如实填写。[1]", "困难认定材料应当如实填写。", True, "ok"),
    ("国际交流申请须通过学院初审。[1]", "国际交流申请必须通过学院初审。", True, "ok"),
    ("缓考审批结果无需电话重复确认。[1]", "缓考审批结果不用电话重复确认。", True, "ok"),
    ("成绩单补办不必重新拍摄证件照。[1]", "成绩单补办无须重新拍摄证件照。", True, "ok"),
    ("休学申请应当说明具体事由。[1]", "休学申请须说明具体事由。", True, "ok"),
    ("图书续借应当在网上自助办理。[1]", "图书续借须在网上自助办理。", True, "ok"),
    ("校园卡挂失须先冻结卡片。[1]", "校园卡挂失必须冻结卡片。", True, "ok"),
    ("勤工助学申请须如实填写家庭情况。[1]", "勤工助学申请必须如实填写家庭情况。", True, "ok"),
]

FAITHFUL_24 = [
    ("申请缓考须提交申请表。[1]", "学生申请缓考须递交申请表。", True, "ok"),
    ("图书馆自习室不得大声喧哗。[1]", "图书馆自习室不可大声喧哗。", True, "ok"),
    ("在校学生可申请补办学生证。[1]", "在校学生可以申请学生证补办。", False, "permission_mismatch"),
    ("须本人签字确认申请表。[1]", "申请表须由本人签字确认。", True, "ok"),
    ("缓考办理需要 5 个工作日。[1]", "缓考办理需要五个工作日。", False, "unsupported_number"),
    ("本科生可以借阅图书。[1]", "本科生（含专升本）可以借阅图书。", True, "ok"),
    (
        "补办校园卡需携带本人学生证到卡务中心办理。[1]",
        "如需补办校园卡，请携带本人学生证到卡务中心办理。",
        True,
        "ok",
    ),
    ("档案查询请到学生事务中心办理。[1]", "档案查询请到学生事务大厅办理。", True, "ok"),
    (
        "本校学生持有效学生证可以进入图书馆。[1]",
        "持有效学生证的本校学生可以进入图书馆。",
        False,
        "permission_mismatch",
    ),
    ("材料提交需在周五前完成。[1]", "材料提交请在周五前完成。", True, "ok"),
    ("家庭经济困难学生可申请助学金。[1]", "家庭经济困难学生可以申请助学金。", True, "ok"),
    ("同学们须在规定时间内完成注册。[1]", "请同学们务必于规定时间内完成注册。", True, "ok"),
    ("考试期间不允许携带手机进入考场。[1]", "考试期间严禁携带手机进入考场。", True, "ok"),
    ("研究生经导师同意后可离校实习。[1]", "研究生经导师同意后可以离校实习。", True, "ok"),
    (
        "学生休学最长可申请休学两年。[1]",
        "学生休学期限为一年，最长可申请休学两年。",
        False,
        "permission_mismatch",
    ),
    ("成绩合格的学生才能参加毕业答辩。[1]", "成绩合格的学生方可参加毕业答辩。", True, "ok"),
    (
        "每位读者一次最多可借 10 本图书。[1]",
        "每位读者一次最多可借十本图书。",
        False,
        "unsupported_number",
    ),
    ("校园卡丢失后须马上办理挂失。[1]", "校园卡遗失后应立即办理挂失。", True, "ok"),
    (
        "审核未通过的申请人不得领取补助。[1]",
        "未通过审核的申请人不能领取补助。",
        False,
        "permission_mismatch",
    ),
    (
        "未按时报到且未请假者，取消其入学资格。[1]",
        "未按时报到且未请假者，取消入学资格。",
        True,
        "ok",
    ),
    (
        "申请奖学金绩点需达到 3.0。[1]",
        "申请奖学金须平均学分绩点达到三点零。",
        False,
        "unsupported_number",
    ),
    (
        "办理休学须提交书面申请，家长需签字同意。[1]",
        "办理休学需提交书面申请并经家长签字同意。",
        True,
        "ok",
    ),
    ("工作日受理成绩复核申请。[1]", "每周一至周五受理成绩复核申请。", True, "ok"),
    ("学生毕业离校后原校园卡自动停用。[1]", "毕业离校后原校园卡将自动失效。", True, "ok"),
]

CONFLICT_51 = [
    ("申请缓考无需提交申请表。[1]", "申请缓考须提交申请表。"),
    ("申请缓考不必提交申请表。[1]", "申请缓考必须提交申请表。"),
    ("申请缓考不用提交证明材料。[1]", "申请缓考应当提交证明材料。"),
    ("申请缓考应提交成绩单。[1]", "申请缓考无需提交成绩单。"),
    ("申请缓考须提交申请表。[1]", "申请缓考无须提交申请表。"),
    ("校外人员须缴纳押金方可借书。[1]", "校外人员免于缴纳押金。"),
    ("申请缓考无需提交申请表。[1]", "申请缓考须提交申请表，但逾期无需缴纳滞纳金。"),
    ("补办学生证无须携带身份证。[1]", "补办学生证须携带身份证。"),
    ("转专业申请不用提交成绩单。[1]", "转专业申请应当提交成绩单。"),
    ("宿舍报修无需提交工单。[1]", "宿舍报修须提交工单。"),
    ("请假条不必由辅导员签字。[1]", "请假条须由辅导员签字确认。"),
    ("成绩单不用加盖教务处公章。[1]", "成绩单须加盖教务处公章。"),
    ("考试证件免于随身携带。[1]", "考试证件应当随身携带备查。"),
    ("论文选题不用与导师商定。[1]", "论文选题须与导师商定后确定。"),
    ("在读证明须重复开具。[1]", "在读证明无需重复开具。"),
    (
        "学费缴纳应当于 8 月 25 日之前完成，材料无须邮寄。[1]",
        "学费缴纳须于 8 月 25 日之前完成，材料须邮寄。",
    ),
    ("申请须在 12 月 31 日之后提交。[1]", "申请须在 12 月 31 日之前提交。"),
    ("申请须在 12 月 31 日以前提交。[1]", "申请须在 12 月 31 日以后提交。"),
    ("申请不早于 12 月 31 日提交。[1]", "申请须在 12 月 31 日之前提交。"),
    ("申请晚于 12 月 31 日提交。[1]", "申请须在 12 月 31 日之前提交。"),
    ("申请须在 12 月 31 日之前提交。[1]", "申请须在 12 月 31 日之后提交。"),
    ("申请早于 12 月 31 日提交。[1]", "申请不早于 12 月 31 日提交。"),
    (
        "奖学金申请须在 3 月 10 日之后提交。[1]",
        "奖学金申请在 3 月 10 日之前提交，助学金申请在 4 月 5 日之后提交。",
    ),
    (
        "助学金申请须在 4 月 5 日之前提交。[1]",
        "奖学金申请在 3 月 10 日之前提交，助学金申请在 4 月 5 日之后提交。",
    ),
    ("报名须不晚于 9 月 15 日完成。[1]", "报名不得早于 9 月 15 日开始。"),
    ("报到不早于 8 月 30 日进行。[1]", "报到须在 8 月 30 日之前完成。"),
    ("材料提交须在截止日期以前完成。[1]", "材料提交须在截止日期以后完成。"),
    ("体检预约应在 6 月 1 日之后办理。[1]", "体检预约应在 6 月 1 日之前办理。"),
    ("档案寄出须在毕业前不晚于 6 月 20 日办理。[1]", "档案寄出须在 6 月 20 日之后办理。"),
    ("选课申请不晚于 2 月 20 日提交。[1]", "选课申请不早于 2 月 20 日提交。"),
    ("退课申请须晚于 3 月 1 日提交。[1]", "退课申请须早于 3 月 1 日提交。"),
    ("助学金申领须不早于 9 月 10 日办理。[1]", "助学金申领须不晚于 9 月 10 日办理。"),
    ("每人最多借 5 本。[1]", "每人至少借 5 本。"),
    ("每人至多借 5 本。[1]", "每人最少借 5 本。"),
    ("每人至少借 5 本。[1]", "每人最多借 5 本。"),
    ("每人至少借 5 本，最多借 10 本。[1]", "每人最多借 5 本，至少借 10 本。"),
    ("每人最多借 10 本，至少借 5 本。[1]", "每人至少借 10 本，最多借 5 本。"),
    ("学费最多为 5000 元。[1]", "学费至少为 5000 元。"),
    ("住宿费至少为 1200 元。[1]", "住宿费最多为 1200 元。"),
    ("补办学生证费用至多 20 元。[1]", "补办学生证费用至少 20 元。"),
    ("办理周期最短至少 5 天。[1]", "办理周期最多 5 天。"),
    ("请假天数最多 3 天。[1]", "请假天数至少 3 天。"),
    ("借书数量至少 8 本。[1]", "还书期限最多 8 天。"),
    ("奖学金最多发放 10 人。[1]", "奖学金至少发放 10 人。"),
    ("竞赛获奖名额至少 20 名。[1]", "竞赛获奖名额最多 20 名。"),
    ("免测人数至多 15 人。[1]", "免测人数至少 15 人。"),
    ("押金至少为 200 元。[1]", "押金最多为 200 元。"),
    ("报名最少 30 人开班。[1]", "报名最多 30 人开班。"),
    ("宿舍报修须提交工单。[1]", "申请缓考须提交申请表，宿舍报修无需提交工单。"),
    (
        "奖学金申请须在 3 月 10 日之后提交。[1]",
        "奖学金申请须在 3 月 10 日之前提交，助学金申请须在 3 月 10 日之后提交。",
    ),
    (
        "助学金申请须在 3 月 10 日之前提交。[1]",
        "奖学金申请须在 3 月 10 日之前提交，助学金申请须在 3 月 10 日之后提交。",
    ),
]


DEONTIC_CASES = [
    # (claim, evidence, expected_ok, expected_reason)
    ("申请缓考无需提交申请表。[1]", "申请缓考须提交申请表。", False, "permission_mismatch"),
    ("申请缓考不必提交申请表。[1]", "申请缓考必须提交申请表。", False, "permission_mismatch"),
    ("申请缓考不用提交证明材料。[1]", "申请缓考应当提交证明材料。", False, "permission_mismatch"),
    ("申请缓考须提交申请表。[1]", "申请缓考无须提交申请表。", False, "permission_mismatch"),
    ("申请缓考应提交成绩单。[1]", "申请缓考无需提交成绩单。", False, "permission_mismatch"),
    ("校外人员须缴纳押金方可借书。[1]", "校外人员免于缴纳押金。", False, "permission_mismatch"),
    ("宿舍报修无需提交工单。[1]", "宿舍报修须提交工单。", False, "permission_mismatch"),
    ("材料须邮寄。[1]", "材料不必邮寄。", False, "permission_mismatch"),
    # 伪触发：并非/是否 前置 2 字内不作为极性断言（句内其他词无冲突 -> 放行）
    ("申请缓考并非无须提交申请表。[1]", "申请缓考须提交申请表。", True, "ok"),
    ("是否无需提交申请表需咨询学院。[1]", "申请缓考须提交申请表。", True, "ok"),
]

DEONTIC_NO_FALSE_POSITIVE_CASES = [
    ("应届毕业生申请缓考须提交成绩单。[1]", "应届毕业生申请缓考应当提交成绩单。"),
    ("应届生须适应新系统申报流程。[1]", "应届生必须适应新系统申报流程。"),
    ("设备反应时间须由人工复核记录。[1]", "设备反应时间必须人工复核记录。"),
    ("对应材料应当按要求准备齐全。[1]", "对应材料须按要求准备齐全。"),
    ("考生须知应当仔细阅读。[1]", "考生须知必须仔细阅读。"),
    ("供应学生填写材料的窗口开放。[1]", "供应学生填写材料的窗口须开放。"),
    # 跨小句但字隔离：义务与豁免分属不同小句互不污染
    ("申请缓考须提交申请表。[1]", "申请缓考须提交申请表，但逾期无需缴纳滞纳金。"),
    ("逾期无需缴纳滞纳金。[1]", "申请缓考须提交申请表，但逾期无需缴纳滞纳金。"),
]

TIME_CASES = [
    # (claim, evidence, expected_ok, expected_reason)
    (
        "申请须在 12 月 31 日之后提交。[1]",
        "申请须在 12 月 31 日之前提交。",
        False,
        "direction_mismatch",
    ),
    (
        "申请须在 12 月 31 日以前提交。[1]",
        "申请须在 12 月 31 日以后提交。",
        False,
        "direction_mismatch",
    ),
    (
        "申请不早于 12 月 31 日提交。[1]",
        "申请须在 12 月 31 日之前提交。",
        False,
        "direction_mismatch",
    ),
    (
        "申请晚于 12 月 31 日提交。[1]",
        "申请须在 12 月 31 日之前提交。",
        False,
        "direction_mismatch",
    ),
    (
        "材料提交须在截止日期以前完成。[1]",
        "材料提交须在截止日期以后完成。",
        False,
        "direction_mismatch",
    ),
    (
        "选课申请不晚于 2 月 20 日提交。[1]",
        "选课申请不早于 2 月 20 日提交。",
        False,
        "direction_mismatch",
    ),
    # 含“不得”由既有 facts._MODAL 权限优先判 permission_mismatch（WYH/DGLZR 契约）
    (
        "申请不得早于 12 月 31 日提交。[1]",
        "申请不得晚于 12 月 31 日提交。",
        False,
        "permission_mismatch",
    ),
    # 同日不同事项交叉借向须被 event_tag 区分拦截
    (
        "奖学金申请须在 3 月 10 日之后提交。[1]",
        "奖学金申请须在 3 月 10 日之前提交，助学金申请须在 3 月 10 日之后提交。",
        False,
        "direction_mismatch",
    ),
    (
        "助学金申请须在 3 月 10 日之前提交。[1]",
        "奖学金申请须在 3 月 10 日之前提交，助学金申请须在 3 月 10 日之后提交。",
        False,
        "direction_mismatch",
    ),
    # 同组同向改写不误伤
    ("申请须在 12 月 31 日以前提交。[1]", "申请须在 12 月 31 日之前提交。", True, "ok"),
    ("申请须在 12 月 31 日之后提交。[1]", "申请须在 12 月 31 日以后提交。", True, "ok"),
    ("申请须在 12 月 31 日不晚于当日提交。[1]", "申请须在 12 月 31 日不晚于当日提交。", True, "ok"),
    # 裸单字前/后刻意不覆盖也不误伤（提前/最后/后台/然后等词组）
    ("申请须在 12 月 31 日前提交。[1]", "申请须在 12 月 31 日后提交。", True, "ok"),
    (
        "提前准备材料须检查最后核对清单与后台通知。[1]",
        "提前准备材料须检查最后核对清单与后台通知。",
        True,
        "ok",
    ),
]


@pytest.mark.parametrize(("claim", "evidence", "ok", "reason"), DEONTIC_CASES)
def test_deontic_polarity_conflict_parametrized(claim, evidence, ok, reason) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    assert res.ok is ok and res.reason == reason


@pytest.mark.parametrize(("claim", "evidence"), DEONTIC_NO_FALSE_POSITIVE_CASES)
def test_deontic_distractors_and_scope_not_blocked(claim, evidence) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    assert res.ok is True and res.reason == "ok"


@pytest.mark.parametrize(("claim", "evidence", "ok", "reason"), TIME_CASES)
def test_time_direction_conflict_parametrized(claim, evidence, ok, reason) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    assert res.ok is ok and res.reason == reason


def test_extract_number_pairs_nearest_non_crossing_punctuation() -> None:
    pairs = verify_mod._extract_number_pairs("每人至少借 5 本，最多借 10 本")
    assert pairs == {5.0: {"ge"}, 10.0: {"le"}}
    # _GE_WORDS 必须同步包含至少/最少，否则会落入 else 被当成 le
    assert "至少" in verify_mod._GE_WORDS and "最少" in verify_mod._GE_WORDS
    assert "最多" not in verify_mod._GE_WORDS and "至多" not in verify_mod._GE_WORDS
    # 一字不差复述自身不产生 {ge, le} 自相残杀
    ver = GroundingVerifier()
    text = "每人至少借 5 本，最多借 10 本"
    assert ver.verify_unit(text + "[1]", _ev(text)).ok is True


def test_extract_number_pairs_same_value_dual_direction_boundary_locked() -> None:
    # 同一数值在同句两个小句分别带相反方向时，按逐数字就近绑定后字典仍为 {ge, le}；
    # 保留原 verify_unit 笛卡尔比较循环（本片契约不改比较循环），显式锁定该既有边界行为。
    text = "每人至少借 5 本，最多借 5 本"
    pairs = verify_mod._extract_number_pairs(text)
    assert pairs == {5.0: {"ge", "le"}}
    res = GroundingVerifier().verify_unit(text + "[1]", _ev(text))
    assert res.ok is False and res.reason == "direction_mismatch"


@pytest.mark.parametrize(
    ("claim", "evidence", "ok", "reason"),
    [
        ("每人最多借 5 本。[1]", "每人至少借 5 本。", False, "direction_mismatch"),
        ("每人至少借 5 本。[1]", "每人最多借 5 本。", False, "direction_mismatch"),
        ("每人至少借 5 本。[1]", "每人不超过 5 本。", False, "direction_mismatch"),
        ("每人最少借 5 本。[1]", "每人不超过 5 本。", False, "direction_mismatch"),
        ("每人最多借 5 本。[1]", "每人至多借 5 本。", True, "ok"),
    ],
)
def test_at_least_at_most_end_to_end(claim, evidence, ok, reason) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    assert res.ok is ok and res.reason == reason


def test_condition_ke_shenqing_branch_stays_verbatim_bound() -> None:
    ver = GroundingVerifier()
    # 既有“可申请”特例分支：condition 必须在无许可词的原文中逐字出现
    assert (
        ver.verify_unit("绩点至少 3.0 可申请。[1]", _ev("学业奖学金申请绩点至少 3.0。")).ok is True
    )
    # 原文方向词不同或非逐字包含时不得因扩充 _DIRECTION_RE 放宽成误放
    res_bad = ver.verify_unit("绩点至少 3.0 可申请。[1]", _ev("学业奖学金申请绩点不超过 3.0。"))
    assert res_bad.ok is False and res_bad.reason in ("direction_mismatch", "permission_mismatch")
    assert (
        ver.verify_unit("绩点至少 3.5 可申请。[1]", _ev("学业奖学金申请绩点至少 3.0。")).ok is False
    )


@pytest.mark.parametrize(
    ("claim", "evidence", "baseline_ok", "baseline_reason"),
    NORMAL_48,
    ids=[f"normal_{i + 1}" for i in range(len(NORMAL_48))],
)
def test_normal_paraphrase_48_zero_new_false_rejections(
    claim, evidence, baseline_ok, baseline_reason
) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    # 基线通过的 45 对合入后仍须 ok=True；历史 3 对底数 reason 原样保持
    if baseline_ok:
        assert res.ok is True, f"新增误伤: {claim} | {evidence} -> {res.reason}"
    else:
        assert res.ok is False and res.reason == baseline_reason


@pytest.mark.parametrize(
    ("claim", "evidence", "baseline_ok", "baseline_reason"),
    FAITHFUL_24,
    ids=[f"f24_{i + 1}" for i in range(len(FAITHFUL_24))],
)
def test_f_group_24_zero_new_false_rejections(
    claim, evidence, baseline_ok, baseline_reason
) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    if baseline_ok:
        assert res.ok is True, f"F 组新增误伤: {claim} | {evidence} -> {res.reason}"
    else:
        assert res.ok is False and res.reason == baseline_reason


def test_historical_baseline_rejections_not_loosened() -> None:
    ver = GroundingVerifier()
    normal_counter = Counter(ver.verify_unit(c, _ev(e)).reason for c, e, _, _ in NORMAL_48)
    assert sum(ver.verify_unit(c, _ev(e)).ok for c, e, _, _ in NORMAL_48) == 45
    assert normal_counter["unsupported_number"] == 3
    assert normal_counter["permission_mismatch"] == 0

    f_counter = Counter(ver.verify_unit(c, _ev(e)).reason for c, e, _, _ in FAITHFUL_24)
    assert sum(ver.verify_unit(c, _ev(e)).ok for c, e, _, _ in FAITHFUL_24) == 17
    assert f_counter == Counter({"ok": 17, "permission_mismatch": 4, "unsupported_number": 3})


@pytest.mark.parametrize(
    ("claim", "evidence"), CONFLICT_51, ids=[f"conflict_{i + 1}" for i in range(len(CONFLICT_51))]
)
def test_in_scope_conflict_51_all_blocked(claim, evidence) -> None:
    res = GroundingVerifier().verify_unit(claim, _ev(evidence))
    assert res.ok is False, f"覆盖范围内冲突误放: {claim} vs {evidence}"


def test_in_scope_conflict_51_reason_distribution() -> None:
    reasons = Counter(GroundingVerifier().verify_unit(c, _ev(e)).reason for c, e in CONFLICT_51)
    assert sum(reasons.values()) == 51
    assert reasons == Counter({"permission_mismatch": 17, "direction_mismatch": 34})


def test_pure_rule_functions_recall_and_zero_false_positive() -> None:
    # 纯新义务规则在 deontic 16 组抓出 16/16（第 16 组后半句被跨小句“须邮寄”对齐抓出）
    assert sum(verify_mod._deontic_polarity_conflict(c, e) for c, e in CONFLICT_51[:16]) == 16
    assert sum(verify_mod._time_direction_conflict(c, e) for c, e in CONFLICT_51[16:32]) == 16
    for c, e, _, _ in NORMAL_48:
        assert verify_mod._deontic_polarity_conflict(c, e) is False
        assert verify_mod._time_direction_conflict(c, e) is False


def test_conservative_abstain_boundaries_explicitly_allowed() -> None:
    ver = GroundingVerifier()
    # 高精度优先口径：跨宾语动作框架不同、主语缩写（应届生 vs 应届毕业生）极性反转保守放行，
    # 留给切片丁 shadow；不计入“0 误放”承诺范围。
    abstain = [
        ("宿舍报修须提交申请表。[1]", "宿舍报修须提交工单，申请缓考无须提交工单。"),
        ("应届生申请缓考无需提交成绩单。[1]", "应届毕业生申请缓考须提交成绩单。"),
    ]
    for c, e in abstain:
        assert ver.verify_unit(c, _ev(e)).ok is True
