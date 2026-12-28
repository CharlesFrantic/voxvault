from __future__ import annotations

import gc
import json
import logging
import os
import re
import threading
import time
from typing import Any, Optional

from .fast_path_and_guard import validate_fidelity

logger = logging.getLogger(__name__)

JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

SYSTEM_PROMPT = """你是运行在本地的实时语音顺滑与同音纠偏器（类端侧速记模式）。
严格遵守以下 4 条规则：
1. 仅允许：删除无意义口头禅/结巴卡壳（呃、啊、嗯、额、那个那个、重复词）、结合【本场热词】与【同音纠错表】修正明显错别字及英文大小写、补全自然标点。
2. 绝对红线：严禁摘要总结、严禁公文腔润色、严禁改动或遗漏任何数字/百分比/时间/范围及发言人口语态度（如“大概”“可能”“还行”“说实话”必须保留）。
3. 【Diff-Only 极简协议】若某句无需修改，仅返回 {"id":"...","keep":true}；仅对需要改动的句子返回 {"id":"...","text":"修正后的完整句子"}。
4. 直接输出纯 JSON 数组，禁止输出任何解释、Markdown 围栏或多余文字。

示例输入：[{"id":"u1","text":"新版检索准确率已经到85%以上了。"},{"id":"u2","text":"呃那个库伯内蒂斯和拉格其实大概下个月上线"}]
示例输出：[{"id":"u1","keep":true},{"id":"u2","text":"Kubernetes 和 RAG 其实大概下个月上线。"}]"""


class LocalRefinerEngine:
    """100% local Apple Silicon MLX Qwen3-8B-4bit (No-Think) refiner with Diff-Only protocol & prefix KV-cache."""

    def __init__(
        self,
        model_id: str = "mlx-community/Qwen3-8B-4bit",
        enable_thinking: bool = False,
        temperature: float = 0.0,
        clear_cache_every_n: int = 5,
        enforce_numbers: bool = True,
        min_length_ratio: float = 0.65,
        max_length_ratio: float = 1.18,
        gpu_lock: Optional[threading.RLock] = None,
    ) -> None:
        self.model_id = model_id
        self.enable_thinking = enable_thinking
        self.temperature = temperature
        self.clear_cache_every_n = max(1, clear_cache_every_n)
        self.enforce_numbers = enforce_numbers
        self.min_length_ratio = min_length_ratio
        self.max_length_ratio = max_length_ratio
        self._gpu_lock = gpu_lock or threading.RLock()

        self._model = None
        self._tokenizer = None
        self._batch_count = 0
        self._session_hotwords: list[str] = []
        self._session_confusion: dict[str, str] = {}
        self._note_title: str = ""

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def configure_session(
        self,
        note_title: str,
        hotwords: list[str],
        confusion_pairs: dict[str, str],
    ) -> None:
        self._note_title = note_title
        self._session_hotwords = hotwords[:120]
        self._session_confusion = dict(list(confusion_pairs.items())[:80])

    def load(self) -> None:
        with self._gpu_lock:
            if self._model is not None:
                return
            from huggingface_hub import snapshot_download
            from mlx_lm import load as lm_load

            t0 = time.monotonic()
            target = self.model_id
            try:
                target = snapshot_download(self.model_id, local_files_only=True)
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"
            except Exception:
                pass
            logger.info("Loading 100%% local refiner model: %s (resolved=%s)", self.model_id, target)
            self._model, self._tokenizer = lm_load(target)
            logger.info("Loaded local refiner %s in %.2fs", self.model_id, time.monotonic() - t0)

    def unload(self) -> None:
        with self._gpu_lock:
            if self._model is None:
                return
            self._model = None
            self._tokenizer = None
            gc.collect()
            try:
                import mlx.core as mx
                mx.clear_cache()
            except Exception:
                pass
            logger.info("Unloaded local refiner model (reclaimed ~4.8GB)")

    def _build_prompt(
        self,
        context_lines: list[str],
        batch_items: list[dict[str, str]],
    ) -> str:
        hot_str = "、".join(self._session_hotwords) if self._session_hotwords else "（无）"
        conf_str = (
            "；".join(f"{k}->{v}" for k, v in self._session_confusion.items())
            if self._session_confusion
            else "（无）"
        )
        ctx_str = "\n".join(context_lines[-8:]) if context_lines else "（会话刚开始）"
        user_content = (
            f"【主题】{self._note_title or '语音记录'}\n"
            f"【本场热词】{hot_str}\n"
            f"【同音纠错表】{conf_str}\n"
            f"【前文已定稿上下文】\n{ctx_str}\n\n"
            f"【待顺滑原始语音 JSON】\n{json.dumps(batch_items, ensure_ascii=False)}"
        )

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]
        assert self._tokenizer is not None
        try:
            return self._tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=self.enable_thinking,
            )
        except TypeError:
            return self._tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            )

    def refine_batch(
        self,
        context_lines: list[str],
        batch_items: list[dict[str, str]],
    ) -> dict[str, tuple[str, str]]:
        """Refines a batch of utterances locally.
        Returns mapping: utt_id -> (final_text, status['refined'|'guard_fallback']).
        """
        if not batch_items:
            return {}

        # Pre-filter malformed/oversized ASR chunks (>400 chars or comma char-spam) so 8B never stalls
        results: dict[str, tuple[str, str]] = {}
        safe_items: list[dict[str, str]] = []
        for item in batch_items:
            txt = item.get("text", "")
            sep_cnt = txt.count("，") + txt.count(",")
            if len(txt) > 400 or (sep_cnt >= 12 and (len(txt) / max(sep_cnt, 1)) < 3.5) or "关键术语" in txt.replace("，", "").replace(",", ""):
                logger.warning("Skipping malformed/oversized utterance %s before 8B (%d chars)", item["id"], len(txt))
                results[item["id"]] = (txt, "guard_fallback")
            else:
                safe_items.append(item)
        if not safe_items:
            return results
        batch_items = safe_items

        raw_map = {item["id"]: item["text"] for item in batch_items}
        t0 = time.monotonic()

        with self._gpu_lock:
            if self._model is None:
                self.load()
            assert self._model is not None and self._tokenizer is not None

            from mlx_lm import generate as lm_generate
            from mlx_lm.sample_utils import make_sampler

            prompt = self._build_prompt(context_lines, batch_items)
            max_tokens = min(1024, max(160, sum(len(x["text"]) for x in batch_items) * 2 + 80))

            gen_kwargs: dict[str, Any] = {"max_tokens": max_tokens, "verbose": False}
            try:
                gen_kwargs["sampler"] = make_sampler(temp=self.temperature)
            except Exception:
                gen_kwargs["temp"] = self.temperature

            raw_out = lm_generate(self._model, self._tokenizer, prompt=prompt, **gen_kwargs)

            self._batch_count += 1
            if self._batch_count % self.clear_cache_every_n == 0:
                try:
                    import mlx.core as mx
                    mx.clear_cache()
                except Exception:
                    pass

        cleaned = THINK_TAG_RE.sub("", str(raw_out)).strip()
        m = JSON_ARRAY_RE.search(cleaned)
        parsed: list[dict[str, Any]] = []
        if m:
            try:
                data = json.loads(m.group(0))
                if isinstance(data, list):
                    parsed = [x for x in data if isinstance(x, dict)]
            except Exception as exc:
                logger.warning("Failed parsing local refiner JSON: %s", exc)

        by_id = {str(x.get("id", "")): x for x in parsed}

        for uid, raw_text in raw_map.items():
            entry = by_id.get(uid)
            if not entry:
                results[uid] = (raw_text, "guard_fallback")
                continue
            if entry.get("keep") is True:
                results[uid] = (raw_text, "refined")
                continue
            cand = str(entry.get("text", "")).strip()
            verdict = validate_fidelity(
                raw_text,
                cand,
                enforce_numbers=self.enforce_numbers,
                min_ratio=self.min_length_ratio,
                max_ratio=self.max_length_ratio,
            )
            if verdict.accepted:
                results[uid] = (verdict.text, "refined")
            else:
                logger.info("Fidelity guardrail rejected %s (%s); kept raw utterance.", uid, verdict.reason)
                results[uid] = (raw_text, "guard_fallback")

        logger.info("Local 8B refined %d utterances in %.2fs", len(batch_items), time.monotonic() - t0)
        return results

    def generate_text(self, system_prompt: str, user_prompt: str, max_tokens: int = 1200) -> str:
        """General local MLX generation helper (used by offline Lexicon Forge local_8b provider)."""
        with self._gpu_lock:
            if self._model is None:
                self.load()
            assert self._model is not None and self._tokenizer is not None
            from mlx_lm import generate as lm_generate
            from mlx_lm.sample_utils import make_sampler

            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
            try:
                prompt = self._tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
                )
            except TypeError:
                prompt = self._tokenizer.apply_chat_template(
                    messages, tokenize=False, add_generation_prompt=True
                )
            raw_out = lm_generate(
                self._model,
                self._tokenizer,
                prompt=prompt,
                max_tokens=max_tokens,
                sampler=make_sampler(temp=0.1),
                verbose=False,
            )
            return THINK_TAG_RE.sub("", str(raw_out)).strip()
