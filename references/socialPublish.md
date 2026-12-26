# S 技能 — 社交媒體發布指南

> 把 V-007/V-008/V-009 產出的成片、封面與文案整理成平台發布包，再透過官方 API、Webhook 或 Chrome DevTools 瀏覽器自動化上傳。

## 1. 流程

```text
成片 + 封面 + 標題／描述／標籤
        │
        ▼
preparePublish.py  → publish/publishManifest.json、各平台 metadata.json、publishGuide.md
        │
        ├─ YouTube：uploadSocial.py（YouTube Data API，需 YOUTUBE_ACCESS_TOKEN）
        ├─ Webhook：uploadSocial.py（--webhookUrl，可接 n8n／Make／自建自動化）
        └─ 抖音／小紅書／視頻號／B站／Facebook／TikTok／Instagram：
             uploadSocial.py --dryRun 產生 browserTasks.json
             → Agent 用 Chrome DevTools MCP 在已登入瀏覽器完成上傳
  （YouTube／Facebook／Instagram／TikTok 直連失敗時，自動改用香港伺服器 SSH SOCKS5 通道，見第 3.D 節與 hkProxy.md）
```

## 2. 準備發布包

```bash
py -3 s/scripts/preparePublish.py \
  --video "D:\Los-TELA-WebUI-Windows\outputs\xxx.mp4" \
  --cover "<auditDir>/covers/cover_impact_9x16.jpg" \
  --title "充電安全新標準" \
  --description "告別發燙與焦慮，充電更安心。" \
  --tags "充電器,安全,生活好物,3C" \
  --platforms douyin,xiaohongshu,wechatChannels,bilibili,youtube,facebook,tiktok,instagram
```

輸出：
- `publish/publishManifest.json`：完整發布包
- `publish/publishGuide.md`：平台清單、上傳網址、瀏覽器步驟與合規提醒
- `publish/<platform>/metadata.json`：已按平台限制截斷的標題、描述、Hashtags、封面副本、警告
- `publish/<platform>/caption.txt`：可直接貼上的描述＋Hashtags

平台限制（內建於 `preparePublish.py`，可依平台更新調整）：
| 平台 | 建議比例 | 標題上限 | 描述上限 | 需要 VPN／香港代理 | 備註 |
| --- | --- | --- | --- | --- | --- |
| 抖音 | 9:16 | 30 | 1000 | 否 | 前 3 秒鉤子、避免硬廣 |
| 小紅書 | 3:4 或 9:16 | 20 | 1000 | 否 | 封面 3:4 佳 |
| 微信視頻號 | 9:16 | 16 | 1000 | 否 | 標題精簡 |
| 嗶哩嗶哩 | 16:9 | 80 | 2000 | 否 | 分區／標籤要選對 |
| YouTube / Shorts | 9:16（Shorts）／16:9 | 100 | 5000 | 是 | Shorts 建議 ≤180 秒 |
| Facebook | 9:16（Reels）／16:9 | 100 | 5000 | 是 | Reels ≤90 秒；粉絲專頁或個人檔案建立影片貼文 |
| TikTok | 9:16 | 100 | 2200 | 是 | 商業內容標示 |
| Instagram Reels | 9:16 | 100 | 2200 | 是 | 避開 UI 遮擋 |

> 平台目錄 `metadata.json`／`browserTasks.json` 會標記 `requiresVpn`，據此決定是否走香港代理；國內平台不要走代理。

## 3. 上傳方式

### A. YouTube Data API（官方 API）

需要：
- Google Cloud 專案啟用 YouTube Data API v3
- OAuth 2.0 access token，scope 包含 `https://www.googleapis.com/auth/youtube.upload`
- 環境變數 `YOUTUBE_ACCESS_TOKEN`（不要寫進檔案或提交到 git）

```bash
py -3 s/scripts/uploadSocial.py \
  --manifest "<publishDir>/publishManifest.json" \
  --platform youtube --privacyStatus private --network auto
```

- 上傳成功後回傳 `videoId`、`https://youtu.be/<id>` 與封面設定結果。
- 預設 `private`，確認無誤後再到 YouTube Studio 改為 `unlisted`／`public`。
- 若沒有 token，可先用 `--dryRun` 檢查，或改用瀏覽器上傳 YouTube Studio。
- `--network auto`（預設）會先探測直連；本地網路連不上 YouTube／Google 時自動建立香港伺服器 SSH SOCKS5 通道並經代理上傳（見下方 3.D）。

### B. 通用 Webhook

```bash
py -3 s/scripts/uploadSocial.py \
  --manifest "<publishDir>/publishManifest.json" \
  --platform webhook --webhookUrl "https://your-automation.example/hook"
```

POST JSON：`{ manifest, package, dryRun }`；適合 n8n／Make／自建服務再接各平台 API。

### C. 抖音／小紅書／視頻號／B站／Facebook／TikTok／Instagram（Chrome DevTools 瀏覽器自動化）

個人帳號多數沒有穩定公開 API，使用瀏覽器在已登入工作階段操作：

1. 先執行 `uploadSocial.py --manifest ... --platform douyin,xiaohongshu --dryRun`，產生 `browserTasks.json`（含 uploadUrl、videoPath、coverPath、title、description、tags）。
2. 使用 Chrome DevTools MCP：
   - `new_page` 開啟平台 uploadUrl。
   - 若未登入，請使用者手動登入／掃碼／完成驗證碼；**不要要求使用者提供密碼、Cookie 或 token**，也不要嘗試繞過驗證碼。
   - 使用瀏覽器上傳工具（file upload）選擇成片檔案，等待上傳完成。
   - 依 `metadata.json` 填入標題、描述、Hashtags；若平台支援設定封面，上傳 `coverPath`。
   - 檢查 AI 生成內容標示、商業合作／廣告聲明、平台敏感詞。
   - 發佈後記錄貼文 URL／截圖，寫入 `publish/publishResults.md`。
3. 若平台改版或需要驗證碼，回報使用者由人工完成，不可假裝已發布。

常用上傳入口：
- 抖音創作者中心：`https://creator.douyin.com/creator-micro/content/upload`
- 小紅書創作者中心：`https://creator.xiaohongshu.com/publish/publish?source=official`
- 微信視頻號：`https://channels.weixin.qq.com/platform/post/create`
- B站投稿：`https://member.bilibili.com/platform/upload/video/frame`
- Facebook：`https://www.facebook.com/`（首頁／粉絲專頁建立影片貼文或 Reels）
- TikTok Studio：`https://www.tiktok.com/tiktokstudio/upload`
- Instagram：`https://www.instagram.com/`
- YouTube Studio：`https://studio.youtube.com/`

### D. 網路問題：香港伺服器備援

YouTube／Facebook／Instagram／TikTok 等海外平台在本地網路可能被阻斷。V-009 的處理方式（詳見 [hkProxy.md](hkProxy.md)）：

1. 先執行 `py -3 s/scripts/hkProxy.py test` 確認直連與香港代理狀態。
2. **API 上傳**：`uploadSocial.py` 預設 `--network auto`，直連探測失敗或連線中途失敗時，自動 `hkProxy.ensure_tunnel()`（SSH `-D 127.0.0.1:10808` 到香港伺服器 `43.161.227.73`）並經 `socks5h://127.0.0.1:10808` 重試；結果記入 `uploadResults.json` 的 `networkEvents`／`results[].network`。也可 `--network hk` 強制走香港，或 `--proxy` 自訂代理。
3. **瀏覽器上傳**：`browserTasks.json` 中 `requiresVpn=true` 的任務會附 `networkHint`；先 `hkProxy.py start`，再以 `chrome.exe --proxy-server="socks5://127.0.0.1:10808"` 啟動 Chrome（國內平台可加 `--proxy-bypass-list` 直連），然後才開平台上傳頁。
4. 完成後可 `hkProxy.py stop`；私鑰與 token 不寫入報告或版本控制。

## 4. 上傳前合規檢查

- 廣告法：無「第一、唯一、絕對」等絕對化用語；功效／數據／排名有依據；醫療／金融／教育等行業先過法務。
- 音樂授權：熱門 BGM 商用需授權；使用平台曲庫請保留授權紀錄。
- AI 標示：依平台與地區規範標示 AI 生成內容／商業合作／廣告。
- 品牌與肖像：Logo、產品圖、人物肖像、字體、素材授權齊全。
- 封面與文案：標題無錯字、無誇大、與影片內容一致；封面不遮臉／產品／Logo。
- 平台限制：比例、時長、檔案大小、標題／描述長度符合平台；警告需人工確認。

## 5. 發佈結果記錄

完成後在 `publish/publishResults.md` 記錄：
- 平台、貼文 URL、發佈時間、隱私狀態
- 使用的標題／描述／Hashtags／封面
- 上傳方式（API／Webhook／瀏覽器）
- 任何警告或未完成項目

不要把 access token、Cookie、密碼寫入報告或提交到版本控制。
