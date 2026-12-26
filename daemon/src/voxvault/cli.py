from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

from .config import expand_path, load_config
from .diarizer import SpeakerDiarizer
from .lexicon.extractor_router import LexiconExtractorRouter
from .lexicon.merger import LexiconStore
from .lexicon.prefilter import extract_candidates
from .lexicon.scanner import CorpusScanner
from .md_writer import AtomicMarkdownWriter
from .wal_store import SessionWALStore

PLIST_LABEL = "com.voxvault.daemon"


def _base_url() -> str:
    cfg = load_config()
    return f"http://{cfg.get('server', 'host', default='127.0.0.1')}:{cfg.get('server', 'port', default=18765)}"


def _is_alive(base: str) -> bool:
    try:
        with httpx.Client(timeout=0.4, trust_env=False) as c:
            return c.get(f"{base}/v1/health").status_code == 200
    except Exception:
        return False


def cmd_up(_args: argparse.Namespace) -> int:
    base = _base_url()
    if _is_alive(base):
        print("VoxVault 已在线:", base)
        return 0
    uid = os.getuid()
    res = subprocess.run(["/bin/launchctl", "kickstart", f"gui/{uid}/{PLIST_LABEL}"], capture_output=True, text=True)
    if res.returncode != 0:
        plist = Path.home() / "Library" / "LaunchAgents" / f"{PLIST_LABEL}.plist"
        if plist.exists():
            subprocess.run(["/bin/launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True)
            subprocess.run(["/bin/launchctl", "kickstart", f"gui/{uid}/{PLIST_LABEL}"], capture_output=True)
    for _ in range(40):
        if _is_alive(base):
            print("VoxVault 已按需唤醒:", base)
            return 0
        time.sleep(0.15)
    print("唤醒超时，请检查 ~/.voxvault/logs/daemon.stderr.log", file=sys.stderr)
    return 1


def cmd_down(_args: argparse.Namespace) -> int:
    base = _base_url()
    if not _is_alive(base):
        print("VoxVault 当前已处于休眠态 (0 MB)")
        return 0
    with httpx.Client(timeout=2.0, trust_env=False) as c:
        r = c.post(f"{base}/v1/system/shutdown")
        if r.status_code == 409:
            print("拒绝关闭：当前正在录音中，请先在 Obsidian 双按 ⌘⌥⇧S 停录。", file=sys.stderr)
            return 2
        print("VoxVault 正在优雅退场，即将归零 0 MB。")
        return 0


def cmd_status(_args: argparse.Namespace) -> int:
    base = _base_url()
    if not _is_alive(base):
        print(json.dumps({"state": "DORMANT", "memory_mb": 0, "message": "引擎休眠中，零后台进程"}, ensure_ascii=False, indent=2))
        return 0
    with httpx.Client(timeout=2.0, trust_env=False) as c:
        print(json.dumps(c.get(f"{base}/v1/health").json(), ensure_ascii=False, indent=2))
    return 0


def cmd_enroll_me(args: argparse.Namespace) -> int:
    import sounddevice as sd

    cfg = load_config()
    sr = int(cfg.get("audio", "sample_rate", default=16000))
    sec = max(5, min(20, int(args.seconds)))
    print(f"🎙 请自然朗读任意一段文字，开始录制 {sec} 秒个人声纹锚点...")
    audio = sd.rec(int(sec * sr), samplerate=sr, channels=1, dtype="float32")
    sd.wait()
    diar = SpeakerDiarizer(
        enabled=True,
        model_path=expand_path(cfg.get("diarization", "model_path")),
        my_voiceprint_path=expand_path(cfg.get("diarization", "my_voiceprint_path")),
        sample_rate=sr,
    )
    out_path = diar.enroll_personal_voiceprint(audio[:, 0])
    print(f"✅ 个人声纹锚点已保存至：{out_path}")
    return 0


def cmd_recover(args: argparse.Namespace) -> int:
    cfg = load_config()
    sessions = sorted(cfg.sessions_dir.glob("vv_*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not sessions:
        print("未找到任何历史会话 WAL 目录。")
        return 1
    target_dir = sessions[0] if args.latest else (cfg.sessions_dir / args.session_id)
    wal = SessionWALStore(target_dir, archive_flac=False)
    meta = wal.get_meta()
    md_path = expand_path(args.output or meta.get("target_md_path", str(target_dir / "recovered.md")))
    writer = AtomicMarkdownWriter(md_path, wal, onedrive_safe=True)
    writer.flush_now(final=True)
    wal.close()
    print(f"✅ 已从 {target_dir / 'wal.sqlite'} 100% 恢复重建：{md_path}")
    return 0


def cmd_glossary(args: argparse.Namespace) -> int:
    cfg = load_config()
    scanner = CorpusScanner(
        manifest_db=cfg.manifest_db_path,
        corpus_roots=cfg.get("lexicon_forge", "corpus_roots", default=[]),
        include_extensions=cfg.get("lexicon_forge", "include_extensions", default=[".md", ".pdf", ".docx", ".html", ".txt"]),
        exclude_dirs=cfg.get("lexicon_forge", "exclude_dirs", default=[]),
        pdf_max_pages=int(cfg.get("lexicon_forge", "pdf_max_pages_per_file", default=15)),
    )
    if args.action == "dry-run":
        files, stats = scanner.discover_files()
        changed = scanner.filter_changed(files, full=args.full)
        print(
            json.dumps(
                {
                    "total_matched_docs": len(files),
                    "changed_docs": len(changed),
                    "firewall_stats": stats,
                    "sample_newest_10": [str(p.name) for p in files[:10]],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    docs, stats = scanner.scan_changed_docs(
        full=(args.scope == "full"),
        max_files=int(cfg.get("lexicon_forge", "max_files_per_refresh", default=250)),
    )
    if not docs:
        print("无新增文档，词库已是最新。")
        return 0
    pool = extract_candidates(docs)
    local_ref = None
    chosen = args.provider or str(cfg.get("lexicon_forge", "default_provider", default="local_8b"))
    if chosen == "local_8b":
        from .local_refiner import LocalRefinerEngine
        local_ref = LocalRefinerEngine(model_id=str(cfg.get("local_refiner", "model", default="mlx-community/Qwen3-8B-4bit")))
    router = LexiconExtractorRouter(cfg, local_refiner=local_ref)
    extracted, provider_used = router.extract(pool, provider=chosen)
    if local_ref is not None:
        local_ref.unload()
    store = LexiconStore(cfg)
    summary = store.merge_new_extraction(
        extracted,
        provider_used=provider_used,
        scan_stats=stats,
        full_rebuild=(args.scope == "full"),
    )
    scanner.mark_processed(docs)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="voxvault", description="VoxVault v3.1 CLI (Apple Silicon Local ASR for Obsidian)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("up", help="按需唤醒独立后台引擎").set_defaults(func=cmd_up)
    sub.add_parser("down", help="空闲态立即退出归零 0 MB").set_defaults(func=cmd_down)
    sub.add_parser("status", help="查看实时状态").set_defaults(func=cmd_status)

    p_enr = sub.add_parser("enroll-me", help="录制 10 秒个人声纹锚点")
    p_enr.add_argument("--seconds", type=int, default=10)
    p_enr.set_defaults(func=cmd_enroll_me)

    p_rec = sub.add_parser("recover", help="从 WAL 恢复重建 Markdown")
    p_rec.add_argument("--latest", action="store_true")
    p_rec.add_argument("--session-id", default="")
    p_rec.add_argument("--output", default="")
    p_rec.set_defaults(func=cmd_recover)

    p_gl = sub.add_parser("glossary", help="自适应专业词库维护")
    p_gl.add_argument("action", choices=["dry-run", "refresh"])
    p_gl.add_argument("--scope", choices=["incremental", "full"], default="incremental")
    p_gl.add_argument("--provider", default=None)
    p_gl.add_argument("--full", action="store_true")
    p_gl.add_argument("--notify-daemon", action="store_true")
    p_gl.set_defaults(func=cmd_glossary)

    args = parser.parse_args()
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
