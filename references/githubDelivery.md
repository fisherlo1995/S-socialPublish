# T-009 GitHub 專案更新指南

> 預設「專案更新模式」：把提示詞所在專案（新目錄結構：`<productSlug>/<videoSlug>/T-007`、`<videoSlug>/T-008`、`<videoSlug>/T-009`；例 `E:/projects/kuFeiShaCharger/alienScience60sV2/T-007`）同步更新到 GitHub 專案倉庫（commit + push）。支援私有倉庫，使用本機同一 GitHub 帳戶的 `gh`／git 認證。
> 舊目錄結構 `videos/T-007`、`videos/T-008`、`videos/T-009` 仍相容：新結構找不到時自動 fallback。

## 1. 前置條件

- 本機已以同一 GitHub 帳戶登入：`gh auth status`（或 git credential 可用）。
- 目標倉庫已存在（例如 `fisherlo1995/kuFeiShaCharger`）。
- 單檔不可超過 GitHub 100MB 限制；大影片請改用 Git LFS 或 GitHub Release。
- 若本機專案目錄本身就是該倉庫的 git clone（origin 相符），腳本會直接 `git add`／`commit`／`push` 更新該專案；否則透過快取 clone 複製後推送。

## 2. 使用方式（預設：更新專案）

```bash
py -3 s/scripts/uploadGithub.py \
  --repo "fisherlo1995/kuFeiShaCharger" \
  --projectDir "E:\projects\kuFeiShaCharger\alienScience60sV2" \
  --message "Update T-007/T-008/T-009 artifacts"
```

- 預設同步：`T-007`、`T-008`、`T-009`（相對 `--projectDir`；舊結構自動 fallback `videos/T-00X`；可用 `--syncDirs` 調整）。
- 若未提供 `--projectDir`，會由 `--video`／`--report` 路徑往上自動推斷專案根目錄。
- 建議先 `--dryRun` 查看將同步的檔案清單與大小。

### 可選：交付模式（指定獨立資料夾）

```bash
py -3 s/scripts/uploadGithub.py \
  --repo "fisherlo1995/tela-deliveries" \
  --video "<成片>.mp4" \
  --report "<T-009目錄>" \
  --cover "<T-009目錄>/covers/cover_impact_9x16.jpg" \
  --targetDir "deliveries/第1集_充電安全新標準"
```

## 3. 常用選項

| 選項 | 說明 |
| --- | --- |
| `--repo <owner/repo或URL>` | 目標 GitHub 倉庫（必填） |
| `--projectDir <path>` | 本機專案根目錄（分支目錄，內含 T-007／T-008／T-009）；預設由影片／報告路徑推斷 |
| `--syncDirs <清單>` | 專案更新模式要同步的相對目錄，預設 `T-007,T-008,T-009`（新結構找不到時自動 fallback `videos/T-00X`） |
| `--video <path>` | 交付模式必填；專案更新模式只用於推斷專案 |
| `--report`／`--cover`／`--include` | 交付模式用（可重複） |
| `--targetDir <path>` | 提供時改用交付模式 |
| `--branch <name>` | 目標分支；預設目前分支 |
| `--message <text>` | commit 訊息 |
| `--cloneDir <path>` | 交付模式快取 clone 目錄 |
| `--dryRun` | 只列印計畫 |
| `--result <path>` | 把結果 JSON 寫入指定路徑 |

## 4. 專案更新後的倉庫結構（新結構）

```text
<productSlug>/
  <videoSlug>/
    T-007/
      shots/A1.mp4
      shots/A1_second.mp4
      shots/A1_upscale.mp4 ...
      chainFrames/...
      queue.json
      generationReport.html
    T-008/
      auditReport.html
      auditReport.md
      auditFindings.json
      shots/<code>/...
    T-009/
      bgmCoverReport.md
      bgmRecommendations.json
      bgmBrief.json
      coverPrompts.md
      covers/...
      publish/...
```

（舊結構相容：`videos/T-007`、`videos/T-008`、`videos/T-009`。）

腳本會輸出 `commit`、`updatedDirs` 與各目錄的 GitHub `treeUrls`。

## 5. 注意事項

- **不要混入非 T-007／T-008／T-009 的大型素材**：只同步這三個產物目錄；`V-006` 的 prompts/refs 由原專案管理。
- **私有倉庫**：確保目前 `gh` 帳戶有寫入權限；不要把 token 寫進檔案或提交。
- **隱私**：上傳前確認成片、報告與封面沒有不應公開的個資或未授權內容。
- **Git LFS**：若影片超過 100MB，先設定 Git LFS 或改用 GitHub Release。
- **上傳後回報**：把 `treeUrls`、`commit`、更新目錄與任何警告提供給使用者。