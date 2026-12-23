#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T-009 GitHub 專案更新工具（繁體中文註釋）

預設「專案更新模式」：把提示詞所在專案（例如 E:/projects/kuFeiShaCharger）的
videos/T-007、videos/T-008、videos/T-009 同步更新到 GitHub 專案倉庫（commit + push）。
可選「交付模式」：--targetDir 指定資料夾，上傳指定影片／報告／封面／額外檔案。

支援私有倉庫，使用本機 gh／git 認證；不儲存 token。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
REPORT_EXTENSIONS = {".md", ".json", ".html", ".txt"}
# 新目錄結構：<分支目錄>/T-007、T-008、T-009；舊結構 videos/T-00X 仍支援 fallback
DEFAULT_SYNC_DIRS = ["T-007", "T-008", "T-009"]


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (LookupError, OSError):
                pass


def run_cmd(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and result.returncode != 0:
        message = (result.stderr or result.stdout or f"退出碼 {result.returncode}").strip()
        raise RuntimeError(f"命令失敗（{args[0]}）：{message[-1500:]}")
    return result


def parse_repo(spec: str) -> dict[str, Any]:
    text = spec.strip()
    if text.startswith("file://"):
        path = Path(text[7:])
        return {"kind": "local", "name": path.name or "local", "cloneUrl": text, "owner": "local", "repo": path.name or "repo", "display": text}
    local_path = Path(text)
    if local_path.exists() and (local_path / ".git").exists():
        return {"kind": "local", "name": local_path.name, "cloneUrl": str(local_path.resolve()), "owner": "local", "repo": local_path.name, "display": str(local_path)}
    # 支援 /tree/<分支>/<目錄> URL（例如 https://github.com/owner/repo/tree/main/alienScience60s）
    match = re.match(r"^https?://github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?(?:/tree/[^/\s]+(?:/[^#?]+)?)?/?$", text, re.I)
    if not match:
        match = re.match(r"^git@github\.com:([^/\s]+)/([^/\s]+?)(?:\.git)?$", text, re.I)
    if not match:
        match = re.match(r"^(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?(?:/tree/[^/\s]+(?:/[^#?]+)?)?/?$", text, re.I)
    if not match:
        match = re.match(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", text)
    if not match:
        raise RuntimeError(f"無效的 GitHub 倉庫：{spec}（可用 owner/repo 或 https://github.com/owner/repo）")
    owner, repo = match.group(1), match.group(2).replace(".git", "")
    return {
        "kind": "github", "owner": owner, "repo": repo, "name": repo,
        "cloneUrl": f"https://github.com/{owner}/{repo}.git",
        "display": f"{owner}/{repo}",
    }


def gh_authenticated() -> bool:
    result = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return result.returncode == 0


def find_project_root(candidates: list[Path | None]) -> Path | None:
    """從影片／報告路徑往上尋找輸出根目錄。

    新目錄結構：<repo>/<分支目錄>/T-00x/... → 回傳分支目錄（例如 alienScience60s）；
    舊目錄結構：<專案>/videos/T-00x/... → 回傳 videos 目錄。
    """
    for candidate in candidates:
        if not candidate:
            continue
        path = candidate.resolve()
        if path.is_file():
            path = path.parent
        for _ in range(10):
            if re.match(r"^T-\d+$", path.name, re.I):
                return path.parent
            if re.match(r"^T-\d+$", path.parent.name, re.I):
                return path.parent.parent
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


def exists_git(path: Path) -> bool:
    return (path / ".git").exists()


def current_branch(repo_dir: Path) -> str | None:
    result = run_cmd(["git", "-C", str(repo_dir), "symbolic-ref", "--short", "HEAD"], check=False)
    return result.stdout.strip() or None


def origin_matches(repo_dir: Path, repo: dict[str, Any]) -> bool:
    if repo["kind"] != "github":
        return False
    result = run_cmd(["git", "-C", str(repo_dir), "remote", "get-url", "origin"], check=False)
    url = (result.stdout or "").strip().lower().replace(".git", "")
    return f"{repo['owner']}/{repo['repo']}".lower() in url


def ensure_git_identity(repo_dir: Path) -> None:
    name = run_cmd(["git", "-C", str(repo_dir), "config", "user.name"], check=False).stdout.strip()
    email = run_cmd(["git", "-C", str(repo_dir), "config", "user.email"], check=False).stdout.strip()
    if not name:
        run_cmd(["git", "-C", str(repo_dir), "config", "user.name", "T-009 Tela Delivery"], check=True)
    if not email:
        run_cmd(["git", "-C", str(repo_dir), "config", "user.email", "t009-delivery@users.noreply.github.com"], check=True)


def ensure_repo_clone(repo: dict[str, Any], branch: str | None, clone_dir: Path | None) -> tuple[Path, str]:
    cache_root = PROJECT_ROOT / "data" / "githubUploads"
    default_dir = cache_root / f"{repo['owner']}__{repo['repo']}"
    repo_dir = clone_dir.resolve() if clone_dir else default_dir
    branch_name = branch or ""
    if exists_git(repo_dir):
        run_cmd(["git", "-C", str(repo_dir), "fetch", "--prune"], check=False)
        if not branch_name:
            branch_name = current_branch(repo_dir) or "main"
        remote_has_branch = bool(run_cmd(["git", "-C", str(repo_dir), "ls-remote", "--heads", "origin", branch_name], check=False).stdout.strip())
        run_cmd(["git", "-C", str(repo_dir), "checkout", "-B", branch_name], check=True)
        if remote_has_branch:
            run_cmd(["git", "-C", str(repo_dir), "reset", "--hard", f"origin/{branch_name}"], check=True)
    else:
        repo_dir.parent.mkdir(parents=True, exist_ok=True)
        cloned = False
        if repo["kind"] == "github" and gh_authenticated():
            result = subprocess.run(["gh", "repo", "clone", repo["display"], str(repo_dir)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            cloned = result.returncode == 0
        if not cloned:
            result = subprocess.run(["git", "clone", repo["cloneUrl"], str(repo_dir)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            if result.returncode != 0:
                raise RuntimeError(
                    f"GitHub clone 失敗：{(result.stderr or result.stdout or '').strip()[-1000:]}\n"
                    "若為私有倉庫，請先在本機以同一 GitHub 帳戶執行 gh auth login，或設定 git 認證。"
                )
        if not branch_name:
            branch_name = current_branch(repo_dir) or "main"
        if not current_branch(repo_dir):
            run_cmd(["git", "-C", str(repo_dir), "checkout", "-B", branch_name], check=True)
        elif branch_name and current_branch(repo_dir) != branch_name:
            run_cmd(["git", "-C", str(repo_dir), "checkout", "-B", branch_name], check=True)
    ensure_git_identity(repo_dir)
    return repo_dir, current_branch(repo_dir) or branch_name


def collect_dir_files(root: Path, rel_dirs: list[str]) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    warnings: list[str] = []
    for rel in rel_dirs:
        rel_clean = rel.strip().strip("/\\").replace("\\", "/")
        if not rel_clean or ".." in Path(rel_clean).parts:
            raise RuntimeError(f"無效的同步目錄：{rel}")
        local_dir = root / rel_clean
        if not local_dir.is_dir():
            warnings.append(f"本機專案沒有 {rel_clean}，略過")
            continue
        for child in sorted(local_dir.rglob("*")):
            if not child.is_file():
                continue
            rel_path = child.relative_to(root).as_posix()
            files.append({"relative": rel_path, "sizeBytes": child.stat().st_size, "source": str(child.resolve())})
    total = sum(item["sizeBytes"] for item in files)
    for item in files:
        if item["sizeBytes"] > 95 * 1024 * 1024:
            raise RuntimeError(f"檔案 {item['relative']} 大小 {item['sizeBytes']/1024/1024:.1f} MB，超過 GitHub 單檔 100MB 限制；請改用 Git LFS 或 GitHub Release。")
    if total > 900 * 1024 * 1024:
        warnings.append(f"同步檔案總大小約 {total/1024/1024:.1f} MB，倉庫可能過大；建議只保留必要的 T-007／T-008／T-009 產物。")
    return files, warnings


def collect_delivery_files(args: argparse.Namespace) -> tuple[list[dict[str, Any]], list[str]]:
    files: list[dict[str, Any]] = []
    warnings: list[str] = []
    video = args.video.resolve()
    if not video.exists():
        raise RuntimeError(f"找不到影片：{video}")
    files.append({"source": str(video), "relative": f"video/{video.name}", "sizeBytes": video.stat().st_size})
    for cover in args.cover or []:
        cover_path = cover.resolve()
        if cover_path.exists():
            files.append({"source": str(cover_path), "relative": f"covers/{cover_path.name}", "sizeBytes": cover_path.stat().st_size})
        else:
            warnings.append(f"找不到封面，略過：{cover_path}")
    for report in args.report or []:
        report_path = report.resolve()
        if report_path.is_file():
            files.append({"source": str(report_path), "relative": f"report/{report_path.name}", "sizeBytes": report_path.stat().st_size})
        elif report_path.is_dir():
            folder_name = report_path.name
            for child in sorted(report_path.iterdir()):
                if child.is_file() and child.suffix.lower() in REPORT_EXTENSIONS:
                    files.append({"source": str(child), "relative": f"report/{folder_name}/{child.name}", "sizeBytes": child.stat().st_size})
            covers_dir = report_path / "covers"
            if covers_dir.is_dir():
                for child in sorted(covers_dir.iterdir()):
                    if child.is_file() and (child.name.startswith("cover_") or child.name == "coverManifest.json"):
                        files.append({"source": str(child), "relative": f"covers/{child.name}", "sizeBytes": child.stat().st_size})
        else:
            warnings.append(f"報告路徑不存在，略過：{report_path}")
    for extra in args.include or []:
        extra_path = extra.resolve()
        if extra_path.is_file():
            files.append({"source": str(extra_path), "relative": f"extra/{extra_path.name}", "sizeBytes": extra_path.stat().st_size})
        elif extra_path.is_dir():
            for child in sorted(extra_path.rglob("*")):
                if child.is_file():
                    rel = child.relative_to(extra_path).as_posix()
                    files.append({"source": str(child), "relative": f"extra/{extra_path.name}/{rel}", "sizeBytes": child.stat().st_size})
        else:
            warnings.append(f"額外檔案不存在，略過：{extra_path}")
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in files:
        if item["relative"] not in seen:
            seen.add(item["relative"])
            unique.append(item)
    for item in unique:
        if item["sizeBytes"] > 95 * 1024 * 1024:
            raise RuntimeError(f"檔案 {item['relative']} 大小 {item['sizeBytes']/1024/1024:.1f} MB，超過 GitHub 單檔 100MB 限制；請改用 Git LFS 或 GitHub Release。")
    return unique, warnings


def commit_and_push(repo_dir: Path, paths_to_add: list[str], message: str, branch: str) -> tuple[str, bool]:
    ensure_git_identity(repo_dir)
    run_cmd(["git", "-C", str(repo_dir), "add", "-A", "--", *paths_to_add], check=True)
    status = run_cmd(["git", "-C", str(repo_dir), "status", "--porcelain", "--", *paths_to_add], check=True).stdout.strip()
    committed = False
    if status:
        run_cmd(["git", "-C", str(repo_dir), "commit", "-m", message], check=True)
        committed = True
    push_result = run_cmd(["git", "-C", str(repo_dir), "push", "-u", "origin", branch], check=False)
    if push_result.returncode != 0:
        raise RuntimeError(f"git push 失敗：{(push_result.stderr or push_result.stdout or '').strip()[-1200:]}\n請確認 gh auth login／git 認證與倉庫權限。")
    commit = run_cmd(["git", "-C", str(repo_dir), "rev-parse", "HEAD"], check=False).stdout.strip()
    return commit, committed


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="T-009 GitHub 更新：預設同步分支目錄下的 T-007、T-008、T-009（舊結構為 videos/T-00X）到 GitHub；--targetDir 可改用交付模式。")
    parser.add_argument("--repo", required=True, help="GitHub 倉庫 owner/repo 或 URL（例如 fisherlo1995/kuFeiShaCharger 或 /tree/main/alienScience60s）")
    parser.add_argument("--projectDir", type=Path, help="本機分支／輸出根目錄（例如 E:/projects/kuFeiShaCharger/alienScience60s）；預設由影片／報告路徑推斷")
    parser.add_argument("--video", type=Path, help="成片路徑（交付模式必填；專案更新模式僅用於推斷專案）")
    parser.add_argument("--report", type=Path, action="append", help="交付模式：報告檔案或目錄（可重複）")
    parser.add_argument("--cover", type=Path, action="append", help="交付模式：封面圖（可重複）")
    parser.add_argument("--include", type=Path, action="append", help="交付模式：額外檔案或目錄（可重複）")
    parser.add_argument("--syncDirs", default=",".join(DEFAULT_SYNC_DIRS), help="專案更新模式要同步的相對目錄，預設 T-007,T-008,T-009（舊結構自動 fallback videos/T-00X）")
    parser.add_argument("--targetDir", default="", help="交付模式：倉庫內目標資料夾；提供此選項即改用交付模式")
    parser.add_argument("--branch", default="", help="目標分支；預設倉庫目前分支")
    parser.add_argument("--message", default="", help="commit 訊息")
    parser.add_argument("--cloneDir", type=Path, help="交付模式 clone 快取目錄；預設 data/githubUploads/<owner>__<repo>")
    parser.add_argument("--dryRun", action="store_true", help="只列印計畫，不 commit／push")
    parser.add_argument("--result", type=Path, help="把結果 JSON 寫入指定路徑")
    args = parser.parse_args()

    repo = parse_repo(args.repo)
    project_dir = resolve_output_root(args.projectDir.resolve()) if args.projectDir else find_project_root([
        args.video,
        *(args.report or []),
        *(args.cover or []),
        *(args.include or []),
    ])
    delivery_mode = bool(args.targetDir.strip())
    if not delivery_mode and not project_dir:
        if args.video:
            delivery_mode = True
        else:
            raise RuntimeError("找不到專案根目錄：請提供 --projectDir，或用 --video／--report 指向專案內的 T-007／T-008／T-009 檔案")

    if delivery_mode:
        if not args.video:
            raise RuntimeError("交付模式需要 --video")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_dir = args.targetDir.strip().strip("/\\") or f"deliveries/{args.video.stem}_{stamp}"
        if target_dir.startswith("/") or ".." in Path(target_dir).parts:
            raise RuntimeError("--targetDir 必須是倉庫內的相對路徑，且不可包含 ..")
        files, warnings = collect_delivery_files(args)
        message = args.message.strip() or f"Add T-009 delivery: {args.video.stem}"
        plan = {
            "mode": "delivery",
            "repo": repo["display"],
            "branch": args.branch or "(default)",
            "targetDir": target_dir,
            "message": message,
            "files": [{"relative": item["relative"], "sizeBytes": item["sizeBytes"], "source": item["source"]} for item in files],
            "warnings": warnings,
        }
        if args.dryRun:
            print("[dryRun] GitHub 交付計畫：")
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            if args.result:
                args.result.resolve().write_text(json.dumps({"dryRun": True, **plan}, ensure_ascii=False, indent=2), encoding="utf-8")
            return 0
        repo_dir, branch = ensure_repo_clone(repo, args.branch or None, args.cloneDir)
        dest_root = repo_dir / target_dir
        if dest_root.exists():
            shutil.rmtree(dest_root)
        dest_root.mkdir(parents=True, exist_ok=True)
        uploaded_files = []
        for item in files:
            source = Path(item["source"])
            target = dest_root / item["relative"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            uploaded_files.append({"relative": item["relative"], "path": target.relative_to(repo_dir).as_posix(), "sizeBytes": target.stat().st_size})
        manifest_path = dest_root / "deliveryManifest.json"
        manifest_path.write_text(json.dumps({
            "skill": "t9-tela-sound-cover", "createdAt": datetime.now().isoformat(timespec="seconds"),
            "repo": repo["display"], "branch": branch, "targetDir": target_dir,
            "video": str(args.video.resolve()), "files": uploaded_files, "warnings": warnings,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        commit, committed = commit_and_push(repo_dir, [target_dir], message, branch)
        base_url = f"https://github.com/{repo['owner']}/{repo['repo']}" if repo["kind"] == "github" else repo["display"]
        result_payload = {
            "ok": True, "mode": "delivery", "repo": repo["display"], "branch": branch, "targetDir": target_dir,
            "commit": commit, "committed": committed,
            "treeUrl": f"{base_url}/tree/{branch}/{target_dir}" if repo["kind"] == "github" else None,
            "files": uploaded_files, "warnings": warnings,
        }
        if args.result:
            args.result.resolve().write_text(json.dumps(result_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[T-009] GitHub 交付完成：{repo['display']} @ {branch}；目標 {target_dir}")
        print(json.dumps(result_payload, ensure_ascii=False, indent=2))
        return 0

    # 專案更新模式：同步分支目錄下的 T-007、T-008、T-009（舊結構 fallback videos/T-00X）到專案倉庫
    assert project_dir is not None
    sync_dirs = [item.strip().replace("\\", "/").strip("/") for item in args.syncDirs.split(",") if item.strip()]
    # 預設同步清單在新結構找不到時，改用舊結構 videos/T-00X
    if args.syncDirs == ",".join(DEFAULT_SYNC_DIRS) and not any((project_dir / rel).is_dir() for rel in sync_dirs):
        legacy = [f"videos/{rel}" for rel in DEFAULT_SYNC_DIRS]
        if any((project_dir / rel).is_dir() for rel in legacy):
            sync_dirs = legacy
    files, warnings = collect_dir_files(project_dir, sync_dirs)
    if not files:
        raise RuntimeError(f"專案 {project_dir} 沒有可同步的 T-007／T-008／T-009 產物（{', '.join(sync_dirs)}）")
    if args.report or args.cover or args.include:
        warnings.append("專案更新模式會同步 T-007／T-008／T-009（或 videos/T-00X）；--report／--cover／--include 僅在 --targetDir 交付模式使用，已忽略。")
    # 專案目錄可能是 git 倉庫內的分支目錄（例如 kuFeiShaCharger/alienScience60s），需保留倉庫內相對前綴
    git_root = project_dir
    while git_root.parent != git_root and not exists_git(git_root):
        git_root = git_root.parent
    has_git = exists_git(git_root)
    rel_prefix = project_dir.relative_to(git_root).as_posix() if has_git and project_dir != git_root else ""
    message = args.message.strip() or f"Update T-007/T-008/T-009 artifacts for {project_dir.name}"
    plan = {
        "mode": "projectUpdate",
        "repo": repo["display"],
        "projectDir": str(project_dir),
        "repoPrefix": rel_prefix,
        "branch": args.branch or "(default)",
        "syncDirs": sync_dirs,
        "message": message,
        "fileCount": len(files),
        "totalBytes": sum(item["sizeBytes"] for item in files),
        "files": [{"relative": item["relative"], "sizeBytes": item["sizeBytes"]} for item in files],
        "warnings": warnings,
    }
    if args.dryRun:
        print("[dryRun] GitHub 專案更新計畫：")
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        if args.result:
            args.result.resolve().write_text(json.dumps({"dryRun": True, **plan}, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    direct = has_git and origin_matches(git_root, repo)
    if direct:
        repo_dir = git_root
        branch = args.branch.strip() or current_branch(repo_dir) or "main"
        if current_branch(repo_dir) != branch:
            run_cmd(["git", "-C", str(repo_dir), "checkout", "-B", branch], check=True)
        print(f"[T-009] 直接更新本機專案倉庫：{repo_dir} @ {branch}（分支目錄前綴：{rel_prefix or '（倉庫根）'}）")
    else:
        repo_dir, branch = ensure_repo_clone(repo, args.branch or None, args.cloneDir)
        print(f"[T-009] 透過快取 clone 更新：{repo_dir} @ {branch}（分支目錄前綴：{rel_prefix or '（倉庫根）'}）")
        for rel in sync_dirs:
            source = project_dir / rel
            if not source.is_dir():
                continue
            target_rel = f"{rel_prefix}/{rel}" if rel_prefix else rel
            target = repo_dir / target_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
    paths_to_add = [f"{rel_prefix}/{rel}" if rel_prefix else rel for rel in sync_dirs if (repo_dir / (f"{rel_prefix}/{rel}" if rel_prefix else rel)).is_dir()]
    commit, committed = commit_and_push(repo_dir, paths_to_add, message, branch)
    base_url = f"https://github.com/{repo['owner']}/{repo['repo']}" if repo["kind"] == "github" else repo["display"]
    tree_urls = {rel: (f"{base_url}/tree/{branch}/{rel}" if repo["kind"] == "github" else None) for rel in paths_to_add}
    result_payload = {
        "ok": True, "mode": "projectUpdate", "repo": repo["display"], "projectDir": str(project_dir),
        "branch": branch, "commit": commit, "committed": committed,
        "updatedDirs": paths_to_add, "treeUrls": tree_urls,
        "fileCount": len(files), "warnings": warnings,
    }
    if args.result:
        args.result.resolve().write_text(json.dumps(result_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[T-009] GitHub 專案更新完成：{repo['display']} @ {branch}")
    print(f"[T-009] 更新目錄：{', '.join(paths_to_add)}；Commit：{commit}")
    for rel, url in tree_urls.items():
        if url:
            print(f"[T-009] {rel}：{url}")
    print(json.dumps(result_payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        raise SystemExit(1)
