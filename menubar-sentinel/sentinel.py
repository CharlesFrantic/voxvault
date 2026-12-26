#!/usr/bin/env python3
"""VoxVault macOS MenuBar Sentinel — lives & exits automatically with the Daemon (0 MB when idle)."""

from __future__ import annotations

import argparse
import threading
import time

import httpx
import rumps


class VoxVaultSentinelApp(rumps.App):
    def __init__(self, port: int = 18765) -> None:
        super().__init__("🎙 VoxVault", quit_button=None)
        self.base = f"http://127.0.0.1:{port}"
        self.menu = [
            rumps.MenuItem("状态：待命中", callback=None),
            None,
            rumps.MenuItem("⏸ 暂停 / 恢复录音", callback=self._on_pause),
            rumps.MenuItem("🔖 插入重点标记", callback=self._on_mark),
            rumps.MenuItem("⏹ 停止并封版（防误触二次确认）", callback=self._on_stop),
            None,
            rumps.MenuItem("📚 立即增量刷新专业词库", callback=self._on_refresh_glossary),
            rumps.MenuItem("⚪ 彻底休眠归零 (0 MB)", callback=self._on_shutdown),
        ]
        self._last_mic = 0.0
        self._alert_text = ""
        self._stop_confirm_until = 0.0
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=2.0, trust_env=False)

    def _meter_glyph(self, rms: float) -> str:
        if rms < 0.002:
            return "▁"
        if rms < 0.01:
            return "▃"
        if rms < 0.03:
            return "▅"
        return "▇"

    def _poll_loop(self) -> None:
        fails = 0
        while True:
            try:
                with self._client() as c:
                    data = c.get(f"{self.base}/v1/health").json()
                fails = 0
                st = data.get("state", "IDLE")
                sess = data.get("session")
                if st in ("RECORDING", "STOP_ARMED") and sess:
                    el = int(sess.get("elapsed_sec", 0))
                    mm, ss = divmod(el, 60)
                    spks = sess.get("speakers_count", 1)
                    chars = sess.get("total_chars", 0)
                    fp = sess.get("fast_path_pct", 0)
                    prefix = "⏳ 再按确认停" if st == "STOP_ARMED" else "🔴"
                    self.title = f"{prefix} {mm:02d}:{ss:02d} · {spks}人 · {chars}字"
                    self.menu["状态：待命中"].title = f"状态：录制中 | 快通道 {fp}% | 词库 {data.get('glossary_total_terms', 0)} 词"
                elif st == "PAUSED" and sess:
                    self.title = "⏸ 已暂停"
                    self.menu["状态：待命中"].title = f"状态：已暂停 ({sess.get('note_title', '')})"
                elif st == "FINALIZING":
                    self.title = "🔄 校准封版中…"
                else:
                    rem = max(0, int((data.get("idle_auto_shutdown_sec", 900) - data.get("idle_seconds", 0)) / 60))
                    self.title = "🎙 VoxVault"
                    self.menu["状态：待命中"].title = f"状态：待命（{rem}m 后自动归零 0 MB）"
            except Exception:
                fails += 1
                if fails >= 4:
                    # Daemon exited cleanly -> Sentinel exits with it so menubar stays clean
                    rumps.quit_application()
                    return
            time.sleep(1.0)

    def _on_pause(self, _sender: object) -> None:
        try:
            with self._client() as c:
                c.post(f"{self.base}/v1/session/pause", json={})
        except Exception:
            pass

    def _on_mark(self, _sender: object) -> None:
        try:
            with self._client() as c:
                c.post(f"{self.base}/v1/session/mark", json={"label": "菜单栏标记"})
        except Exception:
            pass

    def _on_stop(self, _sender: object) -> None:
        now = time.monotonic()
        confirm = now <= self._stop_confirm_until
        if not confirm:
            self._stop_confirm_until = now + 3.5
            rumps.notification("VoxVault 防误触确认", "", "请在 3 秒内再次点击『停止并封版』确认结束录音")
        else:
            self._stop_confirm_until = 0.0
        try:
            with self._client() as c:
                c.post(f"{self.base}/v1/session/stop", json={"confirm": confirm})
        except Exception:
            pass

    def _on_refresh_glossary(self, _sender: object) -> None:
        def _bg() -> None:
            try:
                with httpx.Client(timeout=120.0, trust_env=False) as c:
                    res = c.post(f"{self.base}/v1/glossary/refresh", json={"scope": "incremental"}).json()
                rumps.notification(
                    "VoxVault 词库刷新完成",
                    "",
                    f"当前词库共 {res.get('total_terms', 0)} 词（新增 +{res.get('added_terms_count', 0)}）",
                )
            except Exception as exc:
                rumps.notification("VoxVault 词库刷新失败", "", str(exc))

        threading.Thread(target=_bg, daemon=True).start()

    def _on_shutdown(self, _sender: object) -> None:
        try:
            with self._client() as c:
                r = c.post(f"{self.base}/v1/system/shutdown")
                if r.status_code == 409:
                    rumps.notification("VoxVault", "禁止关闭", "当前正在录音，请先停止录音再休眠")
        except Exception:
            rumps.quit_application()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18765)
    args = ap.parse_args()
    VoxVaultSentinelApp(port=args.port).run()
