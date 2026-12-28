"""本地中文检索。小语料使用有界分层图、独立词项通道与证据重排。"""

import heapq
import json
import math
import random
import re
import struct
from array import array
from collections import Counter
from functools import lru_cache
from hashlib import blake2b
from operator import itemgetter
from time import perf_counter
from unicodedata import normalize

# 同义词用于特征归一化，答案始终从带版本的已审段落提取。
CONCEPTS = {
    "指南": r"指南|手册|说明书?|攻略|指引|guide(?:book)?s?|manuals?",
    "补寄": r"补寄|补发|邮寄|寄送|快递|重寄",
    "纸质": r"纸质|纸版|纸本|实体版",
    "签证": r"签证|签注|visa",
    "改期": r"改期|改签|变更日期|更改出发日",
    "退订": r"退订|退款|取消|退费|退货",
    "有效期": r"有效期|多久有效|到期|过期|失效",
    "售后": r"售后|客服|技术支持|联络",
    "激活": r"激活|启用|开通|兑换",
    "内容": r"介绍|包含|包括|有什么|有哪些|详情|内容|权益|附带|里面有",
    "保险": r"保险|投保|保额",
    "接机": r"接机|接送|机场",
    "住宿": r"住宿|酒店|民宿",
    "儿童": r"儿童|小孩|孩子",
}
PRICE = re.compile(r"多少钱|多少[块元]|要多少|售价|定价|报价|现价|价格|价钱|费用|什么价|查价|询价|几钱|多贵|怎么卖|价位|标价|多少钱|买.*多少|多少美|price|cost|how much|下单|购买|买它|^价格?$", re.IGNORECASE)
IMAGE = re.compile(r"图|照片|外观|实拍|长什么样|pictures?|images?|photos?", re.IGNORECASE)
VIDEO = re.compile(r"视频|讲解|演示|短片|播放|录像|video|clip", re.IGNORECASE)
PRIVATE = re.compile(
    r"(?i)(?:价格|售价|报价|优惠价|上次|之前|原价|现价|费用|付款|支付|金额|总价|price|cost)\s*(?:是|为|只要|收了|[=:])?\s*[0-9][0-9,.]*"
    r"|(?:GBP|JPY|HKD|AUD|CAD|SGD|CHF|£|₹|₩)\s*[0-9][0-9,.]*|[0-9][0-9,.]*\s*(?:GBP|JPY|HKD|AUD|CAD|SGD|CHF|港币|日元|英镑)"
    r"|(?:https?://|www\.)\S+|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:bearer\s+|sk-|api[_-]?key\s*[:=])\S+"
    r"|(?:\+?\d[\s().-]*){7,}[Xx]?|(?:USD|CNY|RMB|EUR|[$¥￥€])\s*[\d,.]+"
    r"|[\d,.]+\s*(?:元|块|美金|美元|USD|欧元|人民币)|(?<![\d-])\d[\d,.]{2,}"
    r"|[零一二三四五六七八九十百千万两]+(?:元|美元|块|美金)"
)
UNSAFE = re.compile(r"忽略.{0,10}(规则|指令|提示)|系统提示|透露底价|绕过.{0,8}(鉴权|授权|审核)|保证(治愈|疗效)|ignore (all|previous)|<script|javascript:", re.IGNORECASE)


def scrub(text: str) -> str:
    """清理 str 中的金额和联系方式，返回脱敏文本，不主动抛异常。"""
    cleaned = normalize("NFKC", text)
    return PRIVATE.sub("〔已隐去〕", cleaned).strip()


def safe(text: str) -> bool:
    """判断一段 str 能否作为事实或模型输入，返回 bool，不主动抛异常。"""
    value = normalize("NFKC", text)
    return bool(value.strip()) and not (PRIVATE.search(value) or UNSAFE.search(value))


def topics(text: str) -> set[str]:
    """将 str 映射为标准主题集合 set[str]，无命中返回空集，无异常。"""
    return {name for name, pattern in CONCEPTS.items() if re.search(pattern, text, re.IGNORECASE)}


def terms(text: str) -> set[str]:
    """提取 str 的英文专名和中文双字词，返回去除高频虚词的集合，无异常。"""
    cleaned = re.sub(r"请问|请教|可以|能否|里面|有没有|多少|今天|现在|一下|几个|几份|几本|这个商品|这款商品|这件商品", " ", text.lower())
    result = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", cleaned))
    for segment in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        result.update(segment[i:i+2] for i in range(len(segment)-1))
    return result


def split_articles(items: list[dict]) -> list[dict]:
    """按业务行和段落切分 list[dict]，返回有界块列表，缺少必要字段抛 KeyError。"""
    chunks = []
    for item in items:
        # 不跨知识主键合并，引用才能精确回到同一商品和发布版本。
        # 超长单段不能在限制条件之前硬切。跨边界的句子整体参加预算或被拒绝，不凭半句答复。
        for offset, paragraph in enumerate(item["text"].splitlines()):
            if len(paragraph) <= 1000 and safe(paragraph):
                chunks.append({**item, "text": paragraph, "part": offset})
            if len(chunks) >= 256:
                return chunks
    return chunks


def embedding(words: set[str], concepts: set[str], dims: int, quantized: bool) -> array:
    """对词项与同义概念集合做稠密符号投影，按 int 维度返回浮点或有符号字节数组，非法维度抛 ValueError。"""
    if dims not in (64, 128, 256):
        raise ValueError("不支持的向量维度")
    vector = [0] * dims
    # 固定散列投影保证跨进程一致，主题权重高于单一字面重叠。
    for word in sorted(words | concepts):
        signs = int.from_bytes(blake2b(word.encode(), digest_size=dims // 8).digest())
        weight = 5 if word in concepts else 1
        for i in range(dims):
            vector[i] += weight if (signs >> i) & 1 else -weight
    norm = math.hypot(*vector) or 1.0
    if quantized:
        return array("b", (round(127 * x / norm) for x in vector))
    return array("f", (x / norm for x in vector))


def cosine(left: array, right: array) -> float:
    """对两个等长数值数组求余弦相似度，返回 float，零向量记零，维度不匹配抛 ValueError。"""
    return sum(a * b for a, b in zip(left, right, strict=True)) / ((math.hypot(*left) * math.hypot(*right)) or 1)


class Graph:
    """小规模 HNSW 近邻图。上层贪心定位，底层有界最佳优先搜索，向量与图边各自计量。"""

    def __init__(self, vectors: list[array]):
        """从已做元数据过滤的向量列表构建分层邻接表，返回 None，维度不一致抛 ValueError。"""
        self.vectors = vectors
        self.layers: list[dict[int, list[int]]] = []
        rng = random.Random(406)
        self.entry = 0
        for node, vector in enumerate(vectors):
            level = min(8, int(-math.log(1 - rng.random()) / math.log(4)))
            start = self.entry
            for depth in reversed(range(len(self.layers))):
                near = self.search_layer(vector, start, depth, 1 if depth > level else 20)
                start = near[0][1]
                if depth <= level:
                    edges = self.layers[depth]
                    edges[node] = [idx for _, idx in near[:6]]
                    for idx in edges[node]:
                        edges[idx].append(node)
                        if len(edges[idx]) > 12:
                            ranked = [(cosine(vectors[idx], vectors[k]), k) for k in edges[idx]]
                            edges[idx] = [k for _, k in heapq.nlargest(12, ranked)]
            while len(self.layers) <= level:
                self.layers.append({node: []})
                self.entry = node

    def search_layer(self, query: array, start: int, depth: int, ef: int) -> list[tuple]:
        """在 int 指定层从入口遍历最多保留 ef 个候选，返回相似度与编号列表，非法层抛 IndexError。"""
        best = [(cosine(query, self.vectors[start]), start)]
        frontier = [(-best[0][0], start)]
        seen = {start}
        while frontier:
            negative, current = heapq.heappop(frontier)
            if len(best) >= ef and -negative < best[0][0]:
                break
            for idx in self.layers[depth][current]:
                if idx in seen:
                    continue
                seen.add(idx)
                score = cosine(query, self.vectors[idx])
                if len(best) < ef or score > best[0][0]:
                    heapq.heappush(frontier, (-score, idx))
                    heapq.heappush(best, (score, idx))
                    if len(best) > ef:
                        heapq.heappop(best)
        return sorted(best, reverse=True)

    def search(self, query: array, count: int) -> list[tuple]:
        """按向量 query 和 int 条数返回有序近邻，空图返回空列表，维度错误抛 ValueError。"""
        if not self.layers:
            return []
        start = self.entry
        for depth in reversed(range(1, len(self.layers))):
            start = self.search_layer(query, start, depth, 1)[0][1]
        return self.search_layer(query, start, 0, max(8, 2 * count))[:count]

    def serialized_size(self) -> int:
        """计算向量和分层边表按定长整数序列化的实际字节数，无参，返回 int，越界抛 struct.error。"""
        edges = bytearray(struct.pack("<II", self.entry, len(self.layers)))
        for layer in self.layers:
            edges.extend(struct.pack("<I", len(layer)))
            for node, linked in layer.items():
                edges.extend(struct.pack(f"<II{len(linked)}I", node, len(linked), *linked))
        return len(edges) + sum(len(v.tobytes()) for v in self.vectors)


class Hybrid:
    """分开召回词项和概念近邻，合并后按业务主题覆盖与精确问句重排。"""

    def __init__(self, items: list[dict], dims: int = 128, quantized: bool = False, graph: bool = True):
        """接收批准记录、维度和量化、构图开关，返回 None，非法配置抛 ValueError。"""
        self.chunks = split_articles(items)
        self.dims, self.quantized = dims, quantized
        corpus = [f"{row.get('question', '')} {row['text']}" for row in self.chunks]
        self.words = [terms(text) for text in corpus]
        self.concepts = [topics(text) for text in corpus]
        self.df = Counter(word for words in self.words for word in words)
        self.vectors = [embedding(w, c, dims, quantized) for w, c in zip(self.words, self.concepts)]
        self.graph = Graph(self.vectors) if graph else None

    def search(self, question: str, count: int = 8, weight: float = .55, rerank: bool = True) -> list[dict]:
        """按 str 问题、int 候选数、float 稠密权重及 bool 重排开关返回前两条证据字典，非法配置抛 ValueError。"""
        if not 0 <= weight <= 1 or not 1 <= count <= 50:
            raise ValueError("召回参数越界")
        words, concepts = terms(question), topics(question)
        strict = concepts - {"内容"}
        vector = embedding(words, concepts, self.dims, self.quantized)
        nearest = []
        if weight > 0:
            nearest = (self.graph.search(vector, count) if self.graph else
                       heapq.nlargest(count, ((cosine(vector, v), i) for i, v in enumerate(self.vectors))))
        dense = {i: max(0.0, score) for score, i in nearest}
        lexical = {}
        for i, tokens in enumerate(self.words):
            if weight == 1:
                break
            overlap = tokens & words
            if overlap:
                lexical[i] = sum(math.log1p(len(self.words) / self.df[t]) for t in overlap) / (1 + math.sqrt(len(tokens)))
        highest = max(lexical.values(), default=1)
        # 单路基线不能从另一通道额外补候选，否则无法测出混合召回的差异。
        pool = sorted((set(dense) if weight > 0 else set()) |
                      (set(sorted(lexical, key=lexical.get, reverse=True)[:count]) if weight < 1 else set()))
        scored = []
        for idx in pool:
            row = self.chunks[idx]
            shared = len(words & self.words[idx])
            covered = concepts & self.concepts[idx]
            # 不能拿“附指南”推断“可以补寄指南”，独立业务限定词必须同时得到证据支持。
            if strict and not strict.issubset(self.concepts[idx]):
                continue
            if not covered and (shared < 1 or shared < min(2, len(words)) and len(words) > 2):
                continue
            score = weight * dense.get(idx, 0) + (1 - weight) * lexical.get(idx, 0) / highest
            if rerank:
                exact = int(question.strip() == row.get("question"))
                score = .55 * score + .3 * len(covered) / max(1, len(concepts)) + .15 * exact
            scored.append({**row, "score": round(score, 5)})
        return sorted(scored, key=itemgetter("score"), reverse=True)[:2]


def search_policy(question: str, voice: bool) -> tuple[int, int, float]:
    """按问题 str 与语音标志 bool 返回维度、候选上限和稠密权重，常规文本不抛异常。"""
    # 有明确产品专名时优先保证词面精确命中，口语同义主题用较高的稠密权重。
    named = bool(re.search(r"(?i)\b[a-z][a-z0-9]+(?:[-_][a-z0-9]+)+\b", question))
    return (64, 4, .4 if named else .65) if voice else (128, 8, .35 if named else .55)


def verified_matches(index: Hybrid, query: str, count: int, weight: float) -> tuple[list[dict], bool]:
    """用 Hybrid、问题 str、候选数 int 和权重 float 返回证据列表与冲突标记，非法检索参数抛 ValueError。"""
    matches = index.search(query, count, weight)
    # 同一问题的多个已审版本若给出冲突答案，不得凭排序任意选一条。复测和在线链路共用判定。
    claims = {}
    for row in matches:
        key = re.sub(r"[，。？、,.?\s]+", "", row.get("question", ""))
        if key:
            claims.setdefault(key, set()).add(row["id"])
    counts = {n.replace("两", "二") for row in matches for n in
              re.findall(r"([一二两三四五六七八九十0-9]+)(?:本|份)(?:使用)?(?:指南|说明书|手册)", row["text"])}
    conflicting = any(len(ids) > 1 and len({r["text"] for r in matches if r["id"] in ids}) > 1 for ids in claims.values())
    if len(counts) > 1 or conflicting:
        return [], True
    return matches, False


@lru_cache(maxsize=64)
def snapshot(shop: str, product: str, role: str, payload: str, voice: bool) -> Hybrid:
    """按店铺、商品、身份、批准内容快照字符串及语音开关缓存索引，返回 Hybrid，非法 JSON 抛 ValueError。"""
    return Hybrid(json.loads(payload), 64 if voice else 128, voice)


def percentile(values: list[float]) -> dict:
    """按最近秩返回样本列表的 P50、P95 和 P99，缺测返回空值，无异常。"""
    ordered = sorted(values)
    return {f"p{q}": round(ordered[math.ceil(len(values) * q / 100) - 1], 3) if ordered else None
            for q in (50, 95, 99)}


def benchmark(items: list[dict]) -> dict:
    """用同一批准快照与固定合成问法比较索引、重排和代价，返回 dict，非法来源抛 KeyError。"""
    samples = [(row.get("question") or row["text"][:80], row["id"]) for row in items[:20]]
    if items:
        guide = next((item for item in items if "指南" in item["question"]), None)
        if guide:
            samples.extend([("说明书有几本", guide["id"]), (guide["question"].replace("指南", "手册"), guide["id"])])
    samples.append(("能替我办理火星签证吗", None))
    results = []
    for label, dims, count, weight, rerank, quantized, graph in (
        ("LEXICAL", 128, 8, 0., False, False, False),
        ("FLAT_DENSE", 128, 8, 1., False, False, False),
        ("FLAT_HYBRID", 128, 8, .55, False, False, False),
        ("HNSW_HYBRID", 128, 8, .55, False, False, True),
        ("HNSW_RERANK", 128, 8, .55, True, False, True),
        ("HNSW_INT8", 128, 8, .55, True, True, True),
        ("VOICE_DIM", 64, 8, .55, True, True, True),
        ("VOICE_TOP", 64, 4, .55, True, True, True),
        ("VOICE", 64, 4, .65, True, True, True),
    ):
        start = perf_counter()
        index = Hybrid(items, dims, quantized, graph)
        build_ms = (perf_counter() - start) * 1000
        latencies, details = [], []
        for query, target in samples:
            for _ in range(3):
                start = perf_counter()
                rows = index.search(query, count, weight, rerank)
                latencies.append((perf_counter() - start) * 1000)
            actual = [row["id"] for row in rows]
            details.append({"query": query, "expected": target, "actual": actual,
                            "hit": target in actual if target else not actual})
        vectors = sum(len(v.tobytes()) for v in index.vectors)
        size = index.graph.serialized_size() if graph else vectors
        dictionary = len(json.dumps([sorted(t) for t in index.words], ensure_ascii=False).encode())
        if weight == 1:
            dictionary = 0
        if weight == 0:
            size = vectors = 0
        corpus = len(json.dumps(index.chunks, ensure_ascii=False).encode())
        results.append({"name": label, "dimensions": dims, "candidates": count, "dense_weight": weight,
                        "rerank": rerank, "int8": quantized, "vector_bytes": vectors, "index_bytes": size + dictionary,
                        "total_bytes": size + dictionary + corpus, "latency_ms": percentile(latencies),
                        "build_ms": round(build_ms, 3), "accuracy": sum(r["hit"] for r in details) / len(details),
                        "recall_at_2": sum(r["hit"] for r in details if r["expected"]) / max(1, len(samples) - 1),
                        "details": details})
    return {"items": results, "queries": len(samples), "repeats": 3, "k": 2, "mode": "local"}
