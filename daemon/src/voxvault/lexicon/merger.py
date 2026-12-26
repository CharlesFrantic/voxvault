from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..config import VoxVaultConfig, expand_path


@dataclass
class MergedLexicon:
    global_terms: list[str]
    sector_packs: dict[str, list[str]]
    confusion_pairs: dict[str, str]
    blocked_terms: set[str]
    updated_at: str
    provider_used: str
    total_terms: int


def _clean_term(t: str) -> str:
    s = str(t).strip()
    if len(s) < 2 or len(s) > 18:
        return ""
    return s


def _decay_score(count: float, last_seen_ts: float, half_life_days: float = 90.0) -> float:
    age_days = max(0.0, (time.time() - last_seen_ts) / 86400.0)
    return count * math.pow(0.5, age_days / max(half_life_days, 1.0))


class LexiconStore:
    """Maintains glossary_auto.yaml (machine refreshed) + glossary_pinned.yaml (human protected) + time decay."""

    def __init__(self, cfg: VoxVaultConfig) -> None:
        self.cfg = cfg
        self.auto_path = cfg.glossary_auto_path
        self.pinned_path = cfg.glossary_pinned_path
        self.half_life_days = float(cfg.get("lexicon_forge", "time_decay_half_life_days", default=90))

    def _load_yaml(self, p: Path) -> dict[str, Any]:
        if not p.exists():
            return {}
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_yaml(self, p: Path, data: dict[str, Any]) -> None:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def merge_new_extraction(
        self,
        extracted: dict[str, Any],
        provider_used: str,
        scan_stats: dict[str, int],
        full_rebuild: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        existing = {} if full_rebuild else self._load_yaml(self.auto_path)

        # Preserve weighted term records {term: {count, last_seen}}
        g_meta: dict[str, dict[str, float]] = dict(existing.get("global_terms_meta") or {})
        s_meta: dict[str, dict[str, dict[str, float]]] = {
            k: dict(v) for k, v in (existing.get("sector_packs_meta") or {}).items() if isinstance(v, dict)
        }
        c_pairs: dict[str, str] = dict(existing.get("confusion_pairs") or {})

        added_terms: list[str] = []
        added_pairs: list[tuple[str, str]] = []

        for t in extracted.get("global_terms") or []:
            ct = _clean_term(t)
            if not ct:
                continue
            if ct not in g_meta:
                added_terms.append(ct)
                g_meta[ct] = {"count": 1.0, "last_seen": now}
            else:
                g_meta[ct]["count"] = float(g_meta[ct].get("count", 1.0)) + 1.0
                g_meta[ct]["last_seen"] = now

        for sector, terms in (extracted.get("sector_packs") or {}).items():
            if not isinstance(terms, list):
                continue
            sec = str(sector).strip()
            if not sec:
                continue
            bucket = s_meta.setdefault(sec, {})
            for t in terms:
                ct = _clean_term(t)
                if not ct:
                    continue
                if ct not in bucket:
                    added_terms.append(f"{sec}:{ct}")
                    bucket[ct] = {"count": 1.0, "last_seen": now}
                else:
                    bucket[ct]["count"] = float(bucket[ct].get("count", 1.0)) + 1.0
                    bucket[ct]["last_seen"] = now

        for wrong, right in (extracted.get("confusion_pairs") or {}).items():
            w = _clean_term(wrong)
            r = _clean_term(right)
            if w and r and w != r:
                if w not in c_pairs:
                    added_pairs.append((w, r))
                c_pairs[w] = r

        auto_doc = {
            "updated_at": now_iso,
            "provider_used": provider_used,
            "scan_stats": scan_stats,
            "global_terms_meta": g_meta,
            "sector_packs_meta": s_meta,
            "confusion_pairs": c_pairs,
        }
        self._save_yaml(self.auto_path, auto_doc)

        report_path = self._write_diff_report(now_iso, provider_used, scan_stats, added_terms, added_pairs)
        merged = self.load_merged()
        return {
            "updated_at": now_iso,
            "provider_used": provider_used,
            "added_terms_count": len(added_terms),
            "added_pairs_count": len(added_pairs),
            "total_terms": merged.total_terms,
            "sectors": {k: len(v) for k, v in merged.sector_packs.items()},
            "scan_stats": scan_stats,
            "report_path": str(report_path),
        }

    def _write_diff_report(
        self,
        now_iso: str,
        provider_used: str,
        scan_stats: dict[str, int],
        added_terms: list[str],
        added_pairs: list[tuple[str, str]],
    ) -> Path:
        out_dir = expand_path(
            self.cfg.get(
                "lexicon_forge",
                "output_report_dir",
                default=str(self.cfg.home_dir / "reports"),
            )
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        report_path = out_dir / "VoxVault_词库更新简报.md"
        lines = [
            f"# VoxVault 专业词库更新简报",
            "",
            f"- **更新时间**：`{now_iso}`",
            f"- **提纯引擎**：`{provider_used}`",
            f"- **语料扫描统计**：命中 `{scan_stats.get('total_matched', 0)}` 份文档，本次增量处理 `{scan_stats.get('extracted_docs', 0)}` 份（防火墙屏蔽 `{scan_stats.get('skipped_ext', 0)}` 个代码/非文档文件与 `{scan_stats.get('skipped_dirs', 0)}` 个噪声目录）",
            f"- **本次新增**：`+{len(added_terms)}` 术语 · `+{len(added_pairs)}` 同音纠错映射",
            "",
            "## 本次新增术语（前 60 项）",
            "",
            "、".join(f"`{t}`" for t in added_terms[:60]) if added_terms else "_（本次无新增术语）_",
            "",
            "## 本次新增同音纠错映射",
            "",
        ]
        if added_pairs:
            for w, r in added_pairs[:50]:
                lines.append(f"- `{w}` → **{r}**")
        else:
            lines.append("_（本次无新增映射）_")
        lines.append("")
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path

    def load_merged(self) -> MergedLexicon:
        """Combines glossary_pinned.yaml (highest priority, never overwritten) + time-decayed glossary_auto.yaml."""
        pinned = self._load_yaml(self.pinned_path)
        auto = self._load_yaml(self.auto_path)

        blocked = {_clean_term(t) for t in (pinned.get("blocked_terms") or []) if _clean_term(t)}

        # 1. Global terms: pinned first, then auto sorted by time-decayed score
        g_list: list[str] = []
        seen_g: set[str] = set()
        for t in pinned.get("pinned_global_terms") or []:
            ct = _clean_term(t)
            if ct and ct not in blocked and ct not in seen_g:
                g_list.append(ct)
                seen_g.add(ct)

        auto_g = auto.get("global_terms_meta") or {}
        scored_g = sorted(
            auto_g.items(),
            key=lambda kv: _decay_score(float(kv[1].get("count", 1)), float(kv[1].get("last_seen", 0)), self.half_life_days),
            reverse=True,
        )
        for ct, _meta in scored_g:
            if ct and ct not in blocked and ct not in seen_g:
                g_list.append(ct)
                seen_g.add(ct)

        # 2. Sector packs: pinned terms at head of each sector, followed by time-decayed auto terms
        packs: dict[str, list[str]] = {}
        for sec, terms in (pinned.get("pinned_sector_packs") or {}).items():
            if not isinstance(terms, list):
                continue
            bucket = packs.setdefault(str(sec), [])
            for t in terms:
                ct = _clean_term(t)
                if ct and ct not in blocked and ct not in bucket:
                    bucket.append(ct)

        for sec, tmap in (auto.get("sector_packs_meta") or {}).items():
            if not isinstance(tmap, dict):
                continue
            bucket = packs.setdefault(str(sec), [])
            scored = sorted(
                tmap.items(),
                key=lambda kv: _decay_score(float(kv[1].get("count", 1)), float(kv[1].get("last_seen", 0)), self.half_life_days),
                reverse=True,
            )
            for ct, _meta in scored:
                if ct and ct not in blocked and ct not in bucket:
                    bucket.append(ct)

        # 3. Confusion pairs: auto merged with pinned overriding
        conf: dict[str, str] = {}
        for w, r in (auto.get("confusion_pairs") or {}).items():
            if w and r and r not in blocked:
                conf[str(w)] = str(r)
        for w, r in (pinned.get("confusion_pairs") or {}).items():
            if w and r and r not in blocked:
                conf[str(w)] = str(r)

        total = len(g_list) + sum(len(v) for v in packs.values())
        return MergedLexicon(
            global_terms=g_list,
            sector_packs=packs,
            confusion_pairs=conf,
            blocked_terms=blocked,
            updated_at=str(auto.get("updated_at", "未刷新（仅人工护城河）")),
            provider_used=str(auto.get("provider_used", "pinned_only")),
            total_terms=total,
        )

    def add_feedback_pair(self, wrong: str, right: str, sector: str = "") -> dict[str, Any]:
        """Persists user manual correction into glossary_pinned.yaml so future refreshes never lose it."""
        w = _clean_term(wrong)
        r = _clean_term(right)
        if not w or not r or w == r:
            raise ValueError("Invalid feedback pair")
        pinned = self._load_yaml(self.pinned_path)
        pairs = dict(pinned.get("confusion_pairs") or {})
        pairs[w] = r
        pinned["confusion_pairs"] = pairs

        if sector:
            sp = dict(pinned.get("pinned_sector_packs") or {})
            bucket = list(sp.get(sector) or [])
            if r not in bucket:
                bucket.insert(0, r)
            sp[sector] = bucket
            pinned["pinned_sector_packs"] = sp
        else:
            gt = list(pinned.get("pinned_global_terms") or [])
            if r not in gt:
                gt.insert(0, r)
            pinned["pinned_global_terms"] = gt

        self._save_yaml(self.pinned_path, pinned)
        return {"wrong": w, "right": r, "sector": sector or "global", "saved_to": str(self.pinned_path)}
