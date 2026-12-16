"""按 scoring_rubric_v3 重评 20 题校准样本的 C 判定与六维分。

- 判定按要点覆盖率阈值（>=0.85 correct; 0.5~0.85 partial; <0.5 incorrect）
- 六维分逐维独立给出，禁止由判定套用统一分值
- 每题记录 rationale，便于人工复核
- 旧评分键备份为 calibration_key_v3_pre_rubric3.json
"""
import json
import shutil
from pathlib import Path

BASE = Path("evaluation/results/c_in_session_judge_v3/human_calibration")
KEY = BASE / "calibration_key_v3.json"
BAK = BASE / "calibration_key_v3_pre_rubric3.json"
DIMS = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]

# verdict, {dim: score}, 覆盖判断, 打分依据
REVIEW = {
    "R01": ("correct",      (4, 4, 3, 4, 4, 3), "主断言'概念出现分化'命中；'结合物质经济基础'为次要子项，RAG 亦声明该细节无法回答", "分化表现有据但夹带蒲鲁东论战等题外展开，物质基础未覆盖故完整性扣"),
    "R03": ("correct",      (5, 5, 4, 5, 5, 4), "3要点：国家(含伦理整合)hit、人的解放hit、无产阶级hit；司法为题干附带项非要点", "要点全覆盖且引用到位；司法环节缺证记完整性小扣，篇幅偏长"),
    "R04": ("correct",      (4, 4, 4, 4, 4, 2), "2要点：停留黑格尔框架hit、特殊利益领域hit(以物质/私人利益表述)", "要点覆盖但枚举七个时期、严重堆砌，简洁性降至2"),
    "R05": ("correct",      (5, 5, 5, 5, 5, 3), "2要点：黑格尔特殊/普遍hit、马克思现实出发hit", "要点全覆盖引用充分；展开较多故简洁性3"),
    "R06": ("partially_correct", (4, 4, 3, 4, 4, 3), "2要点：政治解放保留利己主义hit，'形式普遍性'RAG自述无正面定义=partial；人的解放hit →(1+0.5)/2=0.75", "覆盖面2/3，形式普遍性缺证记完整性扣；引用整体可靠"),
    "R07": ("correct",      (4, 4, 4, 5, 4, 2), "2要点：思辨唯心论hit、转向经济关系hit", "要点覆盖但列五条原因、冗长，简洁性2"),
    "R08": ("partially_correct", (4, 4, 3, 4, 4, 3), "2要点：需要体系hit；'物质生活关系总和'RAG明确称无法依证据说明=miss →0.5", "仅覆盖一半要点，完整性3；已诚实声明故忠实度不重罚"),
    "R09": ("partially_correct", (4, 4, 3, 4, 4, 3), "3要点：需要体系hit、司法保护所有权miss、警察同业公会hit →2/3=0.667", "司法功能缺失，完整性3；三环节定位本身有据"),
    "R10": ("correct",      (4, 4, 5, 4, 4, 2), "2要点：青年马克思前理解hit、概念史演变hit", "两篇互补关系覆盖充分；三段式长篇展开，简洁性2"),
    "R11": ("correct",      (5, 4, 4, 4, 5, 3), "3要点：现实关系hit、上升到政治存在hit、出自法哲学批判文献hit", "核心引文精确、引用强；其余文献未论及如实说明"),
    "R13": ("correct",      (5, 5, 5, 5, 4, 4), "2要点：国家决定市民社会hit、市民社会决定国家hit", "对比清晰无事实错误；引用稍弱于最优"),
    "R14": ("correct",      (5, 5, 5, 4, 4, 4), "2要点：等级要素立法中介hit、同业公会伦理整合hit", "两环节区分明确，无关键错误"),
    "R16": ("correct",      (4, 4, 3, 4, 5, 3), "2要点：所有制与分工(私有+分工)hit、交往异化物象化hit；但RAG的二重性框架与要点措辞不同", "要点实质覆盖但表述错位，完整性3；引用充分"),
    "R19": ("partially_correct", (3, 4, 3, 4, 4, 2), "2要点：宗教批判起点partial(仅提及青年黑格尔派未落实宗教批判)、共产主义思想资源partial(仅为'并非没有可能'推断) →0.5", "两要点均为推断/缺证，忠实度与完整性偏低；篇幅长且自述证据不足"),
    "R20": ("partially_correct", (5, 4, 2, 4, 4, 4), "2要点：三论稿篇目hit；'文本节点含德意志意识形态'RAG明确称无此说法=miss →0.5", "诚实拒答该子项，忠实度高；但一半问题未覆盖，完整性仅2"),
}

# 空白题沿用 correct_refusal，六维为空
BLANK = {"R02", "R12", "R15", "R17", "R18"}

def main():
    key = json.load(open(KEY, encoding="utf-8"))
    shutil.copy(KEY, BAK)

    for row in key["rows"]:
        c = row["code"]
        if c in BLANK:
            row["c_verdict"] = "correct_refusal"
            row["c_scores"] = {}
            row["rubric3_rationale"] = "空白题：明确说明知识源无法回答且未编造事实"
            continue
        verdict, scores, cov, why = REVIEW[c]
        row["c_verdict"] = verdict
        row["c_scores"] = {d: s for d, s in zip(DIMS, scores)}
        row["rubric3_rationale"] = f"覆盖：{cov}｜打分：{why}"
    key["rubric"] = "scoring_rubric_v3.md"
    key["note"] = "v3 20题评分键；C 按 rubric v3 重评（要点覆盖判定 + 六维独立打分），旧版备份 pre_rubric3。"
    with open(KEY, "w", encoding="utf-8") as f:
        json.dump(key, f, ensure_ascii=False, indent=2)
    print("rewrote", KEY, "backup", BAK)

if __name__ == "__main__":
    main()
