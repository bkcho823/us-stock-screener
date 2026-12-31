# USStockVCP — Google Sheets 雲端自動化設定教學（方案 A）

本文件說明如何將現有 `daily_screener.xlsx` 轉換為原生 Google Sheets，並透過 **Google Apps Script Webhook** 串接 **GitHub Actions 每日雲端排程** 與 **Streamlit 網頁一鍵重跑 / 快速同步按鈕**。

---

## 一、將現有 Excel 轉換為原生 Google Sheets

1. 使用帳號 `bkchojob@gmail.com` 登入 Google Drive，進入目標資料夾。
2. 先上傳既有暫存檔 `daily_screener.xlsx`（或直接開啟雲端硬碟上的 `daily_screener.xlsx`）。
3. 在預覽或試算表畫面點選左上角選單 **「檔案 (File) → 另存為 Google 試算表 (Save as Google Sheets)」**。
4. 確認轉換後的原生 Google 試算表內已有工作表分頁 **`Layer4_Daily_Log`**（內含 `2026-12-24`、`2026-12-28`、`2026-12-29` 既有歷史紀錄與第 1 列 25 個欄位標題）。
   > 註：舊的 `.xlsx` 檔案可封存或刪除，後續所有自動與手動推送皆會直接寫入此原生 Google 試算表的 `Layer4_Daily_Log` 分頁。

---

## 二、部署 Google Apps Script Webhook

1. 在剛另存好的 **原生 Google 試算表** 上方選單，點選 **「擴充功能 (Extensions) → Apps Script」**。
2. 刪除編輯器預設的 `function myFunction() {}`，將專案內 `scripts/google_apps_script/Code.gs` 的完整程式碼貼上。
3. **設定安全驗證金鑰 (`WEBHOOK_TOKEN`)**（二擇一）：
   - **做法 A（推薦，透過指令碼屬性）**：點選左側齒輪 **「專案設定 (Project Settings)」** → 滑到底部 **「指令碼屬性 (Script Properties)」** → 點選「新增指令碼屬性」：
     - **屬性 (Property)**：`WEBHOOK_TOKEN`
     - **值 (Value)**：自訂一組高強度隨機字串（例如 `usstockvcp-2027-secret-xxxx`）
   - **做法 B（直接改程式碼常數）**：將 `Code.gs` 第 17 行的 `DEFAULT_WEBHOOK_TOKEN` 改為您的自訂字串。
4. 按 `Ctrl + S` 儲存專案（可將專案命名為 `USStockVCP_Webhook`）。
5. 點選右上角藍色按鈕 **「部署 (Deploy) → 新增部署作業 (New deployment)」**：
   - 點選左上角齒輪「選取類型」→ 勾選 **「網頁應用程式 (Web app)」**。
   - **說明**：`Layer4 Daily Log Webhook v1`
   - **執行身分 (Execute as)**：**`我 (bkchojob@gmail.com)`**
   - **誰可以存取 (Who has access)**：**`所有人 (Anyone)`**（重要：必須設為「所有人」，GitHub Actions 與 Streamlit Cloud 才能在無瀏覽器登入狀態下 POST 並由 Token 把關權限）。
6. 點選 **「部署」**，首次部署會跳出授權視窗：
   - 點選「核准存取權」→ 選擇 `bkchojob@gmail.com` → 點選左下角 **「進階 (Advanced)」** → 點選 **「前往 USStockVCP_Webhook（不安全）」** → 點選 **「允許 (Allow)」**。
7. 複製畫面產生的 **網頁應用程式網址**（格式為 `https://script.google.com/macros/s/AKfycb.../exec`，結尾務必為 `/exec`）。
   > 小技巧：將該 `/exec` 網址直接貼到瀏覽器開啟，若看到 `{"ok":true,"service":"USStockVCP Layer4_Daily_Log Webhook","default_sheet":"Layer4_Daily_Log","status":"ready"}`，即代表 Webhook 部署成功！

---

## 三、設定環境變數與雲端 Secrets

請在以下三個位置（依使用需求）設定相同的兩組變數：

| 變數名稱 | 值 |
| :--- | :--- |
| `GSHEET_WEBHOOK_URL` | 剛才複製的 `https://script.google.com/macros/s/.../exec` |
| `GSHEET_WEBHOOK_TOKEN` | 您在步驟二設定的自訂金鑰字串 |

### 1. GitHub Actions（每日收盤自動排程 + GitHub 手動觸發）
1. 前往您的 GitHub Repository → **Settings → Secrets and variables → Actions**。
2. 點選 **New repository secret**，依序新增：
   - `GSHEET_WEBHOOK_URL`
   - `GSHEET_WEBHOOK_TOKEN`
   （請確認原本的 `SUPABASE_URL` 與新版 `SUPABASE_KEY` 也已設定完成）。

### 2. Streamlit Community Cloud（線上網頁一鍵重跑與快速同步）
1. 前往 `https://share.streamlit.io/` → 找到您的 App → 點選選單 **Settings → Secrets**。
2. 在既有 TOML 設定下方加入兩行並儲存：
   ```toml
   SUPABASE_URL = "https://ejdveppsfjsktcolaeki.supabase.co"
   SUPABASE_KEY = "sb_secret_..."
   GSHEET_WEBHOOK_URL = "https://script.google.com/macros/s/AKfycb.../exec"
   GSHEET_WEBHOOK_TOKEN = "您的自訂金鑰字串"
   ```

### 3. 本地端開發 / CLI 測試（選用）
於專案根目錄 `.streamlit/secrets.toml` 加入上述相同的 `GSHEET_WEBHOOK_URL` 與 `GSHEET_WEBHOOK_TOKEN`，即可在本地直接執行：
```powershell
python -m src.infrastructure.gsheet_webhook
```

---

## 四、三個觸發入口操作說明

1. **入口 1（每日美股收盤自動排程 / GitHub Actions 網頁按鈕）**：
   - 每個美股交易日 `21:30 UTC` 自動執行 `.github/workflows/daily_eod_update.yml`，或隨時至 GitHub **Actions → Daily EOD US Stock Screener Data Update → Run workflow** 手動觸發。
   - 更新完 Supabase 後自動以預設策略 `Bryan's Full Setup` 篩選 Layer 4（`TRIGGERED` / `BUY_ZONE` / `ON_DECK`）並推送至 `Layer4_Daily_Log`。
2. **入口 2（Streamlit 頂部 `🔄 Refresh Data` 按鈕）**：
   - 重新抓取最新市場股價寫入 Supabase 後，自動一併執行預設策略 `Bryan's Full Setup` 將 Layer 4 結果同步至 Google Sheets 並跳出 Toast 通知。
3. **入口 3（Streamlit Layer 4 分頁 `📤 Sync to Google Sheet` 快速按鈕）**：
   - 位於 `⚡ Layer 4: Entry Triggers & Chart Wall` 分頁搜尋列旁，**不需等待 1 分鐘重抓股價**，直接以當前已載入的市場快照在 1～2 秒內重推至 Google Sheets（同 `as_of_date` 自動去重覆寫，美股休市日重跑亦不會產生重複紀錄）。
