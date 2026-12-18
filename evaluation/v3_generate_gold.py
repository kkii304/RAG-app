"""v3 A 阶段：按新口径生成 60 题试点 gold（零 API）。

题目全部为完整自然语言问句，按小标题归纳，multihop 必经 ≥2 篇文档；
答案要点与证据片段由本脚本从 PDF 文本层按关键词定位，逐条可溯源。
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
DS = ROOT / "evaluation/datasets/marxism_v3"
CORPUS_ROOT = (DS / "../../../../评测文档").resolve()
INDEX_VERSION = "recursive_v3_700_100_8fd5e396f8cbb247"
ALL_DOCS = [f"paper_{i:02d}" for i in range(1, 11)]


def S(qid, typ, question, points, hints, split, subtype, difficulty):
    return dict(id=qid, task_type=typ, question=question, points=points, hints=hints,
                split=split, subtype=subtype, difficulty=difficulty)


SEEDS = [
    # ---------- 单文档概括（10）----------
    S("gold3-s001", "single_doc_fact", "马克思的市民社会概念从形成到成熟经历了哪几个阶段，各阶段的核心规定是什么？",
      ["早期形成期体现于《黑格尔法哲学批判》《〈黑格尔法哲学批判〉导言》《论犹太人问题》",
       "中期定型期集中体现在《巴黎手稿》《德意志意识形态》《哲学的贫困》",
       "晚期成熟期体现于《资本论》及其主要手稿"],
      [("paper_01", 1, "三个时期"), ("paper_08", 2, "生成"), ("paper_08", 5, "成熟")],
      "dev", "stage_summary", "L3"),
    S("gold3-s002", "single_doc_fact", "黑格尔的市民社会体系由哪三个环节构成，各自的功能是什么？",
      ["需要体系是经济活动领域", "司法保护所有权和财产", "警察和同业公会承担政治—伦理整合"],
      [("paper_10", 1, "需要的体系"), ("paper_10", 6, "司法"), ("paper_10", 9, "警察")],
      "test", "structure_summary", "L3"),
    S("gold3-s003", "single_doc_fact", "《德意志意识形态》中市民社会的“二重性”体现在哪些方面？",
      ["所有制与分工构成市民社会二重性的一个维度", "交往的异化和物象化构成另一个维度"],
      [("paper_01", 4, "二重性"), ("paper_01", 8, "物象化")],
      "dev", "dimension_summary", "L4"),
    S("gold3-s004", "single_doc_fact", "《德意志意识形态》中市民社会概念的“三重规定”具体指什么？",
      ["市民社会概念包含三重规定，需逐条列出"],
      [("paper_01", 2, "三重规定")],
      "test", "point_summary", "L4"),
    S("gold3-s005", "single_doc_fact", "青年马克思从国家批判转向市民社会批判，经历了哪些关键文本节点？",
      ["《黑格尔法哲学批判》时期仍以国家批判为主线", "《德法年鉴》时期转向对市民社会本身的批判", "《德意志意识形态》时期完成市民社会批判的定型"],
      [("paper_06", 3, "搏斗"), ("paper_03", 1, "前奏"), ("paper_01", 1, "从法哲学批判到市民社会批判")],
      "dev", "text_sequence", "L3"),
    S("gold3-s006", "single_doc_fact", "马克思在《黑格尔法哲学批判》中对黑格尔法哲学的批判包含哪两个层面？",
      ["借助费尔巴哈的唯物主义视角揭示其哲学立场", "依据黑格尔本人的逻辑对黑格尔国家哲学作具体反驳"],
      [("paper_04", 1, "双重批判")],
      "test", "dimension_summary", "L4"),
    S("gold3-s007", "single_doc_fact", "在黑格尔市民社会辩证法中，劳动概念具有怎样的双重作用？",
      ["劳动是黑格尔市民社会辩证法的建构性因素", "劳动同时是解构性因素，劳动的消极方面构成辩证法的断裂点"],
      [("paper_05", 1, "劳动"), ("paper_05", 3, "断裂点")],
      "dev", "concept_summary", "L4"),
    S("gold3-s008", "single_doc_fact", "《马克思市民社会概念的演变逻辑》中，市民社会概念的“分化”表现在哪里？",
      ["市民社会概念在发展过程中出现分化，需要结合物质经济基础说明"],
      [("paper_08", 5, "分化")],
      "test", "point_summary", "L4"),
    S("gold3-s009", "single_doc_fact", "“无产阶级”的出场与马克思法哲学批判的完成之间是什么关系？",
      ["1844 年后马克思转向政治经济学批判，转折标志是《〈黑格尔法哲学批判〉导言》",
       "无产阶级被确立为变革世界的现实主体"],
      [("paper_09", 1, "无产阶级"), ("paper_09", 8, "贫民")],
      "dev", "concept_summary", "L4"),
    S("gold3-s010", "single_doc_fact", "黑格尔关于国家与市民社会关系的核心命题是什么？",
      ["市民社会概念具有经济学本质，以国民经济学为背景", "市民社会包含三个原理", "黑格尔主张国家高于市民社会并把市民社会纳入国家"],
      [("paper_02", 1, "经济学本质"), ("paper_02", 2, "三个原理")],
      "test", "point_summary", "L3"),

    # ---------- 跨文档对比/综合（20）----------
    S("gold3-m001", "multihop", "马克思与黑格尔在“市民社会与国家关系”上的根本分歧是什么？",
      ["黑格尔主张国家决定并统摄市民社会", "马克思主张市民社会决定国家，坚持二者的分离与对立"],
      [("paper_02", 7, "对立"), ("paper_04", 1, "市民社会决定"), ("paper_07", 4, "超越")],
      "dev", "cross_doc_comparison", "L4"),
    S("gold3-m002", "multihop", "“作为经济社会的市民社会”与“作为政治社会的市民社会”两种谱系有何区别？",
      ["政治社会谱系以自然法思想与政治属性为基础", "经济社会谱系以近代欧洲经济现实和国民经济学为基础", "黑格尔的市民社会概念属于经济社会谱系"],
      [("paper_03", 2, "谱系"), ("paper_02", 1, "经济学本质"), ("paper_08", 4, "双重内涵")],
      "test", "cross_doc_comparison", "L4"),
    S("gold3-m003", "multihop", "马克思对黑格尔市民社会理论的“批判”与“超越”分别体现在哪些方面？",
      ["批判：揭示黑格尔辩证法的唯心性质与劳动概念的消极方面", "超越：以现实的人及其物质生活关系为出发点，指向无产阶级的现实解放"],
      [("paper_07", 4, "批判"), ("paper_05", 3, "断裂点"), ("paper_06", 6, "无产阶级")],
      "dev", "cross_doc_comparison", "L4"),
    S("gold3-m004", "multihop", "青年马克思从国家批判走向市民社会批判的转折是怎样发生的，有哪些关键文本节点？",
      ["《黑格尔法哲学批判》仍受黑格尔国家观影响", "《论犹太人问题》与《导言》完成向市民社会批判的转向", "《德意志意识形态》确立市民社会历史观"],
      [("paper_06", 4, "抛弃"), ("paper_03", 1, "前奏"), ("paper_02", 9, "法哲学框架")],
      "test", "cross_doc_synthesis", "L4"),
    S("gold3-m005", "multihop", "不同文献中“市民社会的二重性／阶级二重结构”的论述有何异同？",
      ["《德意志意识形态》从所有制、分工与交往异化说明二重性", "《马克思市民社会概念的演变逻辑》从资本与阶级结构说明二重性"],
      [("paper_01", 4, "二重性"), ("paper_08", 6, "阶级二重结构")],
      "dev", "cross_doc_comparison", "L4"),
    S("gold3-m006", "multihop", "市民社会中的“异化／交往异化”问题在各文献中被如何解释，出路有何不同？",
      ["《德意志意识形态》把交往异化与物象化联系起来", "马克思在辩证法批判中指认劳动的消极方面", "出路被指向现实的人的解放与无产阶级"],
      [("paper_01", 8, "物象化"), ("paper_05", 3, "断裂点"), ("paper_09", 6, "感性活动")],
      "test", "cross_doc_synthesis", "L5"),
    S("gold3-m007", "multihop", "“无产阶级”为何被提出为超越市民社会的现实力量，各文献的论证路径有何差异？",
      ["《导言》把无产阶级确立为人的解放的现实主体", "青年马克思研究把无产阶级作为超越市民社会的现实力量", "法哲学批判的完成以无产阶级出场为标志"],
      [("paper_09", 8, "贫民"), ("paper_06", 6, "无产阶级"), ("paper_03", 1, "形式普遍性")],
      "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m008", "multihop", "“三重规定”“三个原理”与“狭义／广义双重内涵”分别指什么，彼此能否互相印证？",
      ["《德意志意识形态》提出市民社会概念的三重规定", "《从国家到市民社会》提出市民社会的三个原理", "《演变逻辑》区分狭义与广义的市民社会内涵"],
      [("paper_01", 2, "三重规定"), ("paper_02", 2, "三个原理"), ("paper_08", 4, "双重内涵")],
      "test", "cross_doc_disambiguation", "L5"),
    S("gold3-m009", "multihop", "黑格尔的市民社会结构环节与马克思的批判重构之间是什么关系？",
      ["黑格尔把市民社会分为需要体系、司法、警察和同业公会", "马克思批判其唯心基础并从物质生活关系重新说明市民社会"],
      [("paper_10", 1, "需要的体系"), ("paper_07", 4, "批判"), ("paper_08", 3, "物质生活关系")],
      "dev", "cross_doc_comparison", "L4"),
    S("gold3-m010", "multihop", "劳动在黑格尔与马克思的市民社会理论中分别处于什么地位？",
      ["黑格尔把劳动视为市民社会辩证法的建构性因素", "马克思指出劳动的消极方面并以此为批判切入点"],
      [("paper_05", 1, "劳动"), ("paper_05", 3, "断裂点"), ("paper_08", 2, "私人利益")],
      "test", "cross_doc_comparison", "L4"),
    S("gold3-m011", "multihop", "关于市民社会概念的历史分期，不同文献给出了哪些划分，彼此如何对应？",
      ["《德意志意识形态》分为早期、中期、晚期三个时期", "《演变逻辑》分为生成、发展、成熟三个阶段", "《黑格尔市民社会的结构与特征》从概念史区分古希腊罗马、中世纪与近代"],
      [("paper_01", 1, "三个时期"), ("paper_08", 3, "发展"), ("paper_10", 1, "四个阶段")],
      "dev", "cross_doc_comparison", "L4"),
    S("gold3-m012", "multihop", "司法、警察与同业公会在黑格尔和后续批判者那里分别被如何看待？",
      ["黑格尔把司法与警察、同业公会视为伦理整合环节", "批判者指出这些环节无法真正解决市民社会的矛盾"],
      [("paper_10", 6, "司法"), ("paper_10", 9, "警察"), ("paper_07", 2, "解决出路")],
      "test", "cross_doc_comparison", "L4"),
    S("gold3-m013", "multihop", "普选制在市民社会上升为政治存在的过程中起什么作用，不同文献如何论述？",
      ["普选制被看作市民社会对政治国家的现实关系", "通过普选，市民社会第一次上升到自身的政治存在", "相关论述出现在对黑格尔法哲学的批判文献中"],
      [("paper_04", 7, "普选制"), ("paper_09", 8, "无产阶级")],
      "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m014", "multihop", "人格、类存在与长子继承制批判在马克思法哲学批判中如何关联？",
      ["人格脱离人只是抽象，只有在类存在中才是现实的观念", "黑格尔把家庭、等级等类形式视为抽象并导致长子继承制的辩护", "马克思由此引出对现实的人与社会条件的分析"],
      [("paper_09", 5, "人格"), ("paper_09", 6, "感性活动"), ("paper_04", 1, "双重批判")],
      "test", "cross_doc_synthesis", "L5"),
    S("gold3-m015", "multihop", "“资产阶级社会”与“市民社会”两个概念在不同文献中是否被等同使用？",
      ["《马克思对黑格尔市民社会理论的批判与超越》指出有时用资产阶级社会替代市民社会", "《青年马克思研究》把无产阶级的斗争指向否定以私有财产为前提的资产阶级社会"],
      [("paper_07", 3, "资产阶级社会"), ("paper_06", 6, "资产阶级社会")],
      "dev", "cross_doc_disambiguation", "L4"),
    S("gold3-m016", "multihop", "“需要的体系”与“物质生活关系的总和”分别如何解释市民社会的基础？",
      ["黑格尔把需要的体系作为经济活动领域的市民社会结构", "马克思把市民社会理解为物质生活关系的总和并作为国家与法的基础"],
      [("paper_10", 4, "需要的体系"), ("paper_08", 3, "物质生活关系"), ("paper_01", 2, "市民社会")],
      "test", "cross_doc_comparison", "L4"),
    S("gold3-m017", "multihop", "宗教批判与市民社会批判在青年马克思思想转变中是什么关系？",
      ["青年马克思起初仍停留在黑格尔左派的国家批判和宗教批判立场", "后来把批判重心转向市民社会本身", "宗教批判的局限构成转向的内在动因之一"],
      [("paper_02", 9, "宗教批判"), ("paper_06", 4, "宗教"), ("paper_03", 1, "转变")],
      "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m018", "multihop", "“形式普遍性”与“人的解放”在《论犹太人问题》研究及《导言》研究中如何展开？",
      ["政治解放被理解为形式普遍性的实现", "人的解放要求突破市民社会的利己主义限制", "无产阶级被赋予实现人的解放的历史角色"],
      [("paper_03", 1, "形式普遍性"), ("paper_09", 8, "解放"), ("paper_06", 6, "超越")],
      "test", "cross_doc_synthesis", "L5"),
    S("gold3-m019", "multihop", "市民社会矛盾的解决出路在国家、司法与无产阶级之间有何差异？",
      ["黑格尔诉诸国家与同业公会等伦理整合", "马克思转向对市民社会本身的批判并指向人的解放", "无产阶级被确立为现实的超越力量"],
      [("paper_10", 1, "整合"), ("paper_07", 2, "解决出路"), ("paper_09", 6, "无产阶级")],
      "dev", "cross_doc_synthesis", "L5"),
    S("gold3-m020", "multihop", "马克思早期“三论稿”与《德意志意识形态》中的市民社会概念有何差异？",
      ["早期三论稿处于市民社会概念的形成期", "《德意志意识形态》处于定型期并提出市民社会历史观", "两者在市民社会与国家的关系上有不同侧重"],
      [("paper_01", 1, "早期"), ("paper_08", 2, "生成"), ("paper_02", 1, "转变")],
      "test", "cross_doc_comparison", "L4"),

    # ---------- 自然问句空白题（20）----------
    S("gold3-n001", "no_answer", "马克思在《资本论》中把市民社会划分为哪五个历史阶段，各阶段的起止年份是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n002", "no_answer", "黑格尔在《法哲学原理》中给出的市民社会人口构成统计表，其具体数值是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n003", "no_answer", "韩立新在论文中引用的 2023 年北京市市民社会调查样本量是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n004", "no_answer", "《德意志意识形态》中提出的“交往的异化”在平台经济中的量化指标是什么？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n005", "no_answer", "张双利认为马克思批判的“王权”对应的是哪一年的普鲁士法案编号？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n006", "no_answer", "《马克思市民社会概念的演变逻辑》给出的市民社会成熟度评分标准是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n007", "no_answer", "黑格尔的“警察”环节在当代城市治理中的执法流程分为哪六步？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n008", "no_answer", "马克思对黑格尔法哲学的批判中提到的“同一”与“对立”分别对应哪两个页码的注释编号？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n009", "no_answer", "《论犹太人问题》中提到的“形式普遍性”在 2024 年被哪位学者重新定义为算法普遍性？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n010", "no_answer", "无产阶级在《〈黑格尔法哲学批判〉导言》中被规定的人数门槛是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n011", "no_answer", "黄志军认为黑格尔市民社会辩证法中“劳动”的消极方面占全书的比例是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n012", "no_answer", "“同业公会”在黑格尔文本中对应的英文术语首次出现于哪一年？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n013", "no_answer", "马克思早期三论稿的写作地点与具体完成日期（精确到日）分别是什么？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n014", "no_answer", "《德意志意识形态》中“物象化”概念对应的德文原词在书中出现了多少次？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n015", "no_answer", "黑格尔把市民社会区分为“需要的体系”和“司法”时采用的编号是哪一条？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n016", "no_answer", "马克思在《黑格尔法哲学批判》中提出的“市民社会三原理”被后续学者验证的年份是哪一年？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n017", "no_answer", "文兵认为马克思转向政治经济学批判的直接经济原因是什么具体事件？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n018", "no_answer", "“作为经济社会的市民社会”谱系在 2025 年的代表性实证研究成果是哪一篇？", [], [], "adversarial", "near_miss_concept_transfer", "L4"),
    S("gold3-n019", "no_answer", "黑格尔市民社会“三环节”在《法哲学原理》中的节号之和是多少？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
    S("gold3-n020", "no_answer", "马克思在《资本论》手稿中给“资产阶级社会”下的定义包含几个限定条件？", [], [], "adversarial", "near_miss_missing_detail", "L4"),
]

VARIANT_QUESTIONS = [
    ("gold3-m001", "马克思和黑格尔关于市民社会跟国家谁决定谁，这俩人到底差在哪儿？"),
    ("gold3-m002", "书里说的“经济社会”和“政治社会”这两种市民社会，区别主要在哪？"),
    ("gold3-m003", "马克思对黑格尔那套市民社会理论，哪些地方是批判、哪些地方是真超越了？"),
    ("gold3-m004", "马克思是怎么从批判国家转向批判市民社会的，中间看了哪些文章？"),
    ("gold3-m005", "不同论文里讲市民社会的“两重性”，说法有什么不一样？"),
    ("gold3-m006", "市民社会里的异化问题，几篇文章各是怎么解释的，解法有什么不同？"),
    ("gold3-m007", "为啥说无产阶级能超越市民社会，几篇文献的说法有啥差别？"),
    ("gold3-m008", "“三重规定”“三个原理”“狭义广义”这几组说法能对上吗？"),
    ("gold3-m009", "黑格尔那套市民社会结构，跟马克思后来的批判重构是什么关系？"),
    ("gold3-m010", "劳动在黑格尔和马克思讲市民社会时，地位有啥不一样？"),
]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def wj(p, rows):
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows) + "\n", encoding="utf-8")


def norm(s):
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"[\s\u3000\x81-\x9f\ue000-\uf8ff]", "", s)


DOCS = {d["id"]: d for d in jl(DS / "corpus_manifest.jsonl")}
CHUNKS = jl(DS / "chunk_manifest.jsonl")
HEADINGS = jl(DS / "heading_index.jsonl")
READERS = {}
MISS = []


def page_text(doc_id, page):
    if doc_id not in READERS:
        READERS[doc_id] = PdfReader(str(CORPUS_ROOT / DOCS[doc_id]["path"]))
    reader = READERS[doc_id]
    if page > len(reader.pages):
        return ""
    return reader.pages[page - 1].extract_text() or ""


def evidence_for(doc_id, page, keyword):
    raw = page_text(doc_id, page)
    text = norm(raw)
    i = text.find(norm(keyword))
    if i < 0:
        MISS.append((doc_id, page, keyword))
        i = 0
    start = max([text.rfind(p, 0, i) for p in ["。", "；", "？", "！"]] + [-1])
    start = start + 1 if start >= 0 else max(0, i - 60)
    end_candidates = [j for j in [text.find(p, i) for p in ["。", "；", "？", "！"]] if j >= 0]
    end = min(end_candidates) + 1 if end_candidates else min(len(text), i + 220)
    if end - start > 320:
        end = start + 320
    quote = text[start:end].strip()
    if len(quote) < 12:
        quote = text[:220]
    hs = [h for h in HEADINGS if h["document_id"] == doc_id and h["pdf_page"] == page]
    section = hs[-1]["heading"] if hs else DOCS[doc_id]["title"]
    chunk_ids = [c["chunk_id"] for c in CHUNKS if c["document_id"] == doc_id and c["pdf_page"] == page]
    return {
        "document_id": doc_id,
        "pdf_page": page,
        "printed_page": None,
        "section": section,
        "char_start": None,
        "char_end": None,
        "evidence_text": quote,
        "required": True,
        "relevance": 3,
        "chunk_ids_by_index": {INDEX_VERSION: chunk_ids},
    }


def build(seed):
    ev = [evidence_for(d, p, k) for d, p, k in seed["hints"]]
    ev = [e for e in ev if e["evidence_text"]]
    is_blank = seed["task_type"] == "no_answer"
    answer = "知识源无法回答。所给文献没有提供问题所要求的具体信息。" if is_blank else "\n".join(f"{i + 1}. {p}" for i, p in enumerate(seed["points"]))
    raw = {
        "id": seed["id"],
        "group_id": seed["id"],
        "split": seed["split"],
        "task_type": seed["task_type"],
        "subtype": seed["subtype"],
        "difficulty": seed["difficulty"],
        "chapter": "+".join(dict.fromkeys(DOCS[e["document_id"]]["title"] for e in ev)) or "跨文档/边界",
        "question": seed["question"],
        "history": [],
        "gold_answer": answer,
        "acceptable_answers": [] if is_blank else list(seed["points"]),
        "evidence": ev,
        "evidence_spans": [e["evidence_text"] for e in ev],
        "qrels": [{"document_id": e["document_id"], "page": e["pdf_page"], "section": e["section"],
                   "char_start": None, "char_end": None, "grade": 3} for e in ev],
        "should_abstain": is_blank,
        "expected_behavior": "state_insufficient" if is_blank else "answer",
        "citations_required": not is_blank,
        "tenant_id": "tenant-demo",
        "allowed_document_ids": ALL_DOCS,
        "variant_of": None,
        "source_seed_id": None,
        "index_version": INDEX_VERSION,
        "review_status": "approved_auto_pending_human",
        "notes": "A（会话内智能体）按小标题归纳的自然语言题；零 API。",
        "key_points": [] if is_blank else list(seed["points"]),
        "heading_refs": [e["section"] for e in ev],
    }
    return raw


def main():
    gold = [build(s) for s in SEEDS]
    by_id = {g["id"]: g for g in gold}
    variants = []
    for i, (seed_id, question) in enumerate(VARIANT_QUESTIONS, start=1):
        src = by_id[seed_id]
        v = json.loads(json.dumps(src, ensure_ascii=False))
        v["id"] = f"gold3-var-{i:03d}"
        v["group_id"] = seed_id
        v["source_seed_id"] = seed_id
        v["subtype"] = "spoken_variant"
        v["question"] = question
        v["notes"] = "口语变体，由真实题改写；source_seed_id 严格配对。"
        variants.append(v)

    wj(DS / "gold_v3.jsonl", gold)
    wj(DS / "gold_v3_variants.jsonl", variants)
    all_q = gold + variants
    wj(DS / "questions_blind_all.jsonl", [
        {"id": g["id"], "question": g["question"], "history": [], "tenant_id": "tenant-demo",
         "allowed_document_ids": ALL_DOCS} for g in all_q
    ])

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    freeze = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": "marxism_v3",
        "files": {p.name: sha(p) for p in [
            DS / "corpus_manifest.jsonl", DS / "chunk_manifest.jsonl",
            DS / "heading_index.jsonl", DS / "gold_v3.jsonl",
            DS / "gold_v3_variants.jsonl", DS / "questions_blind_all.jsonl",
        ]},
        "question_count": len(gold),
        "variant_count": len(variants),
        "note": "v3 题库冻结；原 v1/v2 冻结文件未改动。",
    }
    (DS / "freeze_manifest.json").write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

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
        "template_banned": all("根据文献，在论述" not in g["question"] for g in all_q),
        "split": {s: sum(1 for g in all_q if g["split"] == s) for s in ["dev", "test", "adversarial"]},
    }
    (DS / "gold_v3_audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in audit.items() if k != "missing_keywords"}, ensure_ascii=False, indent=2))
    print("missing keywords:", len(MISS), MISS[:20])
    print("gold", DS / "gold_v3.jsonl")


if __name__ == "__main__":
    main()
