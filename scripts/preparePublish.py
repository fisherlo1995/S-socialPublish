#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T-009 社交媒體發布包準備工具（繁體中文註釋）

把成片、封面、標題、描述與標籤整理成各平台可用的發布包：
- 驗證影片比例／時長／大小與平台限制
- 產生各平台標題（符合字數）、描述＋Hashtag、封面副本、metadata.json
- 產生 publishManifest.json 與 publishGuide.md（含瀏覽器上傳步驟）
- 不直接上傳；實際上傳由 uploadSocial.py（YouTube API）或 Chrome DevTools 瀏覽器自動化完成。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


PLATFORMS: dict[str, dict[str, Any]] = {
    "douyin": {
        "name": "抖音", "uploadUrl": "https://creator.douyin.com/creator-micro/content/upload",
        "titleLimit": 30, "descLimit": 1000, "tagLimit": 5, "aspect": "9:16", "maxDuration": 900,
        "coverRatio": "9:16", "requiresVpn": False,
        "notes": "建議 9:16 直版；標題簡短、前 3 秒鉤子；AI 生成內容依平台規範標示。",
    },
    "xiaohongshu": {
        "name": "小紅書", "uploadUrl": "https://creator.xiaohongshu.com/publish/publish?source=official",
        "titleLimit": 20, "descLimit": 1000, "tagLimit": 8, "aspect": "3:4", "maxDuration": 900,
        "coverRatio": "3:4", "requiresVpn": False,
        "notes": "標題 ≤20 字；封面 3:4 或 9:16；避免硬廣與絕對化用語。",
    },
    "wechatChannels": {
        "name": "微信視頻號", "uploadUrl": "https://channels.weixin.qq.com/platform/post/create",
        "titleLimit": 16, "descLimit": 1000, "tagLimit": 5, "aspect": "9:16", "maxDuration": 1800,
        "coverRatio": "9:16", "requiresVpn": False,
        "notes": "標題精簡；可加話題標籤；封面直版。",
    },
    "bilibili": {
        "name": "嗶哩嗶哩", "uploadUrl": "https://member.bilibili.com/platform/upload/video/frame",
        "titleLimit": 80, "descLimit": 2000, "tagLimit": 10, "aspect": "16:9", "maxDuration": 28800,
        "coverRatio": "16:9", "requiresVpn": False,
        "notes": "標題 ≤80 字；分區與標籤需選對；封面 16:9。",
    },
    "youtube": {
        "name": "YouTube / Shorts", "uploadUrl": "https://studio.youtube.com/",
        "titleLimit": 100, "descLimit": 5000, "tagLimit": 15, "aspect": "9:16", "maxDuration": 180,
        "coverRatio": "16:9", "requiresVpn": True,
        "notes": "Shorts 建議 9:16 ≤180 秒；長片可 16:9；可透過 uploadSocial.py 使用 YouTube Data API（自動切換香港代理）。",
    },
    "facebook": {
        "name": "Facebook", "uploadUrl": "https://www.facebook.com/",
        "titleLimit": 100, "descLimit": 5000, "tagLimit": 15, "aspect": "9:16", "maxDuration": 3600,
        "coverRatio": "16:9", "requiresVpn": True,
        "notes": "Facebook Reels 9:16（≤90 秒）或長片 16:9；從首頁／粉絲專頁建立影片貼文或 Reels；商業合作依平台標示。",
    },
    "tiktok": {
        "name": "TikTok", "uploadUrl": "https://www.tiktok.com/tiktokstudio/upload",
        "titleLimit": 100, "descLimit": 2200, "tagLimit": 10, "aspect": "9:16", "maxDuration": 600,
        "coverRatio": "9:16", "requiresVpn": True,
        "notes": "直版 9:16；caption 含 hashtags；商業內容需開啟 Commercial Content 標示（如適用）。",
    },
    "instagram": {
        "name": "Instagram Reels", "uploadUrl": "https://www.instagram.com/",
        "titleLimit": 100, "descLimit": 2200, "tagLimit": 15, "aspect": "9:16", "maxDuration": 180,
        "coverRatio": "9:16", "requiresVpn": True,
        "notes": "Reels 9:16；封面需避開 UI 遮擋；商業合作依平台標示。",
    },
}


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (LookupError, OSError):
                pass


def find_project_root(candidates: list[Path | None]) -> Path | None:
    """從影片／封面路徑往上尋找輸出根目錄。

    新目錄結構：<repo>/<分支目錄>/T-00x/... → 回傳分支目錄（例如 alienScience60s），
    發布包存到 <分支目錄>/T-009/publish。
    舊目錄結構：<專案>/videos/T-00x/... → 回傳 videos 目錄，發布包存到 videos/T-009/publish。
    """
    for candidate in candidates:
        if not candidate:
            continue
        path = candidate.resolve()
        if path.is_file():
            path = path.parent
        for _ in range(10):
            # 目前目錄或父層為 T-00x 時，其父目錄即輸出根（分支目錄或 videos）
            if re.match(r"^T-\d+$", path.name, re.I):
                return path.parent
            if re.match(r"^T-\d+$", path.parent.name, re.I):
                return path.parent.parent
            # 目前目錄下含 T-00x 子目錄（例如分支目錄 alienScience60s 本身）
            try:
                if any(child.is_dir() and re.match(r"^T-\d+$", child.name, re.I) for child in path.iterdir()):
                    return path
            except OSError:
                pass
            if path.parent == path:
                break
            path = path.parent
    return None


def resolve_output_root(path: Path) -> Path:
    """--projectDir 可傳分支目錄本身；若傳到倉庫根且只有一個子目錄含 T-00x，自動下鑽。"""
    try:
        if any(child.is_dir() and re.match(r"^T-\d+$", child.name, re.I) for child in path.iterdir()):
            return path
        branches = [
            child for child in path.iterdir()
            if child.is_dir() and any(sub.is_dir() and re.match(r"^T-\d+$", sub.name, re.I) for sub in child.iterdir())
        ]
        if len(branches) == 1:
            return branches[0]
    except OSError:
        pass
    return path


def probe_video(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe 失敗：{result.stderr[-500:]}")
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError(f"找不到影片串流：{path}")
    fps_raw = video.get("avg_frame_rate") or video.get("r_frame_rate") or "24/1"
    try:
        num, den = str(fps_raw).split("/")
        fps = float(num) / float(den) if float(den) else 24.0
    except Exception:
        fps = 24.0
    duration = float(video.get("duration") or (data.get("format") or {}).get("duration") or 0.0)
    return {
        "path": str(path.resolve()),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": round(fps, 3),
        "duration": round(duration, 3),
        "sizeBytes": int((data.get("format") or {}).get("size") or path.stat().st_size),
        "sizeMb": round(path.stat().st_size / (1024 * 1024), 2),
    }


def clean_tags(value: str) -> list[str]:
    tags: list[str] = []
    for raw in re.split(r"[,，、\s]+", value or ""):
        tag = raw.strip().lstrip("#")
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def trim_text(text: str, limit: int) -> tuple[str, bool]:
    text = (text or "").strip()
    if len(text) <= limit:
        return text, False
    return text[: max(1, limit - 1)].rstrip() + "…", True


def aspect_label(width: int, height: int) -> str:
    if not width or not height:
        return "unknown"
    ratio = width / height
    if abs(ratio - 16 / 9) < 0.08:
        return "16:9"
    if abs(ratio - 9 / 16) < 0.08:
        return "9:16"
    if abs(ratio - 3 / 4) < 0.08:
        return "3:4"
    if abs(ratio - 1) < 0.05:
        return "1:1"
    return f"{width}:{height}"


def build_platform_package(platform: str, spec: dict[str, Any], base: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    title, title_trimmed = trim_text(base["title"], spec["titleLimit"])
    description, desc_trimmed = trim_text(base["description"], spec["descLimit"])
    tags = base["tags"][: spec["tagLimit"]]
    hashtags = " ".join(f"#{tag}" for tag in tags)
    caption = (description + ("\n\n" + hashtags if hashtags else "")).strip()
    warnings: list[str] = []
    if title_trimmed:
        warnings.append(f"標題超過 {spec['titleLimit']} 字，已自動截斷。")
    if desc_trimmed:
        warnings.append(f"描述超過 {spec['descLimit']} 字，已自動截斷。")
    if base["video"]["duration"] > spec["maxDuration"]:
        warnings.append(f"影片時長 {base['video']['duration']}s 超過平台建議上限 {spec['maxDuration']}s。")
    actual_aspect = aspect_label(base["video"]["width"], base["video"]["height"])
    if actual_aspect != spec["aspect"] and not (platform == "youtube" and actual_aspect == "16:9"):
        warnings.append(f"影片比例 {actual_aspect} 與平台建議 {spec['aspect']} 不同，發佈前確認裁切／上下留白。")
    platform_dir = out_dir / platform
    platform_dir.mkdir(parents=True, exist_ok=True)
    cover_target = None
    if base.get("cover") and Path(base["cover"]).exists():
        cover_target = platform_dir / f"cover{Path(base['cover']).suffix or '.jpg'}"
        shutil.copy2(base["cover"], cover_target)
    metadata = {
        "platform": platform,
        "platformName": spec["name"],
        "uploadUrl": spec["uploadUrl"],
        "videoPath": base["video"]["path"],
        "coverPath": str(cover_target) if cover_target else None,
        "title": title,
        "description": caption,
        "rawDescription": description,
        "tags": tags,
        "hashtags": hashtags,
        "requiresVpn": bool(spec.get("requiresVpn")),
        "limits": {"title": spec["titleLimit"], "description": spec["descLimit"], "tags": spec["tagLimit"], "aspect": spec["aspect"], "maxDuration": spec["maxDuration"]},
        "warnings": warnings,
        "notes": spec["notes"],
    }
    (platform_dir / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    (platform_dir / "caption.txt").write_text(caption, encoding="utf-8")
    return metadata


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="T-009 社交媒體發布包準備：驗證規格、產生各平台標題／描述／Hashtag／封面與上傳指南。")
    parser.add_argument("--video", type=Path, required=True, help="成片影片路徑")
    parser.add_argument("--cover", type=Path, help="封面圖路徑")
    parser.add_argument("--title", required=True, help="主標題")
    parser.add_argument("--description", default="", help="描述／文案")
    parser.add_argument("--tags", default="", help="標籤，逗號或空格分隔")
    parser.add_argument("--platforms", default="douyin,xiaohongshu,wechatChannels,bilibili,youtube,tiktok,instagram", help="平台列表，逗號分隔")
    parser.add_argument("--outDir", type=Path, help="發布包輸出目錄；預設若在專案內則為 <分支目錄>/T-009/publish（舊結構為 <專案>/videos/T-009/publish），否則影片同層 publish/")
    parser.add_argument("--projectDir", type=Path, help="分支／輸出根目錄（例如 E:/projects/kuFeiShaCharger/alienScience60s）；預設由影片／封面路徑自動推斷")
    args = parser.parse_args()

    video_path = args.video.resolve()
    if not video_path.exists():
        raise RuntimeError(f"找不到影片：{video_path}")
    cover = args.cover.resolve() if args.cover else None
    if cover and not cover.exists():
        raise RuntimeError(f"找不到封面：{cover}")
    project_dir = resolve_output_root(args.projectDir.resolve()) if args.projectDir else find_project_root([video_path, cover])
    if args.outDir:
        out_dir = args.outDir.resolve()
    elif project_dir:
        out_dir = project_dir / "T-009" / "publish"
    else:
        out_dir = video_path.parent / "publish"
    out_dir.mkdir(parents=True, exist_ok=True)

    video_info = probe_video(video_path)
    base = {
        "video": video_info,
        "cover": str(cover) if cover else None,
        "title": args.title.strip(),
        "description": args.description.strip(),
        "tags": clean_tags(args.tags),
    }
    requested = [p.strip() for p in args.platforms.split(",") if p.strip()]
    unknown = [p for p in requested if p not in PLATFORMS]
    if unknown:
        raise RuntimeError(f"未知平台：{unknown}；可用：{', '.join(PLATFORMS)}")
    packages = [build_platform_package(platform, PLATFORMS[platform], base, out_dir) for platform in requested]

    manifest = {
        "skill": "t9-tela-sound-cover",
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "video": video_info,
        "cover": str(cover) if cover else None,
        "title": base["title"],
        "description": base["description"],
        "tags": base["tags"],
        "outDir": str(out_dir),
        "platforms": packages,
        "complianceNotes": [
            "上傳前確認廣告法絕對化用語（第一、唯一、絕對等）已移除或具可驗證依據。",
            "商業廣告使用熱門 BGM 需取得授權；若使用平台曲庫請保留授權紀錄。",
            "依平台規範標示 AI 生成內容／商業合作／廣告；避免誤導性功效宣稱。",
            "確認肖像、品牌、商標、字體與素材授權。",
        ],
    }
    (out_dir / "publishManifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    guide_lines = [
        "# T-009 社交媒體發布指南", "",
        f"- 影片：`{video_info['path']}`（{video_info['width']}×{video_info['height']}，{video_info['duration']}s，{video_info['sizeMb']} MB）",
        f"- 封面：`{cover or '（未提供）'}`",
        f"- 主標題：{base['title']}",
        f"- 標籤：{', '.join(base['tags']) or '（無）'}", "",
        "## 平台清單", "",
        "| 平台 | 標題（已按限制） | 上傳網址 | 警告 |",
        "| --- | --- | --- | --- |",
    ]
    for pkg in packages:
        guide_lines.append(f"| {pkg['platformName']} | {pkg['title']} | {pkg['uploadUrl']} | {'；'.join(pkg['warnings']) or '無'} |")
    guide_lines.extend([
        "", "## 網路備援（香港伺服器）", "",
        "- 標記 `requiresVpn=true` 的平台（YouTube／Facebook／Instagram／TikTok）在本地網路可能被阻斷。",
        "- API 上傳（YouTube／Webhook）：`uploadSocial.py --network auto` 會先探測直連，失敗時自動經香港 SSH SOCKS5 通道（`hkProxy.py`）重試。",
        "- 瀏覽器上傳：先執行 `py -3 t9-tela-sound-cover/scripts/hkProxy.py start`，再讓 Chrome 以 `--proxy-server=\"socks5://127.0.0.1:10808\"` 啟動並開啟 uploadUrl；完成後可 `hkProxy.py stop`。",
        "- 抖音／小紅書／視頻號／B站為國內平台，請保持直連，不需要走香港代理。", "",
        "## 瀏覽器上傳流程（Chrome DevTools MCP）", "",
        "1. 先以 `uploadSocial.py --platform <平台> --dryRun` 檢查發布包與任務。",
        "2. 使用 Chrome DevTools MCP 開啟該平台 uploadUrl；若未登入，請使用者手動完成登入／掃碼／驗證碼（不可要求使用者提供密碼或 Cookie）。",
        "3. 使用瀏覽器上傳工具選擇成片檔案；等待上傳完成。",
        "4. 填入平台目錄 `metadata.json` 的標題、描述／Hashtag；設定封面（若平台支援）。",
        "5. 檢查平台規範（AI 標示、商業合作、廣告聲明、敏感詞）；確認無誤後發佈。",
        "6. 發佈後記錄貼文 URL／截圖，回報給使用者。", "",
        "## 合規提醒", "",
    ])
    for note in manifest["complianceNotes"]:
        guide_lines.append(f"- {note}")
    (out_dir / "publishGuide.md").write_text("\n".join(guide_lines), encoding="utf-8")

    print(f"[T-009] 發布包：{out_dir}")
    print(f"[T-009] 平台：{', '.join(pkg['platformName'] for pkg in packages)}")
    for pkg in packages:
        if pkg["warnings"]:
            print(f"[warn] {pkg['platformName']}：{'；'.join(pkg['warnings'])}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)
