#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V-009 社交媒體上傳工具（繁體中文註釋）

支援：
- YouTube Data API v3：使用環境變數 YOUTUBE_ACCESS_TOKEN（OAuth，需 youtube.upload scope）上傳影片與封面。
- 通用 Webhook：把發布包 POST 到指定 URL（可接 n8n／Make／自建自動化）。
- 抖音／小紅書／視頻號／B站／Facebook／TikTok／Instagram：個人帳號多無穩定公開 API，輸出 browserTasks.json 與上傳指引，
  由 Agent 使用 Chrome DevTools MCP 在已登入瀏覽器中完成上傳（不儲存密碼／Cookie）。
- --dryRun 只驗證並列印計畫，不實際上傳。
- 網路備援（香港伺服器）：--network auto（預設）先探測直連，YouTube／Facebook 等被阻斷或連線失敗時，
  自動透過 hkProxy.py 建立香港伺服器 SSH SOCKS5 通道重試；--network hk 強制走香港、--network direct 只直連、
  --proxy 可指定自訂 proxy URL（socks5h://127.0.0.1:10808 或 http://...）。
"""

from __future__ import annotations

import argparse
import http.client
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import hkProxy

NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException)


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (LookupError, OSError):
                pass


class NetworkUnavailable(RuntimeError):
    """直連或代理連線失敗（非 HTTP 伺服器回應錯誤），可觸發香港代理重試。"""


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.URLError):
        return f"URLError: {exc.reason}"
    return f"{type(exc).__name__}: {exc}"


def open_url(opener: urllib.request.OpenerDirector, request: urllib.request.Request, timeout: int):
    """送出請求；HTTP 伺服器回應（含 4xx/5xx）交給呼叫端處理，連線層失敗一律轉成 NetworkUnavailable。"""
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError:
        raise
    except NETWORK_ERRORS as exc:
        raise NetworkUnavailable(describe_error(exc)) from exc


def http_json(url: str, method: str = "GET", payload: Any = None, headers: dict[str, str] | None = None,
              timeout: int = 120, opener: urllib.request.OpenerDirector | None = None) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    if payload is not None and "Content-Type" not in (headers or {}):
        request.add_header("Content-Type", "application/json")
    active_opener = opener or urllib.request.build_opener()
    try:
        with open_url(active_opener, request, timeout) as response:
            text = response.read().decode("utf-8", errors="replace")
            try:
                return response.status, json.loads(text) if text else {}
            except json.JSONDecodeError:
                return response.status, text
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body


class NetworkRouter:
    """決定直連或香港代理，並在連線失敗時自動切換重試。"""

    def __init__(self, args: argparse.Namespace) -> None:
        self.mode = getattr(args, "network", "auto") or "auto"
        self.explicit_proxy = (getattr(args, "proxy", "") or "").strip()
        self.events: list[dict[str, Any]] = []

    def _resolve(self, kind: str) -> tuple[str, str | None, urllib.request.OpenerDirector]:
        if kind == "direct":
            return "direct", None, urllib.request.build_opener()
        if kind == "hk":
            proxy_url = hkProxy.ensure_tunnel()
            print(f"[net] 使用香港伺服器代理：{proxy_url}")
            return "hk", proxy_url, hkProxy.build_opener_for_proxy(proxy_url)
        if kind == "proxy":
            print(f"[net] 使用自訂代理：{self.explicit_proxy}")
            return "customProxy", self.explicit_proxy, hkProxy.build_opener_for_proxy(self.explicit_proxy)
        raise ValueError(f"未知網路模式：{kind}")

    def run(self, label: str, probe_url: str, upload_fn: Callable[[urllib.request.OpenerDirector], dict[str, Any]]) -> dict[str, Any]:
        attempts: list[str]
        last_error: str = ""
        if self.explicit_proxy:
            attempts = ["proxy"]
        elif self.mode == "direct":
            attempts = ["direct"]
        elif self.mode == "hk":
            attempts = ["hk"]
        else:
            probes: list[dict[str, Any]] = []
            for url in [probe_url]:
                result = hkProxy.probe_url(url, None, timeout=6.0)
                probes.append(result)
            direct_ok = all(r["ok"] for r in probes)
            first = probes[0] if probes else {"url": probe_url, "ok": True, "status": None, "error": None}
            if direct_ok:
                print(f"[net] {label} 直連正常（{first['url']} → HTTP {first['status']}）")
                attempts = ["direct", "hk"]
            else:
                last_error = f"直連探測失敗（{first['url']} → {first['error']}）"
                print(f"[net] {label} {last_error}，改走香港伺服器")
                attempts = ["hk"]
        for index, kind in enumerate(attempts):
            began = time.time()
            try:
                route, proxy_url, opener = self._resolve(kind)
                result = upload_fn(opener)
                event = {
                    "label": label, "route": route, "proxy": proxy_url,
                    "fallbackReason": last_error or None, "elapsedMs": int((time.time() - began) * 1000),
                }
                self.events.append(event)
                result["network"] = {"route": route, "proxy": proxy_url, "fallbackReason": event["fallbackReason"]}
                print(f"[net] {label} 完成（route={route}，{event['elapsedMs']} ms）")
                return result
            except NetworkUnavailable as exc:
                last_error = str(exc)
                print(f"[net] {label} 經 {kind} 連線失敗：{last_error}")
                if index == len(attempts) - 1:
                    break
        raise RuntimeError(f"{label} 網路連線失敗，直連與香港代理皆不可用：{last_error}")


def upload_youtube(package: dict[str, Any], manifest: dict[str, Any], args: argparse.Namespace,
                   opener: urllib.request.OpenerDirector | None = None) -> dict[str, Any]:
    active_opener = opener or urllib.request.build_opener()
    video_path = Path(package["videoPath"])
    if not video_path.exists():
        raise RuntimeError(f"找不到影片：{video_path}")
    plan = {
        "platform": "youtube",
        "videoPath": str(video_path),
        "title": package["title"],
        "description": package["description"],
        "tags": package["tags"],
        "privacyStatus": args.privacyStatus,
        "categoryId": args.categoryId,
    }
    if args.dryRun:
        print("[dryRun] YouTube Data API 上傳計畫：")
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return {"platform": "youtube", "status": "dryRun", "plan": plan}
    token = os.environ.get("YOUTUBE_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("缺少 YOUTUBE_ACCESS_TOKEN；請設定具 youtube.upload scope 的 OAuth access token，或使用 --dryRun／瀏覽器上傳")
    headers = {"Authorization": f"Bearer {token}"}
    metadata = {
        "snippet": {
            "title": package["title"],
            "description": package["description"],
            "tags": package["tags"],
            "categoryId": args.categoryId,
        },
        "status": {
            "privacyStatus": args.privacyStatus,
            "selfDeclaredMadeForKids": False,
        },
    }
    size = video_path.stat().st_size
    init_url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
    request = urllib.request.Request(
        init_url,
        data=json.dumps(metadata).encode("utf-8"),
        method="POST",
        headers={
            **headers,
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        },
    )
    try:
        with open_url(active_opener, request, 120) as response:
            location = response.headers.get("Location")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube 初始化上傳失敗：HTTP {exc.code} {exc.read().decode('utf-8', errors='replace')[:800]}")
    if not location:
        raise RuntimeError("YouTube 未回傳 resumable upload Location")
    with open(video_path, "rb") as handle:
        video_bytes = handle.read()
    upload_request = urllib.request.Request(
        location,
        data=video_bytes,
        method="PUT",
        headers={**headers, "Content-Type": "video/mp4", "Content-Length": str(len(video_bytes))},
    )
    try:
        with open_url(active_opener, upload_request, 600) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube 上傳失敗：HTTP {exc.code} {exc.read().decode('utf-8', errors='replace')[:800]}")
    video_id = result.get("id")
    thumbnail_status = "skipped"
    cover = package.get("coverPath")
    if video_id and cover and Path(cover).exists():
        cover_path = Path(cover)
        thumb_url = f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}&uploadType=media"
        mime = mimetypes.guess_type(cover_path.name)[0] or "image/jpeg"
        thumb_request = urllib.request.Request(
            thumb_url,
            data=cover_path.read_bytes(),
            method="POST",
            headers={**headers, "Content-Type": mime},
        )
        try:
            with open_url(active_opener, thumb_request, 120):
                thumbnail_status = "uploaded"
        except Exception as exc:
            thumbnail_status = f"failed: {exc}"
    return {
        "platform": "youtube",
        "status": "uploaded",
        "videoId": video_id,
        "url": f"https://youtu.be/{video_id}" if video_id else None,
        "thumbnail": thumbnail_status,
        "privacyStatus": args.privacyStatus,
        "raw": result,
    }


def post_webhook(package: dict[str, Any], manifest: dict[str, Any], args: argparse.Namespace,
                 opener: urllib.request.OpenerDirector | None = None) -> dict[str, Any]:
    url = args.webhookUrl or os.environ.get("T009_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("使用 webhook 需要 --webhookUrl 或環境變數 T009_WEBHOOK_URL")
    payload = {"manifest": manifest, "package": package, "dryRun": args.dryRun}
    if args.dryRun:
        print("[dryRun] Webhook POST：", url)
        print(json.dumps(payload, ensure_ascii=False, indent=2)[:1500])
        return {"platform": "webhook", "status": "dryRun", "url": url}
    status, body = http_json(url, method="POST", payload=payload, timeout=180, opener=opener)
    if status >= 400:
        raise RuntimeError(f"Webhook 失敗：HTTP {status} {str(body)[:500]}")
    return {"platform": "webhook", "status": "posted", "httpStatus": status, "response": body}


def build_browser_task(package: dict[str, Any], manifest: dict[str, Any], proxy_hint: str | None = None) -> dict[str, Any]:
    requires_vpn = bool(package.get("requiresVpn"))
    task: dict[str, Any] = {
        "platform": package["platform"],
        "platformName": package["platformName"],
        "uploadUrl": package["uploadUrl"],
        "videoPath": package["videoPath"],
        "coverPath": package.get("coverPath"),
        "title": package["title"],
        "description": package["description"],
        "tags": package["tags"],
        "hashtags": package.get("hashtags", ""),
        "warnings": package.get("warnings", []),
        "requiresVpn": requires_vpn,
        "steps": [
            "使用 Chrome DevTools MCP 開啟 uploadUrl。",
            "若尚未登入，請使用者手動完成登入／掃碼／驗證碼；不要要求使用者提供密碼或 Cookie。",
            "使用瀏覽器上傳工具選擇 videoPath；等待上傳完成。",
            "填入 title、description／hashtags；若平台支援，設定 coverPath 為封面。",
            "檢查 AI 生成／商業合作／廣告標示與平台規範。",
            "發佈並記錄貼文 URL／截圖。",
        ],
    }
    if requires_vpn:
        task["networkHint"] = {
            "requiresVpn": True,
            "note": "此平台在本地網路可能被阻斷；若開頁或上傳失敗，先執行 hkProxy.py start，並讓 Chrome 經香港代理開啟。",
            "proxyUrl": proxy_hint or "socks5://127.0.0.1:10808",
            "chromeArgs": [f"--proxy-server={proxy_hint or 'socks5://127.0.0.1:10808'}"],
        }
    return task


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="V-009 社交媒體上傳：YouTube API／Webhook／瀏覽器任務產生；支援香港伺服器網路備援。")
    parser.add_argument("--manifest", type=Path, required=True, help="publishManifest.json 路徑")
    parser.add_argument("--platform", default="all", help="平台列表（逗號分隔）或 all")
    parser.add_argument("--dryRun", action="store_true", help="只列印計畫與瀏覽器任務，不實際上傳")
    parser.add_argument("--privacyStatus", default="private", choices=["private", "unlisted", "public"], help="YouTube 隱私狀態（預設 private）")
    parser.add_argument("--categoryId", default="22", help="YouTube 分類 ID（預設 22 People & Blogs）")
    parser.add_argument("--webhookUrl", default="", help="通用 Webhook URL")
    parser.add_argument("--network", default=os.environ.get("T009_NETWORK", "auto"), choices=["auto", "direct", "hk"],
                        help="網路路線：auto（預設，直連失敗自動改用香港伺服器）、hk（強制香港代理）、direct（只直連）")
    parser.add_argument("--proxy", default=os.environ.get("T009_PROXY", ""), help="自訂 proxy URL（socks5h://127.0.0.1:10808 或 http://host:port）；設定後優先使用")
    args = parser.parse_args()

    manifest_path = args.manifest.resolve()
    if not manifest_path.exists():
        raise RuntimeError(f"找不到 publishManifest.json：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    packages = manifest.get("platforms") or []
    if not packages:
        raise RuntimeError("publishManifest.json 沒有平台發布包")
    selected = [p["platform"] for p in packages] if args.platform == "all" else [p.strip() for p in args.platform.split(",") if p.strip()]
    results: list[dict[str, Any]] = []
    browser_tasks: list[dict[str, Any]] = []
    out_dir = manifest_path.parent
    router = NetworkRouter(args)
    proxy_hint = f"socks5://127.0.0.1:{hkProxy.load_config()['localPort']}"

    for platform in selected:
        package = next((p for p in packages if p["platform"] == platform), None)
        if not package:
            print(f"[warn] 發布包沒有平台 {platform}，略過")
            continue
        if platform == "youtube":
            if args.dryRun:
                result = upload_youtube(package, manifest, args)
            else:
                result = router.run(
                    "YouTube Data API",
                    "https://www.youtube.com/generate_204",
                    lambda opener: upload_youtube(package, manifest, args, opener),
                )
            results.append(result)
        elif platform == "webhook":
            if args.dryRun:
                result = post_webhook(package, manifest, args)
            else:
                probe_url = args.webhookUrl or os.environ.get("T009_WEBHOOK_URL", "").strip()
                if args.network == "auto" and probe_url:
                    result = router.run("Webhook", probe_url, lambda opener: post_webhook(package, manifest, args, opener))
                elif args.network == "hk" or args.proxy:
                    result = router.run("Webhook", probe_url, lambda opener: post_webhook(package, manifest, args, opener))
                else:
                    result = post_webhook(package, manifest, args)
            results.append(result)
        else:
            task = build_browser_task(package, manifest, proxy_hint)
            browser_tasks.append(task)
            results.append({
                "platform": platform, "status": "browserTask", "uploadUrl": package["uploadUrl"],
                "requiresVpn": bool(package.get("requiresVpn")),
                "proxyHint": task.get("networkHint", {}).get("proxyUrl"),
                "dryRun": args.dryRun,
            })
            print(f"[browser] {package['platformName']}：已產生瀏覽器上傳任務（{package['uploadUrl']}）")
            if task.get("requiresVpn"):
                print(f"[net] {package['platformName']} 在本地網路可能被阻斷：需要時先執行 hkProxy.py start，Chrome 加 --proxy-server={proxy_hint}")
            if args.dryRun:
                print(json.dumps(task, ensure_ascii=False, indent=2))

    if browser_tasks:
        (out_dir / "browserTasks.json").write_text(json.dumps({"createdAt": datetime.now().isoformat(timespec="seconds"), "tasks": browser_tasks}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[V-009] 瀏覽器任務：{out_dir / 'browserTasks.json'}")
    (out_dir / "uploadResults.json").write_text(json.dumps({
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "dryRun": args.dryRun,
        "networkMode": args.network,
        "networkEvents": router.events,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[V-009] 上傳結果：{out_dir / 'uploadResults.json'}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)