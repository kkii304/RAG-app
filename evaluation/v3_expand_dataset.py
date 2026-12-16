"""v3 扩展：从 60 题试点扩到 150 题（125 核心 + 25 变体）。

规则与试点完全一致：自然问句、按小标题归纳、跨文档必经 ≥2 篇、空白题为
主题相关但语料无答案的近邻概念题。复用 v3_generate_gold 的 build/evidence_for。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.v3_generate_gold import (
    ALL_DOCS, DS, INDEX_VERSION, SEEDS, VARIANT_QUESTIONS, S, build, jl, wj,
)

# ---------- 新增单文档概括题 15 道（s011-s025）----------
EXTRA_S = [
    S("gold3-s011", "single_doc_fact", "黑格尔的市民社会概念与斯密的国民经济学之间是什么关系？",
      ["黑格尔的市民社会概念以国民经济学为背景", "《法哲学》相当于黑格尔的国民经济学", "黑格尔继承了斯密关于市民社会的经济规定"],
      [("paper_02", 4, "斯密"), ("paper_02", 1, "国民经济学")], "dev", "concept_summary", "L4"),
    S("gold3-s012", "single_doc_fact", "在马克思与黑格尔的关系上，“同一”还是“对立”这一争论的焦点是什么？",
      ["争论焦点在于马克思是否简单颠倒黑格尔的国家与市民社会关系", "马克思坚持国家与市民社会的分离和对立而非同一"],
      [("paper_02", 8, "同一"), ("paper_02", 7, "对立")], "test", "point_summary", "L4"),
    S("gold3-s013", "single_doc_fact", "在家庭、市民社会与国家的关系上，黑格尔与马克思各自如何界定？",
      ["黑格尔把家庭与市民社会视为特殊利益的领域，国家为普遍性", "马克思从家庭和市民社会的现实出发重释二者的关系"],
      [("paper_04", 2, "家庭"), ("paper_04", 1, "普遍物")], "dev", "concept_summary", "L4"),
    S("gold3-s014", "single_doc_fact", "马克思在《黑格尔法哲学批判》中 如何批判王权与君主立宪制？",
      ["马克思批判黑格尔关于王权作为最高决断者的设定", "马克思认同君主立宪制作为现代国家形式但揭示其内在矛盾"],
      [("paper_04", 4, "王权"), ("paper_04", 4, "君主立宪制")], "test", "point_summary", "L5"),
    S("gold3-s015", "single_doc_fact", "黑格尔把行政权设定为市民社会与国家的中介，马克思如何批判这一设定？",
      ["黑格尔把行政权看作沟通特殊利益与普遍利益的中介", "马克思指出行政权的设定恰恰以市民社会与国家的分离为前提"],
      [("paper_04", 5, "行政权")], "dev", "point_summary", "L5"),
    S("gold3-s016", "single_doc_fact", "黑格尔以等级要素解决现代政治难题的方案是什么，马克思如何评价？",
      ["黑格尔用等级要素作为立法权中沟通市民社会与国家的中介", "马克思揭示等级制的实践意义及其无法真正解决现代政治难题"],
      [("paper_04", 6, "等级要素")], "test", "point_summary", "L5"),
    S("gold3-s017", "single_doc_fact", "马克思为何要“放弃”黑格尔意义上的市民社会概念？",
      ["黑格尔的市民社会概念带有思辨唯心论色彩", "马克思转向从现实的经济关系理解市民社会"],
      [("paper_05", 5, "市民社会"), ("paper_05", 3, "断裂点")], "dev", "concept_summary", "L4"),
    S("gold3-s018", "single_doc_fact", "在黑格尔市民社会理论中，占有、承认与所有权之间是什么关系？",
      ["占有需经过承认和设定才能成为所有物", "所有权以自由的定在为前提"],
      [("paper_05", 6, "占有"), ("paper_05", 6, "承认")], "test", "concept_summary", "L4"),
    S("gold3-s019", "single_doc_fact", "青年马克思以前的市民社会概念主要有哪些理解？",
      ["青年马克思之前的市民社会概念与黑格尔的国家观相关", "市民社会被理解为特殊利益的领域"],
      [("paper_06", 2, "市民社会")], "dev", "stage_summary", "L3"),
    S("gold3-s020", "single_doc_fact", "青年马克思为何“抛弃”现代国家？其依据是什么？",
      ["现代国家无法解决市民社会中的现实对抗", "国家本身具有抽象性和局限性"],
      [("paper_06", 4, "现代国家"), ("paper_06", 5, "国家本身")], "test", "point_summary", "L4"),
    S("gold3-s021", "single_doc_fact", "黑格尔市民社会理论的“建构框架”包含哪些层次？",
      ["市民社会以需要的体系为基础", "司法和警察同业公会构成其制度环节"],
      [("paper_07", 2, "建构框架"), ("paper_07", 2, "需要的体系")], "dev", "structure_summary", "L3"),
    S("gold3-s022", "single_doc_fact", "马克思对黑格尔市民社会理论的“超越”具体体现在哪里？",
      ["从绝对精神转向现实的社会关系", "以无产阶级的现实解放为指向"],
      [("paper_07", 4, "超越"), ("paper_07", 4, "现实")], "test", "point_summary", "L4"),
    S("gold3-s023", "single_doc_fact", "马克思在“理论就是实践”的命题中如何批评青年黑格尔派？",
      ["理论不能仅停留在自我意识层面", "真正的理论批判必须指向感性的实践活动"],
      [("paper_09", 3, "理论就是实践"), ("paper_09", 3, "感性")], "dev", "point_summary", "L5"),
    S("gold3-s024", "single_doc_fact", "黑格尔意义上的市民社会概念经历了怎样的历史演变？",
      ["市民社会概念在不同历史阶段有不同内涵", "黑格尔确立了现代意义上的市民社会概念"],
      [("paper_10", 2, "历史"), ("paper_10", 3, "现代")], "test", "stage_summary", "L3"),
    S("gold3-s025", "single_doc_fact", "马克思市民社会概念发展中的“物质生活关系”处于什么地位？",
      ["物质生活关系是市民社会的基础", "市民社会被理解为物质生活关系的总和"],
      [("paper_08", 3, "物质生活关系")], "dev", "concept_summary", "L3"),

    # ---------- 新增跨文档题 30 道（m021-m050）----------
    S("gold3-m021", "multihop", "斯密与黑格尔在市民社会的经济规定上是什么关系，马克思如何评价这一遗产？",
      ["黑格尔继承斯密把市民社会理解为经济学范畴", "马克思接受了黑格尔市民社会概念的经济规定"],
      [("paper_02", 4, "斯密"), ("paper_02", 1, "经济"), ("paper_07", 3, "经济")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m022", "multihop", "黑格尔把行政权和等级要素作为国家与市民社会的中介，马克思的批判有何不同侧重？",
      ["行政权批判针对国家与市民社会分离的前提", "等级要素批判针对现代政治难题的解决方式"],
      [("paper_04", 5, "行政权"), ("paper_04", 6, "等级要素"), ("paper_02", 7, "对立")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m023", "multihop", "马克思对王权和君主立宪制的批判与对行政权的批判，二者如何关联？",
      ["王权批判针对黑格尔国家哲学的核心环节", "行政权批判揭示国家与市民社会分离的制度后果"],
      [("paper_04", 4, "王权"), ("paper_04", 5, "行政权"), ("paper_02", 7, "对立")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m024", "multihop", "宗教批判、国家批判与市民社会批判在青年马克思那里如何递进？",
      ["宗教批判揭示国家作为抽象中介", "国家批判转向对市民社会现实根源的追问", "市民社会批判指向人的解放"],
      [("paper_06", 4, "宗教"), ("paper_06", 5, "国家本身"), ("paper_09", 3, "理论就是实践")], "test", "cross_doc_synthesis", "L5"),
    S("gold3-m025", "multihop", "不同文献对“青年马克思以前的市民社会概念”给出了哪些理解？",
      ["以前的理解多停留在黑格尔国家观的框架内", "市民社会被看作特殊利益的领域"],
      [("paper_06", 2, "以前"), ("paper_04", 2, "家庭"), ("paper_10", 2, "历史")], "dev", "cross_doc_comparison", "L4"),
    S("gold3-m026", "multihop", "马克思对黑格尔国家哲学的批判中，“主谓关系颠倒”与“双重批判”是什么关系？",
      ["主谓关系颠倒与双重批判都指向市民社会决定国家"],
      [("paper_04", 1, "双重批判"), ("paper_02", 7, "对立")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m027", "multihop", "黑格尔法哲学中的“等级要素”与“同业公会”在沟通国家与市民社会上有何异同？",
      ["等级要素是立法权中沟通特殊与普遍的中介", "同业公会是市民社会内部的伦理整合环节"],
      [("paper_04", 6, "等级要素"), ("paper_10", 10, "同业公会")], "dev", "cross_doc_comparison", "L5"),
    S("gold3-m028", "multihop", "普选制与等级要素在黑格尔和马克思那里分别扮演什么角色？",
      ["等级要素是黑格尔调和国家与市民社会的制度设计", "普选制被马克思视为市民社会上升为政治存在的现实关系"],
      [("paper_04", 6, "等级要素"), ("paper_04", 7, "普选制"), ("paper_02", 7, "对立")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m029", "multihop", "劳动的消极方面在几篇文献中如何成为批判黑格尔辩证法的切入点？",
      ["劳动的消极方面构成黑格尔市民社会辩证法的断裂点", "马克思从现实异化劳动出发批判黑格尔劳动观"],
      [("paper_05", 3, "断裂点"), ("paper_07", 3, "批判"), ("paper_06", 6, "现实基础")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m030", "multihop", "占有、承认与所有权在三篇文献中分别如何论述？",
      ["占有需经承认才成为所有物", "所有权与私有财产构成市民社会的基础", "物质生活关系决定法的规定"],
      [("paper_05", 6, "占有"), ("paper_01", 4, "所有"), ("paper_08", 3, "物质生活关系")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m031", "multihop", "马克思在《德意志意识形态》与《资本论》时期对市民社会的规定有何变化？",
      ["《德意志意识形态》时期从物质生产出发说明市民社会", "成熟期以资本为核心解释资本主义社会的市民社会"],
      [("paper_01", 4, "二重性"), ("paper_08", 5, "成熟"), ("paper_08", 6, "资本")], "dev", "cross_doc_comparison", "L4"),
    S("gold3-m032", "multihop", "同为描述市民社会的基础，“物质生活关系的总和”与“需要的体系”侧重点有何不同？",
      ["物质生活关系强调生产的现实基础", "需要的体系强调交换与劳动的中介结构"],
      [("paper_08", 3, "物质生活关系"), ("paper_10", 4, "需要的体系"), ("paper_07", 2, "矛盾")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m033", "multihop", "青年马克思的“感性活动”思想与“现实的人”概念如何关联？",
      ["现实的人作为感性活动构成变革世界的现实主体基础"],
      [("paper_09", 6, "感性活动"), ("paper_09", 3, "感性"), ("paper_08", 3, "物质生活关系")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m034", "multihop", "青年黑格尔派与共产主义理论在马克思思想转变中各自起了什么作用？",
      ["青年黑格尔派的宗教批判构成批判的起点", "共产主义理论为无产阶级的出场提供思想资源"],
      [("paper_09", 7, "赫斯"), ("paper_09", 8, "共产主义"), ("paper_03", 1, "前奏")], "test", "cross_doc_synthesis", "L5"),
    S("gold3-m035", "multihop", "从《论犹太人问题》到《导言》，“人的解放”方案发生了什么变化？",
      ["《论犹太人问题》提出政治解放的局限", "《导言》把人的解放与无产阶级的现实力量联系起来"],
      [("paper_09", 1, "犹太人问题"), ("paper_09", 8, "无产阶级"), ("paper_03", 1, "形式普遍性")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m036", "multihop", "政治解放、形式普遍性与人的解放三者在几篇文献中如何区分？",
      ["政治解放实现形式普遍性但保留市民社会的利己主义", "人的解放要求突破政治解放的局限"],
      [("paper_03", 1, "形式普遍性"), ("paper_09", 3, "政治"), ("paper_06", 5, "解放")], "test", "cross_doc_disambiguation", "L5"),
    S("gold3-m037", "multihop", "普选制与选举改革在几篇文献中为何被看作市民社会解体的环节？",
      ["普选制使市民社会上升到政治存在", "这一上升同时意味着市民社会作为特殊利益领域的扬弃"],
      [("paper_04", 7, "普选制"), ("paper_09", 8, "贫民")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m038", "multihop", "市民社会与资产阶级社会在几篇文献中何时通用、何时区分？",
      ["早期文献中二者常被通用", "成熟期以广义与狭义区分二者"],
      [("paper_07", 3, "资产阶级社会"), ("paper_08", 4, "双重内涵"), ("paper_09", 1, "出场")], "test", "cross_doc_disambiguation", "L5"),
    S("gold3-m039", "multihop", "司法、警察与同业公会在黑格尔和马克思那里分别如何评价其局限性？",
      ["黑格尔把三者视为伦理整合环节", "马克思指出这些环节无法根除市民社会的现实对抗"],
      [("paper_10", 6, "司法"), ("paper_10", 9, "警察"), ("paper_07", 3, "批判")], "dev", "cross_doc_comparison", "L5"),
    S("gold3-m040", "multihop", "马克思“抛弃”现代国家的论证与“国家决定市民社会”的批判之间是什么关系？",
      ["对现代国家的抛弃源于其无法解决市民社会的对抗", "主谓关系批判揭示了国家决定市民社会的唯心主义实质"],
      [("paper_06", 4, "抛弃"), ("paper_04", 1, "双重批判"), ("paper_02", 7, "对立")], "test", "cross_doc_synthesis", "L5"),
    S("gold3-m041", "multihop", "从不同文献看，市民社会概念的分化与狭义广义区分是否指向同一问题？",
      ["分化指 1846-1847 年马克思使用不同词语", "狭义广义区分对应资产阶级社会与交往形式"],
      [("paper_08", 5, "分化"), ("paper_08", 4, "双重内涵"), ("paper_07", 3, "资产阶级社会")], "dev", "cross_doc_disambiguation", "L5"),
    S("gold3-m042", "multihop", "劳动作为“建构性因素”与“消极方面”在两个文献中如何并存？",
      ["劳动是黑格尔市民社会辩证法的建构性因素", "劳动的消极方面构成辩证法的断裂点"],
      [("paper_05", 1, "建构"), ("paper_05", 3, "断裂点"), ("paper_07", 3, "批判")], "test", "cross_doc_disambiguation", "L5"),
    S("gold3-m043", "multihop", "青年马克思的“三个文本节点”与“三论稿”说法如何对应？",
      ["三论稿指《黑格尔法哲学批判》《导言》《论犹太人问题》", "文本节点还包括《德意志意识形态》的定型"],
      [("paper_01", 1, "三论稿"), ("paper_06", 3, "搏斗"), ("paper_08", 2, "生成")], "dev", "cross_doc_comparison", "L4"),
    S("gold3-m044", "multihop", "从所有制与分工到资本与阶级结构，两篇文献如何说明市民社会的二重性？",
      ["《德意志意识形态》从私有财产和分工说明", "《演变逻辑》从资本与阶级二重结构说明"],
      [("paper_01", 4, "所有"), ("paper_08", 6, "阶级二重结构")], "test", "cross_doc_comparison", "L5"),
    S("gold3-m045", "multihop", "德国现实与英法现实的差异如何推动马克思从国家批判转向市民社会批判？",
      ["德国的现代国家发展滞后", "英法市民社会的发展暴露了国家的局限"],
      [("paper_09", 4, "德国"), ("paper_06", 4, "现代国家"), ("paper_03", 1, "前奏")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m046", "multihop", "所有权批判与人格批判在几篇文献中如何服务于对市民社会的分析？",
      ["人格脱离人只是抽象", "所有权与占有构成市民社会的现实基础"],
      [("paper_09", 5, "人格"), ("paper_05", 6, "占有"), ("paper_01", 4, "所有")], "test", "cross_doc_synthesis", "L5"),
    S("gold3-m047", "multihop", "市民社会矛盾的解决出路在国家、司法与无产阶级之间如何排列？",
      ["黑格尔诉诸国家与伦理整合", "马克思指向无产阶级的现实解放"],
      [("paper_10", 1, "整合"), ("paper_07", 2, "解决出路"), ("paper_09", 8, "无产阶级")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m048", "multihop", "两篇文献对“青年马克思以前的市民社会概念”与“概念史演变”的叙述如何互补？",
      ["一篇说明青年马克思之前的理解", "另一篇说明概念在古希腊罗马至近代的历史演变"],
      [("paper_06", 2, "以前"), ("paper_10", 2, "历史"), ("paper_10", 3, "现代")], "test", "cross_doc_comparison", "L4"),
    S("gold3-m049", "multihop", "“现实的感性活动”与“物质生活关系”在两篇文献中如何构成同一批判方向？",
      ["感性活动强调主体的实践活动", "物质生活关系强调社会的客观基础"],
      [("paper_09", 6, "感性活动"), ("paper_08", 3, "物质生活关系")], "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m050", "multihop", "从“理论就是实践”到“无产阶级出场”，马克思如何完成哲学与现实的接合？",
      ["理论批判必须指向感性实践", "无产阶级作为现实主体承担历史变革任务"],
      [("paper_09", 3, "理论就是实践"), ("paper_09", 8, "无产阶级"), ("paper_06", 6, "超越")], "test", "cross_doc_synthesis", "L5"),

    # ---------- 新增空白题 30 道（n021-n050）----------
    S("gold3-n021", "no_answer", "马克思在《资本论》第三卷中给市民社会规定的利润率数值是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n022", "no_answer", "黑格尔在《法哲学原理》中为同业公会规定的会员人数下限是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n023", "no_answer", "韩立新认为马克思在 1843 年 9 月致卢格信中提到的市民社会定义有几条？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n024", "no_answer", "《德意志意识形态》手稿中“市民社会”一词出现的确切次数是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n025", "no_answer", "张双利给出的黑格尔国家哲学批判的五个阶段及其起止年份是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n026", "no_answer", "黄志军认为黑格尔辩证法中劳动的消极方面占比是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n027", "no_answer", "马克思在《哲学的贫困》中列出的市民社会四个基本矛盾及其编号是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n028", "no_answer", "文兵认为《导言》的写作日期精确到日是哪一天？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n029", "no_answer", "黑格尔市民社会的“警察”环节在当代的执法成本统计是多少？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n030", "no_answer", "《马克思市民社会概念的演变逻辑》给出的成熟度评分标准是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n031", "no_answer", "马克思在《黑格尔法哲学批判》中批判的普鲁士等级议会共有多少席位？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n032", "no_answer", "黑格尔对“需要的体系”给出的具体产业分类表包含几大类？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n033", "no_answer", "青年马克思在《莱茵报》时期提出的市民社会改革方案共几条？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n034", "no_answer", "《德意志意识形态》中“交往的异化”在数字经济中的测量指标是什么？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n035", "no_answer", "马克思对黑格尔法哲学批判中提到的“同一”命题出自《逻辑学》哪一页？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n036", "no_answer", "无产阶级在《导言》中被规定的人数门槛是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n037", "no_answer", "黑格尔在耶拿讲稿中把 Polizei 对应为 Politeia 的年份是哪一年？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n038", "no_answer", "马克思市民社会概念“成熟期”的起始年份与终止年份分别是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n039", "no_answer", "《论犹太人问题》中“形式普遍性”在 2024 年被重新定义为什么？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n040", "no_answer", "黑格尔“司法”环节在所有权保护中规定的赔偿标准是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n041", "no_answer", "马克思在《资本论》手稿中给资产阶级社会下的定义包含几个限定条件？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n042", "no_answer", "张东辉认为黑格尔市民社会三环节的理论来源比例是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n043", "no_answer", "马克思早期“三论稿”的写作地点与精确到日的完成日期分别是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n044", "no_answer", "《德意志意识形态》中“物象化”德文原词在全书中出现的次数是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n045", "no_answer", "黑格尔把市民社会区分为“需要”和“司法”时采用的《法哲学原理》节号之和是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n046", "no_answer", "文兵认为马克思转向政治经济学批判的直接经济事件发生在哪一天？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n047", "no_answer", "马克思在《黑格尔法哲学批判》中提出的“三个原理”被后续学者验证的年份是哪一年？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n048", "no_answer", "黑格尔“同业公会”在《法哲学原理》中的节号是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n049", "no_answer", "《马克思法哲学批判的完成与无产阶级的出场》给出的无产阶级人数统计数据来源是哪份报告？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n050", "no_answer", "马克思在《资本论》中把市民社会划分为五个历史阶段，各阶段的起止年份是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
]

EXTRA_VARIANTS = [  # 取前 15 道，使总数 = 10 + 15 = 25
    ("gold3-s011", "斯密和黑格尔讲市民社会的经济规定，这俩是什么关系，马克思怎么看？"),
    ("gold3-s012", "马克思跟黑格尔到底是“同一”还是“对立”，争论点在哪？"),
    ("gold3-s013", "家庭、市民社会、国家这三者的关系，黑格尔和马克思说法差在哪？"),
    ("gold3-m021", "斯密的国民经济学跟黑格尔市民社会概念有啥关系，马克思接了哪部分？"),
    ("gold3-m022", "行政权和等级要素都是中介，马克思批这俩有啥不一样？"),
    ("gold3-m023", "马克思批王权和批行政权，这两个批判有啥联系？"),
    ("gold3-m024", "从宗教批判到国家批判再到市民社会批判，马克思是怎么一步步走的？"),
    ("gold3-m025", "几篇文章讲马克思以前的市民社会概念，说法有什么不同？"),
    ("gold3-m026", "“主谓关系颠倒”和“双重批判”是一回事吗？"),
    ("gold3-m027", "等级要素和同业公会都在沟通国家和市民社会，有啥区别？"),
    ("gold3-m028", "普选制和等级要素在国家和市民社会之间各起啥作用？"),
    ("gold3-m029", "劳动的消极方面是怎么成了批判黑格尔辩证法的切入口的？"),
    ("gold3-m030", "占有、承认、所有权这几篇里都怎么讲的？"),
    ("gold3-m031", "《德意志意识形态》和《资本论》时期，马克思讲市民社会有啥变化？"),
    ("gold3-m032", "“物质生活关系总和”和“需要的体系”说的市民社会基础有啥不一样？"),
    ("gold3-m033", "“感性活动”和“现实的人”这两个概念怎么连起来？"),
    ("gold3-m034", "青年黑格尔派和共产主义理论在马克思转变中各起了啥作用？"),
    ("gold3-m035", "从《论犹太人问题》到《导言》，人的解放方案变了没有？"),
    ("gold3-m036", "政治解放、形式普遍性、人的解放，这几个怎么区分？"),
    ("gold3-m037", "为啥说普选制是市民社会解体的环节？"),
    ("gold3-m038", "市民社会和资产阶级社会什么时候通用、什么时候要分开？"),
    ("gold3-m039", "司法、警察、同业公会，黑格尔和马克思各怎么看它们的局限？"),
    ("gold3-m040", "“抛弃现代国家”和批判“国家决定市民社会”有啥关系？"),
    ("gold3-m041", "“概念分化”和“狭义广义”说的是一回事吗？"),
    ("gold3-m042", "劳动既是建构因素又有消极方面，几篇里怎么并存？"),
]


def main():
    all_seeds = SEEDS + EXTRA_S
    all_variants = VARIANT_QUESTIONS + EXTRA_VARIANTS[:15]
    assert len(all_seeds) == 125, len(all_seeds)
    assert len(all_variants) == 25, len(all_variants)

    gold = [build(s) for s in all_seeds]
    by_id = {g["id"]: g for g in gold}
    variants = []
    for i, (seed_id, question) in enumerate(all_variants, start=1):
        v = json.loads(json.dumps(by_id[seed_id], ensure_ascii=False))
        v["id"] = f"gold3-var-{i:03d}"
        v["group_id"] = seed_id
        v["source_seed_id"] = seed_id
        v["subtype"] = "spoken_variant"
        v["question"] = question
        v["notes"] = "口语变体，由真实题改写；source_seed_id 严格配对。"
        variants.append(v)

    wj(DS / "gold_v3.jsonl", gold)
    wj(DS / "gold_v3_variants.jsonl", variants)
    wj(DS / "questions_blind_all.jsonl", [
        {"id": g["id"], "question": g["question"], "history": [], "tenant_id": "tenant-demo",
         "allowed_document_ids": ALL_DOCS} for g in gold + variants])

    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()

    freeze = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "marxism_v3",
        "files": {p.name: sha(p) for p in [
            DS / "corpus_manifest.jsonl", DS / "chunk_manifest.jsonl",
            DS / "heading_index.jsonl", DS / "gold_v3.jsonl",
            DS / "gold_v3_variants.jsonl", DS / "questions_blind_all.jsonl"]},
        "question_count": len(gold), "variant_count": len(variants),
        "note": "v3 150 题正式扩展版（125 核心 + 25 变体）；证据 chunk 映射随后由 fix 脚本修正；v1/v2 冻结文件未改动。",
    }
    (DS / "freeze_manifest.json").write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    from evaluation.v3_generate_gold import MISS
    audit = {
        "question_count": len(gold), "variant_count": len(variants),
        "single_doc": sum(1 for g in gold if g["task_type"] == "single_doc_fact"),
        "multihop": sum(1 for g in gold if g["task_type"] == "multihop"),
        "no_answer": sum(1 for g in gold if g["task_type"] == "no_answer"),
        "multihop_cross_doc_all": all(len({e["document_id"] for e in g["evidence"]}) >= 2
                                      for g in gold if g["task_type"] == "multihop"),
        "missing_keywords": MISS,
        "questions_with_evidence": sum(1 for g in gold if g["evidence"]),
        "blank_with_evidence": sum(1 for g in gold if g["should_abstain"] and g["evidence"]),
        "template_banned": all("根据文献，在论述" not in g["question"] for g in gold + variants),
        "split": {s: sum(1 for g in gold + variants if g["split"] == s) for s in ["dev", "test", "adversarial"]},
        "expanded_from": 60,
    }
    (DS / "gold_v3_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("seeds", len(all_seeds), "variants", len(all_variants), "total", len(gold) + len(variants))
    print({k: v for k, v in audit.items() if k != "missing_keywords"})
    print("missing keywords", len(MISS), MISS[:30])


if __name__ == "__main__":
    main()
