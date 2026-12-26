from __future__ import annotations

import difflib
import re


TOKEN_RE = re.compile(r"[\u4e00-\u9fa5]{2,8}|[A-Za-z0-9\.\-]{2,14}")


def extract_manual_correction_pairs(before_text: str, after_text: str) -> list[tuple[str, str]]:
    """Extracts probable (wrong_term -> right_term) edits made manually by the user in Obsidian."""
    pairs: list[tuple[str, str]] = []
    sm = difflib.SequenceMatcher(None, before_text, after_text)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace":
            continue
        old_seg = before_text[i1:i2].strip()
        new_seg = after_text[j1:j2].strip()
        if 2 <= len(old_seg) <= 10 and 2 <= len(new_seg) <= 12 and old_seg != new_seg:
            if "\n" not in old_seg and "\n" not in new_seg:
                pairs.append((old_seg, new_seg))
    return pairs[:10]
