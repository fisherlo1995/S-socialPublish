---
name: S-socialPublish
display_name: "社交媒體分發"
version: 1.0.0
description: S 技能 — 社交媒體媒體分發（由 T-009 的發布部分獨立出來的技能）：把成片、封面、標題／描述／標籤整理成各平台發布包（preparePublish.py），透過 YouTube Data API／Webhook／Chrome DevTools 瀏覽器自動化上傳（uploadSocial.py），海外平台直連失敗時經香港伺服器 SSH SOCKS5 通道（hkProxy.py），並可用 uploadGithub.py 做 GitHub 交付。當使用者提到社交媒體發布、發布包、上傳影片、YouTube 上傳、抖音／小紅書／視頻號／B站／TikTok／Instagram／Facebook 發布、香港代理、GitHub 交付、publishManifest 或 S 技能時使用。
allowed-tools:
  - Read
  - Write
  - Bash
  - Glob
triggers:
  - 社交媒體發布
  - 發布包
  - 上傳影片
  - YouTube 上傳
  - 抖音發布
  - 香港代理
  - GitHub 交付
  - S 技能
metadata:
  license: MIT
  series: T-series
  step: 9-distribution
---

# S 技能 — 社交媒體媒體分發

> **邊界**：S 技能只負責「發布／分發」——發布包、平台上傳、香港代理通道、GitHub 交付。
> BGM 推薦、BGM 混音、loudnorm 音訊母帶、封面設計、`bgmCoverReport.md` 屬 **T-009 後期**（`T-telaPipeline` 的 T9 階段），不在本技能；本技能讀取 `<分支目錄>/T-009/` 已完成的成片、封面與文案直接分發。
> 本技能的 `scripts/`、`references/` 为独立副本；后期（BGM／混音／封面／文案）由 T 技能 `T-telaPipeline` 提供，社媒发布（preparePublish／uploadSocial／uploadGithub）由 S 技能自己提供。

## 前置：Projects 同步（pull，不可跳）

```powershell
# cwd = D:\Los-TELA-WebUI-Windows
node skills\videoSkills\v0-projectsSync\scripts\v0-sync.mjs pull
```

`ok:true` 才開始；`ok:false` 如實報告並解決，未同步不得開始。

## 步驟 1：準備發布包

```bash
py -3 skills/S-socialPublish/scripts/preparePublish.py \
  --video "<分支目錄>/T-009/final_master.mp4" \
  --cover "<分支目錄>/T-009/covers/cover_faceoff_9x16_trad.jpg" \
  --title "主標題" \
  --description "描述文案" \
  --tags "#tag1 #tag2 #tag3 #tag4 #tag5" \
  --platforms douyin,xiaohongshu,wechatChannels,bilibili,youtube,facebook,tiktok,instagram
```

- **實際參數**：`--video`（必填）、`--cover`（必填）、`--title`（必填）、`--description`、`--tags`（逗號或空格分隔，5 個＝3 蹭熱度＋2 品牌／店鋪／產品）、`--platforms`、`--outDir`、`--projectDir`；**沒有 `--copyBrief` 參數**。T-009 的 `copyBrief.json` 要由呼叫方讀出 `title`／正文／5 個 hashtags 逐項傳入。
- `--video`：最終成片；**若 T-009 無 BGM 分支，final_master.mp4 是超分母版 `T-007/master_upscale.mp4` 的原樣複製（未混音／未母帶）**。
- `--cover`：T-009 封面（各平台比例可分別指定；省略時用預設）。
- 預設輸出到 `<分支目錄>/T-009/publish/`（舊結構 `<專案>/videos/T-009/publish/`；非專案模式為影片同層 `publish/`）：
  `publishManifest.json`、`publishGuide.md`、各平台 `<platform>/metadata.json`、`caption.txt`、封面副本、平台限制警告；每個平台標記 `requiresVpn`（YouTube／Facebook／Instagram／TikTok 為 `true`）。
- **成片改版／移除 BGM 後必須重建發布包**：重跑 `preparePublish.py` 指向新的 `final_master.mp4`／封面；逐平台檢查 `metadata.json`、`caption.txt`、`publishManifest.json` 不再殘留舊 BGM 曲名、作者、CC BY attribution、素材來源或舊成片 hash／URL；不得只改 T-009 文案卻留舊 publish 包。
- 完整平台規格見 [references/socialPublish.md](references/socialPublish.md)。

## 步驟 2：上傳

### 2.1 YouTube（官方 API）

環境變數 `YOUTUBE_ACCESS_TOKEN`（scope `youtube.upload`）已設定時：

```bash
py -3 s/scripts/uploadSocial.py --manifest "<publishDir>/publishManifest.json" --platform youtube --privacyStatus private --network auto
```

- `--network auto`（預設）：先探測直連；YouTube／Google 被阻斷（連線重置、逾時、5xx 攔截頁）時自動啟動香港 SSH SOCKS5 通道（`hkProxy.ensure_tunnel()`）並經 `socks5h://127.0.0.1:10808` 重試；直連中途失敗亦自動改走香港一次。
- `--network hk` 強制走香港；`--network direct` 只直連；`--proxy socks5h://127.0.0.1:10808` 自訂代理。
- 結果的 `networkEvents`／`results[].network`（route、proxy、fallbackReason）寫入 `publish/uploadResults.json`；報告要如實寫有沒有用香港代理。

### 2.2 Webhook

```bash
py -3 s/scripts/uploadSocial.py --manifest "<publishDir>/publishManifest.json" --platform webhook --webhookUrl "https://..."
```

### 2.3 抖音／小紅書／視頻號／B站／Facebook／TikTok／Instagram（瀏覽器自動化）

```bash
py -3 s/scripts/uploadSocial.py --manifest "<publishDir>/publishManifest.json" --platform douyin,xiaohongshu,facebook --dryRun
```

會產生 `browserTasks.json`；依 [references/socialPublish.md](references/socialPublish.md) 用 **Chrome DevTools MCP** 開啟 uploadUrl、由使用者手動登入／掃碼（**不可索取密碼或 Cookie**）、上傳成片、填標題／描述／Hashtags、設定封面、檢查合規標示後發佈，並記錄貼文 URL／截圖。

### 2.4 網路備援（香港伺服器 SSH SOCKS5）

詳見 [references/hkProxy.md](references/hkProxy.md)。

```bash
py -3 s/scripts/hkProxy.py test      # 比較直連與香港代理
py -3 s/scripts/hkProxy.py start     # 啟動通道（只監聽 127.0.0.1:10808）
py -3 s/scripts/hkProxy.py status
py -3 s/scripts/hkProxy.py stop
```

- 瀏覽器上傳 YouTube Studio／Facebook／Instagram／TikTok 前先 `hkProxy.py start`，再以 `chrome.exe --proxy-server="socks5://127.0.0.1:10808"` 啟動 Chrome。
- **國內平台（抖音／小紅書／視頻號／B站）保持直連**，不走香港代理。
- SSH 金鑰與 token 不寫入報告或版本控制。
- 未提供憑證或未完成登入時，**不可假裝已上傳**；報告標明「待上傳／待登入」。

## 步驟 3：GitHub 交付（可選，屬分發）

依 [references/githubDelivery.md](references/githubDelivery.md)，以本機同一 GitHub 帳戶（`gh auth login`）更新**提示詞所在專案倉庫**（如 `kuFeiShaCharger`；**不是** `fisherlo1995/projects`）：

```bash
py -3 s/scripts/uploadGithub.py \
  --repo "https://github.com/<owner>/<repo>/tree/main/<videoSlug>" \
  --projectDir "E:/projects/<productSlug>/<videoSlug>" \
  --message "Update T-007/T-008/T-009 artifacts"
```

- 預設專案更新模式把 `<videoSlug>/T-007`、`T-008`、`T-009` 同步更新到該專案倉庫；先 `--dryRun` 檢查檔案清單與大小；單檔接近 100MB 會中止並提示改用 Git LFS。
- 上傳後回報 `commit`、`updatedDirs`、`treeUrls`；未登入或 push 失敗要如實報告，不可把 token 寫入檔案。

## 步驟 4：發布報告與 Projects 同步

1. 寫 `<branch>/T-009/publish/publishReport.md`（或更新 `T-009/bgmCoverReport.md` 的「社交媒體發布」「GitHub 交付」章節）：平台、標題／描述／Hashtags、上傳方式、貼文 URL／狀態、**網路路線（直連／香港代理與切換原因）**、GitHub commit／treeUrl、未完成項目與限制。
2. 立即同步 `T-009` 到 Projects 倉庫：

```powershell
# cwd = D:\Los-TELA-WebUI-Windows
node skills\videoSkills\v0-projectsSync\scripts\v0-sync.mjs sync --path "<productSlug>/<videoSlug>/T-009" --message "T-009：<productSlug>/<videoSlug> 社交媒體分發"
```

`ok:true` 且 `pushed:true` 才算同步成功（附 commit 短碼／commitUrl）；未同步如實報告。
3. 回覆時把發布報告／發布包連結（`present_files` 或 `computer:///`）給使用者；在對話中（含手機）可直接查看。**同時必須在回覆正文以「外星人 60s v2」對話格式直接貼出該 T-009 的文案＋Hashtag 清單**：`**繁體版**` 下面一個 ```text 代碼塊，`**簡體版**` 下面一個 ```text 代碼塊；每塊依序為標題、空行、正文全文、空行、5 個 `#` 空格分隔 Hashtag；逐字取自 `T-009\copy\copyBrief.json` 的 `variants`，唔用「標題：／正文：／Hashtag：」欄位標籤，唔可以只給附件／連結或只寫摘要。所有 T-009 專案（包括只做發布包、未上傳）完成回報時都要這樣做。

## 重要原則

- **不捏造上傳結果**：未登入、未發佈就標「待上傳／待登入」；所有結果要有 API 回傳或貼文 URL 作證。
- **發布安全**：不儲存密碼／Cookie／token 到檔案或版本控制；需要登入或驗證碼時交使用者手動完成。
- **網路備援有界線**：只有 `requiresVpn=true` 的海外平台在直連失敗時才走香港通道；國內平台直連；通道只監聽 `127.0.0.1`。
- **上傳前合規檢查**：依 `publishGuide.md` 檢查廣告法絕對化用語、BGM 授權、AI 生成／商業合作標示、品牌與肖像授權、平台規格；**若最終成片已移除 BGM，所有平台文案／description／metadata 不得殘留任何 BGM 曲名、作者、CC BY attribution 或素材庫來源**；舊 `final_bgm.mp4` 不得作為上傳檔。
- **版本重建（2026-12-29 fullPowerCharger 教訓）**：T-009 成片由「有 BGM 混音版」改回「無 BGM 超分母版」後，必須重跑 `preparePublish.py` 指向新 `final_master.mp4` 與新封面（如去眼鏡修正版），重建全部平台子目錄；報告與 manifest 的檔名／大小／SHA-256／秒數亦要同步，不得只更新封面圖或只更新 caption。
- **文案＋Hashtag 文字交付（2026-12-31 用戶鐵律，所有 T-009 專案適用）**：任何 T-009 完成（發布包完成、發布報告、上傳完成或未登入只交付發布包）時，回覆正文必須直接照「外星人 60s v2」對話格式貼出：`**繁體版**` 下面一個 ```text 代碼塊（標題、空行、正文全文、空行、5 個帶 `#` 空格分隔 Hashtag），再 `**簡體版**` 下面一個同樣 ```text 代碼塊；有繁簡雙版時兩版都列。唔用「標題：／正文：／Hashtag：」欄位標籤，不可只交付 `caption.txt`／`metadata.json`／`publishManifest.json` 附件或只說「詳見檔案」；文案有修改並重建發布包後，要重貼新版完整文字。
- **界線清楚**：BGM／母帶／封面／`bgmCoverReport.md` 在 T-009 後期（`T-telaPipeline`）；本技能只做發布包、上傳、代理、GitHub 交付。

## 參考文件

- [references/socialPublish.md](references/socialPublish.md)：平台規格、YouTube API／Webhook／Chrome DevTools 上傳流程與合規檢查。
- [references/hkProxy.md](references/hkProxy.md)：香港伺服器 SSH SOCKS5 網路備援、`--network auto|hk|direct` 與瀏覽器代理設定。
- [references/githubDelivery.md](references/githubDelivery.md)：GitHub 交付上傳、倉庫結構、私有倉庫認證與大型檔案注意事項。


---

## 2026-12-26 用戶鐵律｜角色參考人像只採「臉型＋五官」，其餘全部保留（G／R／T 全技能適用）

用戶提供任何角色參考人像時：

- **只可採用參考人物嘅臉型同五官**（臉型／眉／眼／鼻／唇）；**原有髮型、髮色、髮長、服飾、頭飾、八字鬍／長鬚、疤痕、痣、紋身、年齡感、體型、姿態、道具、背景、構圖全部保留**。
- 不得因參考人像而剪短髮、改髮型、剃鬚、去疤、換服裝或重造整套造型；除非用戶另外明確指定要改某項。
- 有原角色圖時用「原角色圖／原設定＋參考人像」雙層參考；提示詞明寫「只採參考圖臉型與五官；保留原髮型／服飾／鬚髮／疤痕等」，負面列「短髮、無鬚、剃鬚、改髮型、改服飾」；各階段對應 JSON 寫 referenceScope:"face_shape_and_features_only"、editScope 寫清只改臉型五官其餘原樣保留；characterLock 保留原鬚髮、疤痕、髮型、年齡感等錨點。
- 本規則適用於 G、R、T 全系列及所有技能：角色形象圖／劇照、角色設定圖、四視圖、TELA 角色參考、優化提示詞、資產檢查均不得違反。

---

## 2026-12-31 用戶鐵律｜T-009 完成後文案＋Hashtag 清單必須以「外星人 60s v2」對話格式貼在對話（所有 T9 專案）

- 任何 T-009 專案完成（發布包／發布報告／上傳完成／未登入只交付發布包），回覆正文必須**直接照「外星人 60s v2」對話格式完整貼出**：
  1. `**繁體版**` 獨立一行
  2. 下面一個 ```text 代碼圍欄：標題、空行、正文全文（保留段落）、空行、5 個帶 `#` 空格分隔 Hashtag 一行
  3. 空一行，`**簡體版**` 獨立一行
  4. 下面一個同樣的 ```text 代碼圍欄（格式同上）
  5. 唔用「標題：」「正文：」「Hashtag：」欄位標籤；若只有單一語言版本就只列該版（同樣用語言標題＋```text 圍欄）
- 不可只放 `caption.txt`／`caption.md`／`metadata.json`／`publishManifest.json` 附件，也不可只寫「詳見附件／連結」。
- 文字必須逐字對應 `T-009\copy\copyBrief.json` 的 `variants[].title`／`caption`／`hashtags.all`（或平台 `metadata.json` 截斷後版本；如平台有截斷，標明原版與平台版）。
- 成片／封面／BGM／文案修改後重建發布包時，每次回報都要重貼最新完整文字版，不得只說「已更新」。
