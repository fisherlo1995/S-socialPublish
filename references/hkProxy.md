# T-009 香港伺服器網路備援（YouTube／Facebook 等）

> 本地網路無法直連 YouTube、Facebook、Instagram、TikTok、Google 等海外平台時，T-009 透過香港伺服器建立只監聽 `127.0.0.1` 的 SSH SOCKS5 通道（`ssh -D`），把 API 上傳與瀏覽器操作改由香港出網。

## 1. 架構與設定

- 香港伺服器：`43.161.227.73`（SSH 使用者 `ubuntu`，金鑰 `C:\Users\USER\Downloads\hkproxy.pem`，已寫在 `~/.ssh/config`）。只使用 sshd 的動態埠轉發，**不需要**在香港伺服器安裝任何額外服務。
- 設定檔：`data/hkProxy.json`（`host`／`user`／`port`／`identityFile`／`localPort` 預設 `10808`／`testUrls`）。可用環境變數 `T009_HK_HOST`、`T009_HK_PORT`、`T009_HK_USER`、`T009_HK_KEY`、`T009_HK_LOCAL_PORT` 覆寫。
- 執行狀態：`data/hkProxyState.json`（SSH PID）；SSH 日誌：`data/hkProxySsh.log`。
- 私鑰、token 不進版本控制、不寫入報告；通道只綁 `127.0.0.1`，不對外開放。
- 只有 `requiresVpn=true` 的平台（YouTube、Facebook、Instagram、TikTok）才需要代理；抖音／小紅書／視頻號／B站請保持直連。

## 2. 指令

```bash
py -3 s/scripts/hkProxy.py status    # 通道狀態（JSON）
py -3 s/scripts/hkProxy.py test      # 比較「直連」與「香港代理」結果
py -3 s/scripts/hkProxy.py start     # 啟動通道（已在跑且健康則重用）
py -3 s/scripts/hkProxy.py stop      # 關閉通道
py -3 s/scripts/hkProxy.py ensure    # 確保可用並印出 proxy URL
py -3 s/scripts/hkProxy.py exec -- curl.exe -I https://www.youtube.com/
```


## 3. uploadSocial.py 自動切換

| 參數 | 行為 |
| --- | --- |
| `--network auto`（預設） | YouTube API 先探測 `https://www.youtube.com/generate_204`；Webhook 先探測 webhook URL。直連成功走直連（若中途連線失敗仍自動改走香港重試一次）；直連失敗（連線重置、逾時、5xx 攔截頁）自動 `hkProxy.ensure_tunnel()` 並經 `socks5h://127.0.0.1:10808` 上傳 |
| `--network hk` | 強制走香港代理（已知被阻斷時省去探測） |
| `--network direct` | 只直連，不啟用代理 |
| `--proxy socks5h://127.0.0.1:10808` | 自訂 proxy（也支援 `http://host:port`），優先使用 |

- 亦可用環境變數 `T009_NETWORK`、`T009_PROXY`。
- 結果寫入 `publish/uploadResults.json`：`networkMode`、`networkEvents`（每次探測／切換原因）、`results[].network`（`route`、`proxy`、`fallbackReason`）。
- 瀏覽器任務 `browserTasks.json`：`requiresVpn=true` 的任務附 `networkHint`（`proxyUrl`、`chromeArgs`）。

## 4. 瀏覽器上傳（Chrome DevTools MCP）

1. `hkProxy.py start`。
2. 以代理啟動 Chrome：

```powershell
chrome.exe --proxy-server="socks5://127.0.0.1:10808" --proxy-bypass-list="*.douyin.com;*.xiaohongshu.com;*.bilibili.com;*.weixin.qq.com;localhost;127.0.0.1"
```

   或讓 Chrome DevTools MCP 連到已用此參數啟動的 Chrome。
3. 開啟 YouTube Studio／Facebook／Instagram／TikTok 上傳頁，其餘流程同 `socialPublish.md`；登入／驗證碼由使用者手動完成。
4. 完成後可 `hkProxy.py stop`，或保留通道供下次上傳重用。

## 5. 判錯與限制

- `hkProxy.py test` 顯示「直連失敗、香港代理 OK」→ 正常備援情境；兩者都失敗 → 檢查主機網路、SSH 金鑰／`data/hkProxy.json`、香港伺服器 sshd 是否允許轉發（`AllowTcpForwarding yes`，預設開啟）。
- `hkProxy.py exec` 透過環境變數（`HTTP_PROXY`／`HTTPS_PROXY`／`ALL_PROXY`）傳遞代理，curl、requests（已裝 PySocks）等可用；Python `urllib` 只認 HTTP 代理，請直接用 `uploadSocial.py` 內建的 SOCKS5 opener 或 `hkProxy.build_opener_for_proxy()`。
- 香港伺服器為騰訊雲主機，上傳大檔受其頻寬限制；長片上傳較慢屬正常。
- `uploadSocial.py --network auto` 在直連與香港代理都失敗時會報錯並寫明原因，不可假裝上傳成功。