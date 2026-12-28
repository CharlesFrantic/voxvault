from __future__ import annotations

from dataclasses import dataclass

from .merger import MergedLexicon


@dataclass
class SessionHotwordPack:
    matched_sectors: list[str]
    hotwords: list[str]
    context_string: str
    confusion_pairs: dict[str, str]


def route_session_hotwords(
    lexicon: MergedLexicon,
    note_title: str = "",
    note_excerpt: str = "",
    note_hotwords: list[str] | None = None,
    max_hotwords: int = 120,
) -> SessionHotwordPack:
    """50ms session-time budget router: selects top 1-2 relevant sector packs + Tier 1 + note hotwords (<=120)."""
    probe = f"{note_title} {' '.join(note_hotwords or [])} {note_excerpt[:600]}".lower()

    # Score each sector pack by overlap with current note context
    scored_sectors: list[tuple[int, str]] = []
    for sec, terms in lexicon.sector_packs.items():
        score = 0
        if sec.lower() in probe:
            score += 6
        for t in terms[:80]:
            tl = t.lower()
            if len(tl) >= 2 and tl in probe:
                score += 3 if len(tl) >= 3 else 1
        if score > 0:
            scored_sectors.append((score, sec))

    scored_sectors.sort(key=lambda x: x[0], reverse=True)
    matched_sectors = [sec for _, sec in scored_sectors[:2]]

    # Assemble exact golden-budget hotwords (Note-specific -> Matched sectors -> Tier 1 global core)
    selected: list[str] = []
    seen: set[str] = set()

    def _add(term: str, limit: int) -> None:
        t = str(term).strip()
        if not t or t in seen or t in lexicon.blocked_terms or len(selected) >= limit:
            return
        seen.add(t)
        selected.append(t)

    # 1. Current note hotwords first (~15 slots)
    for t in (note_hotwords or []):
        _add(t, min(max_hotwords, 20))

    # 2. Matched sector pack terms (~60 slots)
    sector_cap = min(max_hotwords, len(selected) + 65)
    for sec in matched_sectors:
        for t in lexicon.sector_packs.get(sec, []):
            _add(t, sector_cap)

    # 3. Tier 1 global core terms (~45 slots)
    for t in lexicon.global_terms:
        _add(t, max_hotwords)

    # 4. If no sector matched and room remains, sprinkle top terms from top packs
    if not matched_sectors and len(selected) < max_hotwords:
        for sec, terms in lexicon.sector_packs.items():
            for t in terms[:10]:
                _add(t, max_hotwords)

    # Keep ASR hotwords compact (<=50 clean terms, no prose prefix & no raw YYYYMMDD filename)
    # so Qwen3-ASR never echoes back a giant prompt during pauses. Full `selected` (<=120) still feeds Qwen3-8B.
    import re
    asr_terms = []
    for w in selected:
        cleaned = re.sub(r"^\d{8}[_\-\s]*", "", w).strip()
        if not cleaned or len(cleaned) > 18 or cleaned.endswith("-"):
            continue
        if cleaned not in asr_terms:
            asr_terms.append(cleaned)
        if len(asr_terms) >= 50:
            break
    context_str = "、".join(asr_terms) if asr_terms else ""
    return SessionHotwordPack(
        matched_sectors=matched_sectors,
        hotwords=selected,
        context_string=context_str,
        confusion_pairs=dict(lexicon.confusion_pairs),
    )
