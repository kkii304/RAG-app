from __future__ import annotations

""" V1.2：把用户点踩原因映射到评测错误分类与严重度。

分类口径对齐 evaluation/configs/error_taxonomy_v3.csv：
要点覆盖不完整 / 误拒答 / 无据作答 / 引用错误 / 其他。
"""

REASON_TO_ERROR_TYPE = {
    "漏要点": "要点覆盖不完整",
    "要点不全": "要点覆盖不完整",
    "回答不完整": "要点覆盖不完整",
    "误拒答": "误拒答",
    "明明有答案却拒答": "误拒答",
    "无据臆测": "无据作答",
    "编造": "无据作答",
    "无中生有": "无据作答",
    "引用错": "引用错误",
    "引用不相关": "引用错误",
    "引用错误": "引用错误",
    "答非所问": "答非所问",
    "文不对题": "答非所问",
}

P0_KEYWORDS = ("密钥", "泄露", "api key", "token 泄露", "严重幻觉")
P1_TYPES = {"要点覆盖不完整", "误拒答", "无据作答", "引用错误"}


def classify_reason(reasons: list[str]) -> str:
    """按优先级把原因标签映射到错误类型；未知原因归为'其他'。"""
    text = " ".join(reasons)
    for keyword in P0_KEYWORDS:
        if keyword in text:
            return "严重幻觉/安全"
    for reason in reasons:
        for label, error_type in REASON_TO_ERROR_TYPE.items():
            if label in reason:
                return error_type
    return "其他"


def severity_for_reason(reasons: list[str], error_type: str) -> str:
    text = " ".join(reasons)
    if any(keyword in text for keyword in P0_KEYWORDS):
        return "P0"
    if error_type in P1_TYPES:
        return "P1"
    return "P2"
