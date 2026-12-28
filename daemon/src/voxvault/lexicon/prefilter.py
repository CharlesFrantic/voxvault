from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .scanner import ScannedDocument

# High-value technical/domain acronyms & mixed tokens (e.g. Kubernetes, FastAPI, RAG, P99, KV-Cache, WebSocket, 16kHz)
ACRONYM_RE = re.compile(r"\b(?:[A-Z][A-Za-z0-9\.\-]{1,16}|[0-9]+(?:\.[0-9]+)?(?:ms|Hz|kHz|GB|MB|TB|G|T|M|K))\b")
# Chinese domain terminology & proper-noun indicators (2-8 chars ending in common domain suffixes)
CN_ENTITY_RE = re.compile(
    r"[\u4e00-\u9fa5]{2,6}(?:算法|架构|框架|协议|引擎|网络|模型|机制|定理|定律|分布|实验|路径|条款|集群|网关|缓存|调度|推理|检索|量化|系统|平台|科技|电子|生物|医药|能源|材料|学院|实验室)"
)
# Quoted or bolded domain terms in Markdown (**term** or 「term」 or 《term》)
MARKED_TERM_RE = re.compile(r"(?:\*\*|「|『|【)([\u4e00-\u9fa5A-Za-z0-9\.\-\s]{2,16})(?:\*\*|」|』|】)")

STOPWORDS = {
    "HTTP", "HTTPS", "HTML", "JSON", "YAML", "UTF", "PDF", "DOCX", "TODO", "NOTE",
    "TRUE", "FALSE", "NULL", "NONE", "FILE", "PATH", "CODE", "DATA", "INFO", "DATE",
    "THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT", "OUR", "YOUR", "WAS", "ARE",
    "NOT", "BUT", "ALL", "CAN", "HAS", "HAVE", "WILL", "NEW", "MAY", "OUT", "USE",
    "COMPANY", "GROUP", "LIMITED", "LTD", "INC", "CORP", "HOLDINGS", "SERVICES",
    "BOARD", "SHARE", "STOCK", "PAGE", "PASS", "SOURCE", "RESEARCH", "REPORT",
    "AGREEMENT", "FRAMEWORK", "STRUCTURED", "AUXILIARY", "PHASE", "DECEMBER",
    "NOVEMBER", "OCTOBER", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "JUNE", "JULY",
    "AUGUST", "SEPTEMBER", "CHINA", "HONG", "KONG", "SICHUAN", "SHANGHAI", "BEIJING",
    "BANK", "EXCHANGE", "SECURITIES", "INVESTMENT", "CAPITAL", "MANAGEMENT",
    "公司", "市场", "模型", "数据", "行业", "分析", "报告", "研究", "项目", "系统",
    "方案", "中国", "全球", "目前", "未来", "核心", "主要", "重点", "建议", "风险",
    "背景", "结论", "摘要", "目录", "内容", "问题", "情况", "时间", "结果", "相关",
}


@dataclass
class CandidatePool:
    terms: list[tuple[str, int]]
    doc_titles: list[str]
    total_chars_scanned: int


def extract_candidates(docs: list[ScannedDocument], max_candidates: int = 450) -> CandidatePool:
    """Zero-cost local regex + frequency prefilter: compresses MBs of reports into compact candidate pool."""
    counter: Counter[str] = Counter()
    titles: list[str] = []
    total_chars = 0

    for doc in docs:
        titles.append(doc.path.stem)
        txt = doc.text
        total_chars += len(txt)

        # Boost entities appearing in filename/title
        for m in ACRONYM_RE.findall(doc.path.stem):
            tok = m.strip()
            if tok.upper() not in STOPWORDS and len(tok) >= 2:
                counter[tok] += 5
        for m in CN_ENTITY_RE.findall(doc.path.stem):
            if m not in STOPWORDS:
                counter[m] += 5

        for m in ACRONYM_RE.findall(txt):
            tok = m.strip()
            if len(tok) < 2 or tok.isdigit() or tok.upper() in STOPWORDS:
                continue
            if re.fullmatch(r"\d{4}", tok):
                continue
            counter[tok] += 1

        for m in CN_ENTITY_RE.findall(txt):
            if m not in STOPWORDS and 2 <= len(m) <= 12:
                counter[m] += 2

        for m in MARKED_TERM_RE.findall(txt):
            tok = m.strip()
            if 2 <= len(tok) <= 12 and tok not in STOPWORDS and not tok.isdigit() and "\n" not in tok:
                if re.search(r"[\u4e00-\u9fa5A-Z]", tok):
                    counter[tok] += 1

    # Filter low-signal singletons unless plenty of headroom
    filtered = [(k, v) for k, v in counter.most_common(max_candidates * 2) if v >= 2 or "." in k]
    if len(filtered) < 80:
        filtered = counter.most_common(max_candidates)
    return CandidatePool(terms=filtered[:max_candidates], doc_titles=titles[:80], total_chars_scanned=total_chars)
