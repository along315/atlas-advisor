"""模型可生成带出处的回答，后端按有界等价规则核对完整事实，拒绝无法验证的自由扩写。"""

import json
import re
from unicodedata import normalize

from .retrieval import safe

# 仅允许同义表达和不增加承诺的礼貌语，数值、否定、时效和条件均保留原位置。
EQUIVALENTS = (
    ("使用说明书", "使用指南"), ("使用手册", "使用指南"), ("扫码", "扫描二维码"),
    ("一共", "共"), ("总共", "共"), ("两份", "二份"), ("两本", "二本"),
    ("请您", "请"), ("可以通过", "可通过"), ("即可", "就可以"),
)
OPENING = re.compile(r"^(?:(?:您好|你好|好的|明白了|理解您的顾虑|请放心|为您核实|根据已审核的商品说明|根据商品说明|已为您核实)[，,。！!：:\s]*){0,3}")


def schema() -> dict:
    """构造仅允许正文和片段编号的结构约束，无参数，返回全新 JSON Schema 字典，无业务异常。"""
    return {"type": "json_schema", "json_schema": {"name": "grounded_answer", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["answer", "citations"],
        "properties": {"answer": {"type": "string", "minLength": 1, "maxLength": 2400},
                       "citations": {"type": "array", "minItems": 1, "maxItems": 2, "items": {"type": "string"}}}
    }}}


def canonical(text: str) -> str:
    """按受限同义词规范化文本 str，返回用于复核的字符串，无业务异常。"""
    compact = normalize("NFKC", text).strip().removesuffix("。").strip()
    for old, new in EQUIVALENTS:
        compact = compact.replace(old, new)
    return compact


def validate_answer(raw: str, facts: list[str], allow_plain: bool = False) -> tuple[str, str, list[int]]:
    """核验模型原文 str、批准片段列表及兼容纯文本布尔位，返回正文、生成方式和索引列表，无据或异构输出抛 ValueError。"""
    if not isinstance(raw, str) or not 0 < len(raw) <= 5000:
        raise ValueError("缺少有效正文")
    numbered = {f"E{i + 1}": i for i in range(len(facts))}
    try:
        data = json.loads(raw)
    except ValueError:
        if not allow_plain:
            raise
        # 旧网关和专属模型只返回字符串，仍需逐字覆盖全部核准资料。
        data = {"answer": raw, "citations": list(numbered)}
    if not isinstance(data, dict):
        raise ValueError("格式不符")
    if set(data) == {"style"}:
        # 历史适配器只有语气结果，单独记账。新 Schema 不会请求或放行这类响应。
        phrase = {"brief": "", "source": "根据商品说明，", "polite": "您好，", "support": "请放心，"}
        if not isinstance(data["style"], str) or data["style"] not in phrase:
            raise ValueError("未知表达")
        return phrase[data["style"]] + " ".join(facts), "legacy_style", list(numbered.values())
    answer, refs = data.get("answer"), data.get("citations")
    if (set(data) != {"answer", "citations"} or not isinstance(answer, str) or len(answer) > 2400
            or not safe(answer) or not isinstance(refs, list) or len(refs) != len(facts)
            or not all(isinstance(ref, str) for ref in refs) or set(refs) != set(numbered)):
        raise ValueError("回答与来源不匹配")
    order = [numbered[ref] for ref in refs]
    # 每个引用只许可整段出现，不能抽出优惠而省略条件。允许模型按问题重排不同条款并写等价用词。
    ordered = [facts[i] for i in order]
    body = OPENING.sub("", answer.strip(), count=1)
    if not any(canonical(body) == canonical(sep.join(ordered)) for sep in (" ", "", "\n")):
        if canonical(answer) != canonical(" ".join(ordered)):
            raise ValueError("存在未授权事实或省略限制条件")
    return answer.strip(), "generated", order
