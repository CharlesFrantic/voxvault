from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

import httpx

from ..config import VoxVaultConfig
from .prefilter import CandidatePool

logger = logging.getLogger(__name__)

JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)

LEXICON_SYSTEM_PROMPT = """你是资深多领域语音识别（ASR）专业词库架构师。
请从用户提供的【近期文档标题】与【候选高频词池】中，提炼高质量的中英文语音识别热词库，用于提升语音转文字（ASR）与同音字纠错的准确率。

要求：
1. 剔除通用日常词、停用词、HTML/代码/无意义缩写。
2. 归类为结构化 JSON：
   - `global_terms`: 跨主题通用高频专业词或中英缩写（最多 50 个，如 API, SLA, MVP, KPI, Benchmark）。
   - `sector_packs`: 按用户文档实际主题聚类（如 `软件研发与AI`、`学术课程与科研`、`产品运营与商业`、`医疗健康与生命科学`、`法务合规与管理` 等，完全根据语料自动命名），每个主题 15~60 个精准专有名词/术语/机构名。
   - `confusion_pairs`: 逆向推演中文语音识别最容易听错的**同音/近音错别字映射**（key=易错听写形式，value=正确写法，至少 20~60 组，例如 `"库伯内蒂斯":"Kubernetes"`, `"拉格":"RAG"`, `"维伯索克特":"WebSocket"`, `"派森":"Python"`）。
3. 严格只输出纯 JSON 对象，不要包含解释文字或 Markdown 围栏。"""


class LexiconExtractorRouter:
    """Multi-provider offline lexicon extractor: local_8b | lan_llm | cloud | rules_only."""

    def __init__(self, cfg: VoxVaultConfig, local_refiner: Any = None) -> None:
        self.cfg = cfg
        self.local_refiner = local_refiner

    def _build_user_prompt(self, pool: CandidatePool) -> str:
        titles_str = "\n".join(f"- {t}" for t in pool.doc_titles[:50])
        terms_str = ", ".join(f"{t}({c})" for t, c in pool.terms[:350])
        return (
            f"【近期文档标题（节选）】\n{titles_str}\n\n"
            f"【候选高频专业词与缩写（词(频次)）】\n{terms_str}\n\n"
            f"请输出严格 JSON：{{\"global_terms\": [...], \"sector_packs\": {{\"主题名\": [...]}}, \"confusion_pairs\": {{\"错词\": \"正词\"}}}}"
        )

    def _call_openai_compat(self, base_url: str, model: str, api_key: str, timeout: float, user_prompt: str) -> str:
        url = base_url.rstrip("/") + "/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "temperature": 0.1,
            "max_tokens": 2500,
            "messages": [
                {"role": "system", "content": LEXICON_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        is_local = any(h in base_url for h in ("127.0.0.1", "localhost", "192.168.", "10."))
        with httpx.Client(timeout=timeout, trust_env=not is_local) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
            return str(data["choices"][0]["message"]["content"])

    @staticmethod
    def _parse_json_result(raw: str) -> Optional[dict[str, Any]]:
        m = JSON_OBJ_RE.search(raw)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict) and ("sector_packs" in obj or "global_terms" in obj):
                return obj
        except Exception as exc:
            logger.warning("Lexicon JSON parse error: %s", exc)
        return None

    @staticmethod
    def _heuristic_fallback(pool: CandidatePool) -> dict[str, Any]:
        """Deterministic zero-LLM fallback clustering when offline and local LLM not requested."""
        topic_rules = {
            "软件研发与AI": ("Kubernetes", "Docker", "FastAPI", "WebSocket", "GraphQL", "RAG", "Transformer", "KV-Cache", "ONNX", "MLX", "Python", "TypeScript", "API", "GPU", "LLM", "Agent", "算法", "架构", "集群", "网关"),
            "学术课程与科研": ("梯度下降", "贝叶斯", "注意力机制", "泊松", "双盲", "显著性", "回归", "微分", "矩阵", "定理", "定律", "实验", "论文", "综述"),
            "产品运营与商业": ("留存率", "转化漏斗", "A/B测试", "MVP", "NPS", "冷启动", "增长", "漏斗", "复购", "用户访谈", "路线图", "OKR"),
            "医疗健康与生命科学": ("临床", "病理", "双盲实验", "基因", "细胞", "医药", "生物", "指南", "诊疗"),
            "法务合规与管理": ("知识产权", "合规", "排他条款", "隐私", "审计", "SLA", "保密协议", "NDA"),
        }
        packs: dict[str, list[str]] = {k: [] for k in topic_rules}
        global_terms: list[str] = []

        for term, _cnt in pool.terms:
            placed = False
            for sec, kws in topic_rules.items():
                if any(kw.lower() in term.lower() for kw in kws):
                    if term not in packs[sec] and len(packs[sec]) < 60:
                        packs[sec].append(term)
                    placed = True
                    break
            if not placed and len(global_terms) < 60:
                global_terms.append(term)

        packs = {k: v for k, v in packs.items() if v}
        return {
            "global_terms": global_terms,
            "sector_packs": packs,
            "confusion_pairs": {},
        }

    def extract(self, pool: CandidatePool, provider: Optional[str] = None) -> tuple[dict[str, Any], str]:
        chosen = provider or str(self.cfg.get("lexicon_forge", "default_provider", default="local_8b"))
        user_prompt = self._build_user_prompt(pool)

        if chosen not in ("local_8b", "rules_only"):
            pcfg = self.cfg.get("lexicon_forge", "providers", chosen, default={}) or {}
            base_url = str(pcfg.get("base_url", ""))
            model = str(pcfg.get("model", ""))
            api_key = os.environ.get(str(pcfg.get("api_key_env", "")), "") or str(pcfg.get("api_key", ""))
            timeout = float(pcfg.get("timeout_sec", 45.0))
            if base_url and model:
                try:
                    raw = self._call_openai_compat(base_url, model, api_key, timeout, user_prompt)
                    parsed = self._parse_json_result(raw)
                    if parsed is not None:
                        return parsed, f"{chosen}:{model}"
                except Exception as exc:
                    logger.warning("Lexicon provider %s failed (%s), falling back to heuristic", chosen, exc)

        if chosen == "local_8b" and self.local_refiner is not None:
            try:
                raw = self.local_refiner.generate_text(LEXICON_SYSTEM_PROMPT, user_prompt, max_tokens=2000)
                parsed = self._parse_json_result(raw)
                if parsed is not None:
                    return parsed, "local_8b"
            except Exception as exc:
                logger.warning("Lexicon local_8b failed (%s), falling back to heuristic", exc)

        return self._heuristic_fallback(pool), f"{chosen}->heuristic_fallback"
