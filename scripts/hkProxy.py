#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T-009 香港伺服器網路備援工具（繁體中文註釋）

用途：
- 當 YouTube／Facebook／Instagram／TikTok／Google 等海外平台在本地網路被阻斷或連線失敗時，
  透過已設定的香港伺服器（SSH）建立本機 SOCKS5 通道（ssh -D，只監聽 127.0.0.1），
  讓 T-009 的上傳腳本與瀏覽器改走香港伺服器出網。
- 同時提供純標準庫 SOCKS5 opener 給 uploadSocial.py 使用，無須額外套件。

設定（優先序由高到低）：
1. 環境變數：T009_HK_HOST、T009_HK_PORT、T009_HK_USER、T009_HK_KEY、T009_HK_LOCAL_PORT
2. <repo>/data/hkProxy.json
3. 內建預設值（43.161.227.73 / ubuntu / 22 / ~/.ssh/config 的 IdentityFile / 10808）

子命令：
  status        顯示通道狀態（JSON）
  start         啟動 SSH SOCKS5 通道（已在執行且健康則重用）
  ensure        確保通道可用並印出 proxy URL
  stop          關閉通道
  test          測試直連與經香港代理的連線結果
  exec -- <cmd...>  以代理環境變數執行指定命令
  print-config  顯示目前解析到的設定（不含私鑰內容）
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

def _find_repo_dir() -> Path:
    """往上尋找包含 server/ 與 data/ 的專案根目錄（支援 skills/videoSkills 巢狀位置）。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "server").is_dir() and (parent / "data").is_dir():
            return parent
    return here.parents[2]


REPO_DIR = _find_repo_dir()
DATA_DIR = REPO_DIR / "data"
CONFIG_FILE = DATA_DIR / "hkProxy.json"
STATE_FILE = DATA_DIR / "hkProxyState.json"
SSH_LOG_FILE = DATA_DIR / "hkProxySsh.log"
DEFAULT_LOCAL_PORT = 10808
DEFAULT_TEST_URLS = [
    "https://www.google.com/generate_204",
    "https://www.youtube.com/",
    "https://www.facebook.com/",
]


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (LookupError, OSError):
                pass


# ---------------------------------------------------------------------------
# 設定解析
# ---------------------------------------------------------------------------

def _ssh_config_lookup(host: str) -> dict[str, str]:
    """從 ~/.ssh/config 讀取指定 Host 的 User／Port／IdentityFile（簡易解析）。"""
    ssh_dir = Path.home() / ".ssh"
    config_path = ssh_dir / "config"
    if not ssh_dir.is_dir():
        home_alt = os.environ.get("USERPROFILE")
        if home_alt:
            alt = Path(home_alt) / ".ssh"
            if alt.is_dir():
                ssh_dir = alt
                config_path = ssh_dir / "config"
    result: dict[str, str] = {}
    if not config_path.exists():
        return result
    current: dict[str, str] = {}
    sections: list[dict[str, str]] = []
    try:
        for raw in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) < 2:
                continue
            key, value = parts[0].lower(), parts[1].strip()
            if key == "host":
                current = {"host": value}
                sections.append(current)
            elif current is not None:
                current[key] = value
    except OSError:
        return result
    for section in sections:
        patterns = section.get("host", "").split()
        if host in patterns or "*" in patterns:
            for key in ("user", "port", "identityfile"):
                if key in section and key not in result:
                    result[key] = section[key]
    return result


def load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {}
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                cfg = raw
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] 讀取 {CONFIG_FILE} 失敗，改用預設設定：{exc}", file=sys.stderr)
    host = str(os.environ.get("T009_HK_HOST") or cfg.get("host") or "43.161.227.73").strip()
    ssh_cfg = _ssh_config_lookup(host)
    user = str(os.environ.get("T009_HK_USER") or cfg.get("user") or ssh_cfg.get("user") or "ubuntu").strip()
    port = int(os.environ.get("T009_HK_PORT") or cfg.get("port") or ssh_cfg.get("port") or 22)
    local_port = int(os.environ.get("T009_HK_LOCAL_PORT") or cfg.get("localPort") or DEFAULT_LOCAL_PORT)
    key_raw = os.environ.get("T009_HK_KEY") or cfg.get("identityFile") or ssh_cfg.get("identityfile") or ""
    key_path = Path(os.path.expandvars(os.path.expanduser(str(key_raw)))).resolve() if str(key_raw).strip() else None
    test_urls = cfg.get("testUrls") if isinstance(cfg.get("testUrls"), list) and cfg.get("testUrls") else list(DEFAULT_TEST_URLS)
    return {
        "host": host,
        "user": user,
        "port": port,
        "identityFile": str(key_path) if key_path else None,
        "identityFileExists": bool(key_path and key_path.exists()),
        "localPort": local_port,
        "proxyUrl": f"socks5h://127.0.0.1:{local_port}",
        "sshTarget": f"{user}@{host}",
        "testUrls": [str(u) for u in test_urls],
    }


# ---------------------------------------------------------------------------
# SOCKS5 與 HTTP opener（純標準庫）
# ---------------------------------------------------------------------------

def _recv_exact(sock: socket.socket, size: int) -> bytes:
    buf = b""
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise OSError("SOCKS5 代理連線意外中斷")
        buf += chunk
    return buf


def socks5_connect(proxy_host: str, proxy_port: int, dest_host: str, dest_port: int, timeout: float = 20.0) -> socket.socket:
    """建立經 SOCKS5（遠端 DNS，socks5h）到 dest_host:dest_port 的 TCP 連線。"""
    sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(b"\x05\x01\x00")
        greeting = _recv_exact(sock, 2)
        if greeting[0] != 5 or greeting[1] != 0:
            raise OSError(f"SOCKS5 代理拒絕免認證連線（method={greeting[1]}）")
        host_bytes = dest_host.encode("idna")
        if len(host_bytes) > 255:
            raise OSError("目標主機名稱過長")
        request = b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + int(dest_port).to_bytes(2, "big")
        sock.sendall(request)
        head = _recv_exact(sock, 4)
        if head[0] != 5:
            raise OSError("SOCKS5 代理回應格式錯誤")
        if head[1] != 0:
            raise OSError(f"SOCKS5 代理連線失敗（reply={head[1]}）")
        atyp = head[3]
        if atyp == 1:
            _recv_exact(sock, 4 + 2)
        elif atyp == 3:
            length = _recv_exact(sock, 1)[0]
            _recv_exact(sock, length + 2)
        elif atyp == 4:
            _recv_exact(sock, 16 + 2)
        else:
            raise OSError(f"SOCKS5 代理回應未知位址類型（{atyp}）")
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


def build_opener_for_proxy(proxy_url: str | None) -> urllib.request.OpenerDirector:
    """依 proxy URL 建立 urllib opener；proxy_url 為空時使用一般（直連）opener。"""
    if not proxy_url:
        return urllib.request.build_opener()
    parsed = urllib.parse.urlsplit(proxy_url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (1080 if scheme.startswith("socks") else 8080)
    if scheme in ("socks5", "socks5h", "socks"):
        class SocksHTTPConnection(http.client.HTTPConnection):
            def connect(self) -> None:
                self.sock = socks5_connect(host, port, self.host, self.port or 80, self.timeout)

        class SocksHTTPSConnection(http.client.HTTPSConnection):
            def connect(self) -> None:
                raw = socks5_connect(host, port, self.host, self.port or 443, self.timeout)
                ctx = self._context or ssl.create_default_context()
                self.sock = ctx.wrap_socket(raw, server_hostname=self.host)

        class SocksHTTPHandler(urllib.request.HTTPHandler):
            def http_open(self, req: urllib.request.Request):
                return self.do_open(SocksHTTPConnection, req)

        class SocksHTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request):
                return self.do_open(SocksHTTPSConnection, req, context=self._context)

        return urllib.request.build_opener(SocksHTTPHandler, SocksHTTPSHandler)
    if scheme in ("http", "https"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    raise ValueError(f"不支援的 proxy 協定：{proxy_url}（可用 socks5h://127.0.0.1:10808 或 http://host:port）")


def probe_url(url: str, proxy_url: str | None = None, timeout: float = 8.0) -> dict[str, Any]:
    """探測指定 URL 是否可達；任何 HTTP 回應（含 4xx/5xx）都算網路可達。"""
    started = time.time()
    opener = build_opener_for_proxy(proxy_url)
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "T009-hkProxy/1.0"})
    try:
        with opener.open(request, timeout=timeout) as response:
            response.read(64)
            status = response.status
        return {"url": url, "ok": True, "status": status, "error": None, "elapsedMs": int((time.time() - started) * 1000)}
    except urllib.error.HTTPError as exc:
        # 5xx 常見於本地網路被劫持／阻斷時回傳的錯誤頁，視為不可達；4xx 仍代表網路可通
        if exc.code >= 500:
            return {"url": url, "ok": False, "status": exc.code, "error": f"HTTP {exc.code}（連線可能被攔截或上游不可用）", "elapsedMs": int((time.time() - started) * 1000)}
        return {"url": url, "ok": True, "status": exc.code, "error": None, "elapsedMs": int((time.time() - started) * 1000)}
    except Exception as exc:  # URLError、TimeoutError、OSError、ssl.SSLError 等
        return {"url": url, "ok": False, "status": None, "error": f"{type(exc).__name__}: {exc}", "elapsedMs": int((time.time() - started) * 1000)}


def probe_direct(url: str, timeout: float = 6.0) -> tuple[bool, str]:
    """探測直連是否可達，回傳 (是否可達, 說明)。"""
    result = probe_url(url, proxy_url=None, timeout=timeout)
    if result["ok"]:
        return True, f"HTTP {result['status']}（{result['elapsedMs']} ms）"
    return False, str(result["error"] or "未知錯誤")


# ---------------------------------------------------------------------------
# SSH SOCKS5 通道管理
# ---------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            return str(pid) in out
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _socks_ready(host: str, port: int, timeout: float = 6.0) -> bool:
    try:
        sock = socks5_connect(host, port, "www.youtube.com", 443, timeout=timeout)
        sock.close()
        return True
    except OSError:
        return False


def _read_state() -> dict[str, Any] | None:
    if not STATE_FILE.exists():
        return None
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_state(state: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def tunnel_status(check_health: bool = True) -> dict[str, Any]:
    cfg = load_config()
    state = _read_state() or {}
    pid = int(state.get("pid") or 0)
    listening = _port_open("127.0.0.1", cfg["localPort"])
    alive = _pid_alive(pid) if pid else False
    healthy = listening and (not check_health or _socks_ready("127.0.0.1", cfg["localPort"]))
    if pid and not alive and STATE_FILE.exists():
        try:
            STATE_FILE.unlink()
        except OSError:
            pass
    return {
        "running": bool(alive and listening),
        "healthy": bool(healthy),
        "pid": pid if alive else None,
        "host": cfg["host"],
        "localPort": cfg["localPort"],
        "proxyUrl": cfg["proxyUrl"],
        "stateFile": str(STATE_FILE),
        "configFile": str(CONFIG_FILE),
    }


def _kill_pid(pid: int) -> None:
    if pid <= 0:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.kill(pid, 15)
    except Exception:
        pass


def stop_tunnel() -> dict[str, Any]:
    state = _read_state() or {}
    pid = int(state.get("pid") or 0)
    if pid and _pid_alive(pid):
        _kill_pid(pid)
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.2)
    try:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
    except OSError:
        pass
    cfg = load_config()
    return {"stopped": True, "pid": pid or None, "localPort": cfg["localPort"], "portStillOpen": _port_open("127.0.0.1", cfg["localPort"])}


def start_tunnel(wait_seconds: float = 25.0) -> dict[str, Any]:
    cfg = load_config()
    current = tunnel_status()
    if current["healthy"]:
        print(f"[hkProxy] 通道已在執行（PID {current['pid']}，{cfg['proxyUrl']}）")
        return current
    if current["pid"]:
        # 狀態檔有 PID 但埠口或 SOCKS 不健康，先清掉舊程序
        _kill_pid(int(current["pid"]))
        time.sleep(0.5)
    ssh_exe = shutil.which("ssh")
    if not ssh_exe:
        raise RuntimeError("找不到 ssh 指令；Windows 請確認已安裝 OpenSSH Client")
    args = [
        ssh_exe, "-N", "-D", f"127.0.0.1:{cfg['localPort']}",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-o", "StrictHostKeyChecking=accept-new",
        "-p", str(cfg["port"]),
    ]
    if cfg["identityFile"] and cfg["identityFileExists"]:
        args.extend(["-i", cfg["identityFile"], "-o", "IdentitiesOnly=yes"])
    args.append(cfg["sshTarget"])
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_handle = open(SSH_LOG_FILE, "ab")
    log_handle.write(f"\n--- {datetime.now().isoformat(timespec='seconds')} start: {cfg['sshTarget']} :{cfg['localPort']} ---\n".encode("utf-8"))
    log_handle.flush()
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": log_handle,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **popen_kwargs)
    log_handle.close()
    deadline = time.time() + wait_seconds
    ready = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        if _port_open("127.0.0.1", cfg["localPort"]) and _socks_ready("127.0.0.1", cfg["localPort"], timeout=4.0):
            ready = True
            break
        time.sleep(0.4)
    if not ready:
        tail = ""
        try:
            tail = SSH_LOG_FILE.read_text(encoding="utf-8", errors="replace")[-800:]
        except OSError:
            pass
        if proc.poll() is None:
            _kill_pid(proc.pid)
        raise RuntimeError(f"無法建立香港伺服器 SOCKS5 通道（{cfg['sshTarget']}）。請確認 SSH 金鑰與網路。\n{tail}".strip())
    state = {
        "pid": proc.pid,
        "host": cfg["host"],
        "user": cfg["user"],
        "port": cfg["port"],
        "localPort": cfg["localPort"],
        "proxyUrl": cfg["proxyUrl"],
        "startedAt": datetime.now().isoformat(timespec="seconds"),
    }
    _write_state(state)
    print(f"[hkProxy] 已啟動香港伺服器通道：{cfg['sshTarget']} → {cfg['proxyUrl']}（PID {proc.pid}）")
    return {
        "running": True, "healthy": True, "pid": proc.pid,
        "host": cfg["host"], "localPort": cfg["localPort"], "proxyUrl": cfg["proxyUrl"],
        "stateFile": str(STATE_FILE), "configFile": str(CONFIG_FILE),
    }


def ensure_tunnel() -> str:
    """確保通道健康可用，回傳 proxy URL。"""
    status = tunnel_status()
    if status["healthy"]:
        return status["proxyUrl"]
    started = start_tunnel()
    return started["proxyUrl"]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_test(cfg: dict[str, Any]) -> int:
    status = tunnel_status()
    if not status["healthy"]:
        print("[hkProxy] 通道尚未啟動，先啟動……")
        try:
            start_tunnel()
            status = tunnel_status()
        except Exception as exc:
            print(f"[hkProxy] 啟動失敗：{exc}", file=sys.stderr)
            return 1
    proxy_url = cfg["proxyUrl"]
    all_ok = True
    print(f"{'URL':<48} {'直連':<16} {'香港代理':<16}")
    for url in cfg["testUrls"]:
        direct = probe_url(url, None, timeout=6.0)
        proxied = probe_url(url, proxy_url, timeout=10.0)
        d_txt = f"OK {direct['status']}" if direct["ok"] else "失敗"
        p_txt = f"OK {proxied['status']}" if proxied["ok"] else "失敗"
        print(f"{url:<48} {d_txt:<16} {p_txt:<16}")
        if not direct["ok"]:
            print(f"  └ 直連錯誤：{direct['error']}")
        if not proxied["ok"]:
            print(f"  └ 代理錯誤：{proxied['error']}")
            all_ok = False
    return 0 if all_ok else 1


def cmd_exec(cfg: dict[str, Any], command: list[str]) -> int:
    if not command:
        print("用法：hkProxy.py exec -- <命令...>", file=sys.stderr)
        return 2
    proxy_url = ensure_tunnel()
    env = dict(os.environ)
    env.update({
        "HTTP_PROXY": proxy_url,
        "HTTPS_PROXY": proxy_url,
        "ALL_PROXY": proxy_url,
        "http_proxy": proxy_url,
        "https_proxy": proxy_url,
        "all_proxy": proxy_url,
        "NO_PROXY": "localhost,127.0.0.1,::1",
        "no_proxy": "localhost,127.0.0.1,::1",
    })
    return subprocess.call(command, env=env)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="T-009 香港伺服器網路備援：SSH SOCKS5 通道管理與連線測試。")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="顯示通道狀態（JSON）")
    sub.add_parser("start", help="啟動 SSH SOCKS5 通道")
    sub.add_parser("ensure", help="確保通道可用並印出 proxy URL")
    sub.add_parser("stop", help="關閉通道")
    sub.add_parser("test", help="測試直連與經香港代理的連線")
    sub.add_parser("print-config", help="顯示目前設定（不含私鑰內容）")
    exec_parser = sub.add_parser("exec", help="以代理環境變數執行命令")
    exec_parser.add_argument("cmd", nargs=argparse.REMAINDER, help="-- <命令...>")
    return parser


def main() -> int:
    configure_utf8()
    parser = build_parser()
    args = parser.parse_args()
    cfg = load_config()
    cmd = args.command or "status"
    if cmd == "status":
        print(json.dumps(tunnel_status(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "start":
        print(json.dumps(start_tunnel(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "ensure":
        print(ensure_tunnel())
        return 0
    if cmd == "stop":
        print(json.dumps(stop_tunnel(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "test":
        return cmd_test(cfg)
    if cmd == "print-config":
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        return 0
    if cmd == "exec":
        command = list(args.cmd)
        if command and command[0] == "--":
            command = command[1:]
        return cmd_exec(cfg, command)
    parser.print_help()
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)