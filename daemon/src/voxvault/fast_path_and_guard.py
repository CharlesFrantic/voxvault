from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

FILLER_RE = re.compile(
    r"(?:^|[，。、,\s])(?:呃+|嗯+|啊+|额+|哦+|那个那个|就是说|然后然后|怎么说呢)(?=$|[，。、,\s])"
)
STUTTER_RE = re.compile(r"([\u4e00-\u9fa5]{1,3})[，、,\s]*\1(?=[，。、,\s\u4e00-\u9fa5])")
NUM_RE = re.compile(r"\d+(?:\.\d+)?")
CN_NUM_EXPR_RE = re.compile(r"[零〇一二两三四五六七八九十百千万点]+")
CN_VAL = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNIT = {"十": 10, "百": 100, "千": 1000, "万": 10000}


def _cn_to_num_str(expr: str) -> str:
    if not any(ch in CN_VAL or ch in CN_UNIT for ch in expr):
        return expr
    if expr in ("一点", "一下", "一些", "一般", "一定", "一起", "一直", "一个"):
        return expr
    if "点" in expr:
        int_part, frac_part = expr.split("点", 1)
        iv = _cn_to_num_str(int_part) if int_part else "0"
        fv = "".join(str(CN_VAL[c]) for c in frac_part if c in CN_VAL)
        return f"{iv}.{fv}" if fv else iv
    total = 0
    num = 0
    has_unit = any(c in CN_UNIT for c in expr)
    if not has_unit:
        digits = "".join(str(CN_VAL[c]) for c in expr if c in CN_VAL)
        return digits or expr
    for ch in expr:
        if ch in CN_VAL:
            num = CN_VAL[ch]
        elif ch in CN_UNIT:
            unit = CN_UNIT[ch]
            if unit == 10000:
                total = (total + (num if num else 1)) * 10000
                num = 0
            else:
                total += (num if num else 1) * unit
                num = 0
    total += num
    return str(total)


def extract_numeric_signature(text: str) -> list[str]:
    """Normalizes spoken Chinese numerals (e.g. 三十五 -> 35, 一点六 -> 1.6) so ITN passes while drift is caught."""
    # Remove non-quantifier idioms like 一些/一般/一下 before converting
    cleaned = re.sub(r"一[些般下定起直方面]", "", text)
    normalized = CN_NUM_EXPR_RE.sub(lambda m: _cn_to_num_str(m.group(0)), cleaned)
    nums = NUM_RE.findall(normalized)
    # Canonicalize float formatting (e.g., 35.0 -> 35)
    out = []
    for n in nums:
        out.append(n.rstrip("0").rstrip(".") if "." in n else n)
    return out
BAD_CASE_ACRONYMS_RE = re.compile(r"\b(?:cpo|npo|lpo|cowos|hbm3e|ebitda|capex|roe|yoy|qoq|fsd|bci|eml|ai|gpu|tpu)\b")


@dataclass
class GuardVerdict:
    accepted: bool
    text: str
    reason: str = "ok"


class RuleFastPath:
    """0.1ms CPU Rule-First Fast Path using Aho-Corasick + regex.
    Bypasses local Qwen3-8B for clean high-confidence utterances, cutting GPU work by 50%+.
    """

    def __init__(self, logprob_threshold: float = -0.18, confusion_keys: Iterable[str] = ()) -> None:
        self.logprob_threshold = logprob_threshold
        self._keys: set[str] = set()
        self._automaton = None
        self.update_confusion_keys(confusion_keys)

    def update_confusion_keys(self, confusion_keys: Iterable[str]) -> None:
        self._keys = {k.strip() for k in confusion_keys if k and k.strip()}
        self._automaton = None
        if not self._keys:
            return
        try:
            import ahocorasick

            auto = ahocorasick.Automaton()
            for k in self._keys:
                auto.add_word(k, k)
            auto.make_automaton()
            self._automaton = auto
        except Exception:
            self._automaton = None

    def _has_confusion_hit(self, text: str) -> bool:
        if self._automaton is not None:
            for _ in self._automaton.iter(text):
                return True
            return False
        return any(k in text for k in self._keys)

    def can_bypass_llm(self, text: str, avg_logprob: float) -> bool:
        s = text.strip()
        if not s:
            return True
        if avg_logprob < self.logprob_threshold:
            return False
        if FILLER_RE.search(s) or STUTTER_RE.search(s):
            return False
        if BAD_CASE_ACRONYMS_RE.search(s):
            return False
        if self._has_confusion_hit(s):
            return False
        if len(s) >= 24 and not any(p in s for p in ("，", "。", "？", "！", ",", ".", "?", "!")):
            return False
        return s.endswith(("。", "？", "！", ".", "?", "!"))

    @staticmethod
    def light_clean_fallback(text: str) -> str:
        """Ultra-safe regex disfluency cleanup used in low-battery emergency mode."""
        s = FILLER_RE.sub("", text).strip()
        s = re.sub(r"^[，、,\s]+", "", s)
        return s or text


def validate_fidelity(
    raw: str,
    refined: str,
    enforce_numbers: bool = True,
    min_ratio: float = 0.65,
    max_ratio: float = 1.18,
) -> GuardVerdict:
    """Deterministic Python Fidelity Guardrail: prevents LLM summarization, expansion, or number drift."""
    raw_s = raw.strip()
    ref_s = refined.strip()
    if not ref_s:
        return GuardVerdict(False, raw_s, "empty_output")

    # Reject accidental markdown/chatty wrappers
    if ref_s.startswith("```") or "修正后" in ref_s and "修正后" not in raw_s:
        return GuardVerdict(False, raw_s, "wrapper_leak")

    raw_len = max(len(raw_s), 1)
    ratio = len(ref_s) / raw_len
    if raw_len >= 12 and not (min_ratio <= ratio <= max_ratio):
        return GuardVerdict(False, raw_s, f"length_ratio:{ratio:.2f}")

    if enforce_numbers:
        raw_nums = extract_numeric_signature(raw_s)
        ref_nums = extract_numeric_signature(ref_s)
        if raw_nums and not all(n in ref_nums for n in raw_nums):
            return GuardVerdict(False, raw_s, f"numeric_mismatch:{raw_nums}->{ref_nums}")

    return GuardVerdict(True, ref_s, "ok")
