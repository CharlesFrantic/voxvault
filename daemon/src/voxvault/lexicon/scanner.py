from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)


@dataclass
class ScannedDocument:
    path: Path
    sha256: str
    mtime: float
    ext: str
    text: str


class CorpusScanner:
    """Incremental corpus scanner with strict noise firewall (skips .venv, node_modules, .py/.pyc/.js)."""

    def __init__(
        self,
        manifest_db: Path,
        corpus_roots: Iterable[str | Path],
        include_extensions: Iterable[str] = (".md", ".pdf", ".docx", ".html", ".txt"),
        exclude_dirs: Iterable[str] = (
            ".venv",
            "venv",
            "node_modules",
            ".git",
            "__pycache__",
            "_archive",
            "_backup",
            "site-packages",
            "logs",
            "data",
            ".obsidian",
        ),
        pdf_max_pages: int = 15,
        max_file_bytes: int = 40 * 1024 * 1024,
    ) -> None:
        self.manifest_db = manifest_db
        self.manifest_db.parent.mkdir(parents=True, exist_ok=True)
        self.corpus_roots = [Path(os.path.expanduser(str(r))) for r in corpus_roots]
        self.include_exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in include_extensions}
        self.exclude_dirs = set(exclude_dirs)
        self.pdf_max_pages = pdf_max_pages
        self.max_file_bytes = max_file_bytes
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(str(self.manifest_db)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS file_manifest (
                    path TEXT PRIMARY KEY,
                    sha256 TEXT NOT NULL,
                    mtime REAL NOT NULL,
                    processed_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def _is_excluded_dir(self, name: str) -> bool:
        return name in self.exclude_dirs or name.startswith(".")

    def discover_files(self, override_roots: Iterable[str | Path] | None = None) -> tuple[list[Path], dict[str, int]]:
        roots = [Path(os.path.expanduser(str(r))) for r in override_roots] if override_roots else self.corpus_roots
        matched: list[Path] = []
        stats: dict[str, int] = {"skipped_dirs": 0, "skipped_ext": 0, "skipped_large": 0}

        for root in roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                kept_dirs = []
                for d in dirnames:
                    if self._is_excluded_dir(d):
                        stats["skipped_dirs"] += 1
                    else:
                        kept_dirs.append(d)
                dirnames[:] = kept_dirs

                for fname in filenames:
                    if fname.startswith("."):
                        continue
                    ext = Path(fname).suffix.lower()
                    if ext not in self.include_exts:
                        stats["skipped_ext"] += 1
                        continue
                    full = Path(dirpath) / fname
                    try:
                        size = full.stat().st_size
                        if size == 0 or size > self.max_file_bytes:
                            stats["skipped_large"] += 1
                            continue
                    except OSError:
                        continue
                    matched.append(full)
                    stats[ext] = stats.get(ext, 0) + 1

        # Sort newest modified first so incremental batches always prioritize latest research
        matched.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
        return matched, stats

    @staticmethod
    def _file_sha256(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def filter_changed(self, files: list[Path], full: bool = False, limit: int | None = None) -> list[tuple[Path, str, float]]:
        """Fast mtime+size metadata filter (0.3s, avoids triggering OneDrive cloud-only file downloads)."""
        existing: dict[str, tuple[str, float]] = {}
        if not full:
            with sqlite3.connect(str(self.manifest_db)) as conn:
                for p, sha, mt in conn.execute("SELECT path, sha256, mtime FROM file_manifest"):
                    existing[p] = (sha, mt)

        changed: list[tuple[Path, str, float]] = []
        for path in files:
            try:
                st = path.stat()
                mt = st.st_mtime
                # Skip macOS OneDrive cloud-only dehydrated stubs (st_blocks == 0 when st_size > 0)
                if st.st_size > 0 and getattr(st, "st_blocks", 1) == 0:
                    continue
            except OSError:
                continue
            key = str(path)
            sig = f"{st.st_size}:{int(mt)}"
            if not full and key in existing and (abs(existing[key][1] - mt) < 1e-3 or existing[key][0] == sig):
                continue
            changed.append((path, sig, mt))
            if limit and len(changed) >= limit:
                break
        return changed

    def mark_processed(self, docs: Iterable[ScannedDocument]) -> None:
        now = time.time()
        with sqlite3.connect(str(self.manifest_db)) as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO file_manifest(path, sha256, mtime, processed_at) VALUES (?, ?, ?, ?)",
                [(str(d.path), d.sha256, d.mtime, now) for d in docs],
            )
            conn.commit()

    def extract_text(self, path: Path) -> str:
        ext = path.suffix.lower()
        try:
            if ext in (".md", ".txt"):
                return path.read_text(encoding="utf-8", errors="ignore")[:120000]
            if ext == ".html":
                raw_html = path.read_text(encoding="utf-8", errors="ignore")
                try:
                    import trafilatura

                    extracted = trafilatura.extract(raw_html)
                    if extracted:
                        return extracted[:100000]
                except Exception:
                    pass
                import re
                no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
                return re.sub(r"<[^>]+>", " ", no_script)[:80000]
            if ext == ".pdf":
                import pymupdf

                chunks: list[str] = []
                with pymupdf.open(str(path)) as doc:
                    for page_idx in range(min(len(doc), self.pdf_max_pages)):
                        txt = doc[page_idx].get_text("text") or ""
                        if txt.strip():
                            chunks.append(txt)
                return "\n".join(chunks)[:100000]
            if ext == ".docx":
                import docx

                d = docx.Document(str(path))
                parts = [p.text for p in d.paragraphs if p.text.strip()]
                for tbl in d.tables[:15]:
                    for row in tbl.rows[:40]:
                        parts.append(" ".join(c.text.strip() for c in row.cells if c.text.strip()))
                return "\n".join(parts)[:100000]
        except Exception as exc:
            logger.debug("Text extract skipped for %s: %s", path, exc)
        return ""

    def scan_changed_docs(
        self,
        full: bool = False,
        max_files: int = 250,
        override_roots: Iterable[str | Path] | None = None,
    ) -> tuple[list[ScannedDocument], dict[str, int]]:
        all_files, stats = self.discover_files(override_roots=override_roots)
        changed = self.filter_changed(all_files, full=full, limit=max_files * 2)
        stats["total_matched"] = len(all_files)
        stats["changed_count"] = len(changed)
        docs: list[ScannedDocument] = []
        for path, sig, mt in changed[:max_files]:
            txt = self.extract_text(path)
            if len(txt.strip()) >= 80:
                docs.append(ScannedDocument(path=path, sha256=sig, mtime=mt, ext=path.suffix.lower(), text=txt))
        stats["extracted_docs"] = len(docs)
        return docs, stats
