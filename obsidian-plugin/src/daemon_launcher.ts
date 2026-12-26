import { execFile, spawn } from "child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import * as http from "http";
import { Notice } from "obsidian";

export function logPlugin(msg: string): void {
  try {
    const logDir = path.join(os.homedir(), ".voxvault", "logs");
    fs.mkdirSync(logDir, { recursive: true });
    fs.appendFileSync(path.join(logDir, "plugin.log"), `${new Date().toISOString()} ${msg}\n`);
  } catch {}
}

/**
 * Uses Node's native http module directly to 127.0.0.1 so Electron/system proxy (SOCKS5/HTTP)
 * can NEVER intercept local daemon requests and cause 503 errors.
 */
export function localHttpRequest<T = any>(
  baseUrl: string,
  endpoint: string,
  method: "GET" | "POST" = "GET",
  body?: unknown,
  timeoutMs = 5000
): Promise<{ status: number; data: T }> {
  return new Promise((resolve, reject) => {
    const u = new URL(endpoint, baseUrl);
    const payload = body !== undefined ? JSON.stringify(body) : undefined;
    const req = http.request(
      {
        hostname: u.hostname,
        port: Number(u.port) || 18765,
        path: u.pathname + u.search,
        method,
        timeout: timeoutMs,
        headers: payload
          ? {
              "Content-Type": "application/json",
              "Content-Length": Buffer.byteLength(payload),
            }
          : {},
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const raw = Buffer.concat(chunks).toString("utf-8");
          let parsed: any = raw;
          try {
            parsed = raw ? JSON.parse(raw) : {};
          } catch {}
          resolve({ status: res.statusCode ?? 0, data: parsed });
        });
      }
    );
    req.on("timeout", () => {
      req.destroy(new Error("local_http_timeout"));
    });
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}

export async function isDaemonAlive(baseUrl: string): Promise<boolean> {
  try {
    const r = await localHttpRequest(baseUrl, "/v1/health", "GET", undefined, 400);
    return r.status === 200;
  } catch {
    return false;
  }
}

function runCmd(bin: string, args: string[]): Promise<number> {
  return new Promise((resolve) => {
    execFile(bin, args, (err) => resolve(err ? 1 : 0));
  });
}

/**
 * Zero-idle auto-bootstrap: wakes the detached LaunchAgent via launchctl kickstart.
 * If not yet bootstrapped after reboot, bootstraps the on-demand plist first.
 */
export async function ensureDaemonRunning(
  baseUrl: string,
  label: string,
  silent = false
): Promise<boolean> {
  if (await isDaemonAlive(baseUrl)) return true;

  const uid = process.getuid ? process.getuid() : 501;
  const notice = silent ? null : new Notice("⏳ 正在按需唤醒本机 VoxVault 语音引擎…", 0);
  logPlugin(`ensureDaemonRunning: waking via launchctl kickstart gui/${uid}/${label}`);

  const rc = await runCmd("/bin/launchctl", ["kickstart", `gui/${uid}/${label}`]);
  if (rc !== 0) {
    const plist = path.join(os.homedir(), "Library", "LaunchAgents", `${label}.plist`);
    logPlugin(`kickstart rc=${rc}, bootstrapping ${plist}`);
    await runCmd("/bin/launchctl", ["bootstrap", `gui/${uid}`, plist]);
    await runCmd("/bin/launchctl", ["kickstart", `gui/${uid}/${label}`]);
  }

  for (let i = 0; i < 20; i++) {
    if (await isDaemonAlive(baseUrl)) {
      logPlugin("Daemon awake via launchctl");
      notice?.hide();
      return true;
    }
    await new Promise((r) => setTimeout(r, 150));
  }

  // Fallback: detached direct spawn (still outlives Obsidian crash/quit!)
  try {
    const py = path.join(os.homedir(), ".voxvault", "venv", "bin", "python");
    logPlugin(`launchctl wait timeout; trying detached spawn: ${py} -m voxvault.main`);
    const child = spawn(py, ["-m", "voxvault.main"], {
      detached: true,
      stdio: "ignore",
      env: {
        ...process.env,
        VOXVAULT_CONFIG: path.join(os.homedir(), ".voxvault", "config.yaml"),
        NO_PROXY: "127.0.0.1,localhost",
        HF_ENDPOINT: "https://hf-mirror.com",
        HF_HUB_OFFLINE: "1",
        TRANSFORMERS_OFFLINE: "1",
      },
    });
    child.unref();
    for (let i = 0; i < 25; i++) {
      if (await isDaemonAlive(baseUrl)) {
        logPlugin("Daemon awake via detached spawn");
        notice?.hide();
        return true;
      }
      await new Promise((r) => setTimeout(r, 150));
    }
  } catch (err) {
    logPlugin(`detached spawn failed: ${String(err)}`);
  }

  notice?.hide();
  if (!silent) {
    new Notice("❌ 引擎唤醒超时，请检查 ~/.voxvault/logs/daemon.stderr.log", 6000);
  }
  return false;
}

export async function shutdownDaemonIfIdle(baseUrl: string): Promise<boolean> {
  try {
    const r = await localHttpRequest(baseUrl, "/v1/system/shutdown", "POST", {}, 2500);
    if (r.status === 409) {
      new Notice("🔴 正在录音中，禁止关闭引擎（请先双按 ⌘⌥⇧S 停止录制）", 4500);
      return false;
    }
    if (r.status === 200) {
      new Notice("⚪ VoxVault 引擎已彻底退场（本机内存归零 0 MB）", 3500);
      return true;
    }
  } catch {
    new Notice("⚪ VoxVault 当前已处于休眠态（0 MB）", 2500);
    return true;
  }
  return false;
}
