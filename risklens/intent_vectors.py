"""Local latent semantic index for intent examples, independent of business RAG."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

import numpy as np


EXAMPLES = Path(__file__).with_name("intent_examples.json")
MIN_SCORE = 0.56
MIN_MARGIN = 0.12
RANK = 40

# Normalize domain aliases before vectorization. These substitutions never
# change the user's original question or values passed to the selected tool.
ALIASES = (
    (r"麻烦你?|请问|帮忙|帮我|能不能|可不可以|我想知道|我想问问|能否", ""),
    (r"原始数据表|原始表格|原表|数据表|宽表|表格", "表"),
    (r"这一?栏|这项|这一个?字段|这个字段|这一列|字段", "这列"),
    (r"报表日期|观察日期|统计日期|时间戳|时间", "日期"),
    (r"录入|填写|填报|填上|填入", "填"),
    (r"没有填|未填|漏填|没写|漏掉|没录|空着|留空|留白", "没填"),
    (r"填齐|填完整|填满|完整填写", "填全"),
    (r"不一样|各异|不同的?(?!渠道|地区|客群|产品)|非重复|去掉重复的?", "不重复"),
    (r"多少种|几类|多少类|几样", "几种"),
    (r"多少个|多少笔|多少条|几条|几笔|几处", "几个"),
    (r"总共|合计|总计", "一共"),
    (r"有多大规模|有多大|规模如何|规模多大|多大规模", "规模"),
    (r"书写|记载|记录成|写成", "写"),
    (r"讲一讲|讲解一下|讲解|说说|讲一下|讲下|科普一下|聊聊", "讲讲"),
    (r"dpd(?:1|30|60|90)\+?(?:账户|本金)?(?:占比|率)?|vintage|滚动率|迁移率|逾期率|回收率|账龄|逾期迁移|恢复正常率", "指标"),
    (r"华[东南北中]|西南|西北|东北|m[0-9]\+?", "客群"),
    (r"仅仅?显示|仅仅?展示|只显示|只展示|仅呈现|只呈现", "只展示"),
    (r"限定在|锁定在|限定到|缩小到|缩到|锁定到", "限定在"),
    (r"最?近[几一二两三四五六七八九十0-9]+个?月", "近几个月"),
    (r"走势|走向|趋势", "走势"),
    (r"对照|比一比|对比|比较一下", "比较"),
    (r"c卡|行为评分卡|贷后评分模型", "评分卡"),
    (r"(?:这列){2,}", "这列"),
)


def normalize(question, columns=()):
    def clean(value):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value)).lower())

    text = clean(question)
    for name in sorted(map(clean, columns), key=len, reverse=True):
        if len(name) < 2 or name not in text or name in ("渠道", "地区", "客群", "产品"):
            continue
        text = text.replace(name, "日期" if re.search("日期|时间|年月|date|month", name) else "这列")
    for pattern, canonical in ALIASES:
        text = re.sub(pattern, canonical, text)
    return re.sub(r"[^\w+]", "", text)


def features(text):
    return Counter(text[i:i+n] for n in (1, 2, 3) for i in range(len(text)-n+1))


@dataclass(frozen=True)
class Match:
    label: str
    score: float
    runner_up: str
    margin: float

    @property
    def rejection(self):
        if self.label == "ambiguous":
            return "ambiguous_intent"
        if self.score < MIN_SCORE:
            return "low_similarity"
        if self.margin < MIN_MARGIN:
            return "close_intents"
        return ""

    @property
    def accepted(self):
        return not self.rejection


class SemanticIndex:
    """Fit truncated SVD on normalized character n-grams of non-private examples."""

    def __init__(self, groups):
        samples = [(label, features(normalize(q))) for label, examples in groups.items() for q in examples]
        self.labels = [label for label, _ in samples]
        df = Counter(key for _, counts in samples for key in counts)
        self.vocab = {key: i for i, key in enumerate(sorted(df))}
        self.idf = np.array([1 + np.log((1 + len(samples)) / (1 + df[key])) for key in self.vocab])
        matrix = np.stack([self._encode(counts) for _, counts in samples])
        # The small example-by-example Gram matrix avoids fitting a large vocabulary SVD.
        eigenvalues, basis = np.linalg.eigh(matrix @ matrix.T)
        rank = min(RANK, int(np.count_nonzero(eigenvalues > 1e-8)))
        if rank < 2:
            raise ValueError("意图索引样本不足")
        self.projection = matrix.T @ (basis[:, -rank:] / np.sqrt(eigenvalues[-rank:]))
        projected = matrix @ self.projection
        self.vectors = projected / np.maximum(np.linalg.norm(projected, axis=1, keepdims=True), 1e-9)

    def _encode(self, counts):
        vector = np.zeros(len(self.vocab))
        for term, count in counts.items():
            idx = self.vocab.get(term)
            if idx is not None:
                vector[idx] = (1 + np.log(count)) * (0.65, 1.0, 0.65)[len(term)-1]
        vector *= self.idf
        return vector / max(float(np.linalg.norm(vector)), 1e-9)

    def match(self, question, columns=()):
        counts = features(normalize(question, columns))
        query = self._encode(counts) @ self.projection
        norm = float(np.linalg.norm(query))
        if norm < 1e-8:
            return Match("", 0., "", 0.)
        # Losing unknown words in the projection must not turn a fragment into a perfect match.
        coverage = sum(n for term, n in counts.items() if term in self.vocab) / sum(counts.values())
        scores = self.vectors @ (query / norm) * np.sqrt(coverage)
        best = {}
        for label, score in zip(self.labels, scores):
            best[label] = max(best.get(label, 0.), float(score))
        # Different examples of the same operation are not competing intents.
        first, second = sorted(best, key=best.get, reverse=True)[:2]
        return Match(first, best[first], second, best[first] - best[second])


@lru_cache(maxsize=1)
def baseline():
    return SemanticIndex(json.loads(EXAMPLES.read_text(encoding="utf-8")))


@dataclass(frozen=True)
class DenseMatch(Match):
    @property
    def rejection(self):
        if self.label == "ambiguous":
            return "ambiguous_intent"
        if self.score < .72:
            return "low_similarity"
        return "close_intents" if self.margin < .045 else ""


class BGEIndex:
    def __init__(self, groups):
        from .embedding import encode
        samples = [(label, q) for label, examples in groups.items() for q in examples]
        self.labels, texts = zip(*samples)
        self.matrix = encode(list(texts))

    def match(self, question, columns=()):
        from .embedding import encode
        query = normalize(question, columns) if len(columns) else question
        scores = self.matrix @ encode([query])[0]
        by_label = {}
        for label, score in zip(self.labels, scores):
            by_label[label] = max(float(score), by_label.get(label, -1))
        first, second = sorted(by_label, key=by_label.get, reverse=True)[:2]
        return DenseMatch(first, by_label[first], second, by_label[first]-by_label[second])


@lru_cache(maxsize=1)
def index():
    from .embedding import model
    if model() is None:
        return baseline()
    return BGEIndex(json.loads(EXAMPLES.read_text(encoding="utf-8")))
