/**
 * USStockVCP — Google Sheets Webhook Receiver (Scheme A: Native Google Sheet + Apps Script)
 *
 * 綁定方式：
 *   1. 在 Google Drive 將 `daily_screener.xlsx` 開啟並點選「檔案 -> 另存為 Google 試算表」。
 *   2. 在該原生 Google Sheet 點選上方選單「擴充功能 (Extensions) -> Apps Script」。
 *   3. 將本檔案內容完整貼入 `Code.gs`，修改下方 `DEFAULT_WEBHOOK_TOKEN`（或在「專案設定 -> 指令碼屬性」新增 `WEBHOOK_TOKEN`）。
 *   4. 點選右上角「部署 -> 新增部署作業 -> 網頁應用程式 (Web app)」：
 *        - 執行身分 (Execute as)：我 (Me, bkchojob@gmail.com)
 *        - 誰可以存取 (Who has access)：所有人 (Anyone)
 *   5. 複製產生的 `/exec` 結尾網址，設定為 GitHub Secrets 與 Streamlit Secrets 的 `GSHEET_WEBHOOK_URL`，
 *      並將 Token 設定為 `GSHEET_WEBHOOK_TOKEN`。
 */

// 預設驗證金鑰（建議替換為您自訂的高強度隨機字串，應與 GSHEET_WEBHOOK_TOKEN 一致）
var DEFAULT_WEBHOOK_TOKEN = "CHANGE_ME_TO_YOUR_SECRET_TOKEN";

// 固定單一目標工作表名稱（不每日新增分頁、不每日新增檔案）
var DEFAULT_SHEET_NAME = "Layer4_Daily_Log";

// 固定 25 個輸出欄位順序 (A ~ Y)
var EXPECTED_COLUMNS = [
  "as_of_date",
  "ticker",
  "company_name",
  "sector",
  "industry",
  "action_status_badge",
  "vcp_score",
  "vcp_badge",
  "last_contraction_pct",
  "vol_dryup_pct",
  "adr_20_pct",
  "dist_to_ema21_pct",
  "pivot_price",
  "dist_to_pivot_pct",
  "close",
  "ema_21",
  "ema_50",
  "composite_score",
  "rs_percentile",
  "group_rs_percentile",
  "industry_rank_str",
  "stop_loss_price",
  "risk_pct",
  "target_price",
  "tv_url"
];

/**
 * 健康檢查端點（瀏覽器直接打開 /exec 網址時可確認部署正常運作）
 */
function doGet(e) {
  return _jsonResponse({
    ok: true,
    service: "USStockVCP Layer4_Daily_Log Webhook",
    default_sheet: DEFAULT_SHEET_NAME,
    status: "ready"
  });
}

/**
 * 接收 GitHub Actions / Streamlit POST 過來的 Layer 4 選股結果，
 * 執行同日 (as_of_date) 冪等去重 (Idempotent Append) 後附加至底部。
 */
function doPost(e) {
  var lock = LockService.getScriptLock();
  try {
    lock.waitLock(30000);
  } catch (lockErr) {
    return _jsonResponse({
      ok: false,
      error: "Could not acquire script lock within 30s: " + lockErr
    });
  }

  try {
    if (!e || !e.postData || !e.postData.contents) {
      return _jsonResponse({ ok: false, error: "Empty POST request body." });
    }

    var payload = JSON.parse(e.postData.contents);

    // 1. 驗證 Webhook Token（優先讀取指令碼屬性 WEBHOOK_TOKEN，否則使用 DEFAULT_WEBHOOK_TOKEN）
    var expectedToken = _getExpectedToken();
    var incomingToken = String(payload.token || "").trim();
    if (expectedToken && incomingToken !== expectedToken) {
      return _jsonResponse({ ok: false, error: "Unauthorized: Invalid GSHEET_WEBHOOK_TOKEN." });
    }

    var sheetName = String(payload.sheet_name || DEFAULT_SHEET_NAME).trim() || DEFAULT_SHEET_NAME;
    var asOfDate = _normalizeDateStr(payload.as_of_date, "UTC");
    if (!asOfDate) {
      return _jsonResponse({ ok: false, error: "Missing or invalid 'as_of_date' in payload." });
    }

    var headerCols = Array.isArray(payload.columns) && payload.columns.length > 0
      ? payload.columns
      : EXPECTED_COLUMNS;
    var numCols = headerCols.length;
    var incomingRows = Array.isArray(payload.rows) ? payload.rows : [];

    // 2. 取得目標試算表與工作表（若綁定於試算表內直接使用 getActiveSpreadsheet，亦支援指令碼屬性 SPREADSHEET_ID）
    var ss = _getTargetSpreadsheet();
    var tz = ss.getSpreadsheetTimeZone() || "Asia/Taipei";
    var sheet = ss.getSheetByName(sheetName);
    if (!sheet) {
      sheet = ss.insertSheet(sheetName);
    }

    // 3. 若工作表為空白，初始化第 1 列標題並凍結首列
    if (sheet.getLastRow() === 0) {
      sheet.getRange(1, 1, 1, numCols).setValues([headerCols]);
      sheet.getRange(1, 1, 1, numCols).setFontWeight("bold");
      sheet.setFrozenRows(1);
    }

    // 4. 冪等去重（Idempotent Deduplication）：掃描既有資料，移除相同 as_of_date 的舊列（含休市日重跑防呆）
    var removedCount = 0;
    var lastRow = sheet.getLastRow();
    if (lastRow >= 2) {
      var rawColA = sheet.getRange(2, 1, lastRow - 1, 1).getValues();
      var dispColA = sheet.getRange(2, 1, lastRow - 1, 1).getDisplayValues();

      // 由下往上合併連續區塊刪除，兼顧效能並完整保留儲存格格式與篩選器
      var blockEnd = -1;
      for (var i = rawColA.length - 1; i >= 0; i--) {
        var sheetRowNum = i + 2; // 1-based row number (Row 2 起算)
        var normRaw = _normalizeDateStr(rawColA[i][0], tz);
        var normDisp = _normalizeDateStr(dispColA[i][0], tz);
        var isMatch = (normRaw === asOfDate) || (normDisp === asOfDate);

        if (isMatch) {
          removedCount++;
          if (blockEnd === -1) {
            blockEnd = sheetRowNum;
          }
        } else if (blockEnd !== -1) {
          var blockStart = sheetRowNum + 1;
          sheet.deleteRows(blockStart, blockEnd - blockStart + 1);
          blockEnd = -1;
        }
      }
      if (blockEnd !== -1) {
        sheet.deleteRows(2, blockEnd - 2 + 1);
      }
    }

    // 5. 將本次新紀錄標準化長度後附加至工作表底部
    var normalizedRows = [];
    for (var r = 0; r < incomingRows.length; r++) {
      var src = Array.isArray(incomingRows[r]) ? incomingRows[r] : [];
      var rowArr = [];
      for (var c = 0; c < numCols; c++) {
        rowArr.push(c < src.length && src[c] !== null && src[c] !== undefined ? src[c] : "");
      }
      normalizedRows.push(rowArr);
    }

    if (normalizedRows.length > 0) {
      var appendStartRow = sheet.getLastRow() + 1;
      var targetRange = sheet.getRange(appendStartRow, 1, normalizedRows.length, numCols);
      // 將 A 欄 (as_of_date) 設為純文字格式，避免試算表自動轉型造成時區偏移
      sheet.getRange(appendStartRow, 1, normalizedRows.length, 1).setNumberFormat("@");
      targetRange.setValues(normalizedRows);
    }

    SpreadsheetApp.flush();

    return _jsonResponse({
      ok: true,
      sheet_name: sheetName,
      as_of_date: asOfDate,
      removed_count: removedCount,
      appended_count: normalizedRows.length,
      total_rows: Math.max(0, sheet.getLastRow() - 1)
    });
  } catch (err) {
    return _jsonResponse({
      ok: false,
      error: String(err && err.stack ? err.stack : err)
    });
  } finally {
    lock.releaseLock();
  }
}

function _getExpectedToken() {
  var propToken = PropertiesService.getScriptProperties().getProperty("WEBHOOK_TOKEN");
  if (propToken !== null && String(propToken).trim() !== "") {
    return String(propToken).trim();
  }
  var fallback = String(DEFAULT_WEBHOOK_TOKEN || "").trim();
  if (fallback === "CHANGE_ME_TO_YOUR_SECRET_TOKEN") {
    return fallback;
  }
  return fallback;
}

function _getTargetSpreadsheet() {
  var propId = PropertiesService.getScriptProperties().getProperty("SPREADSHEET_ID");
  if (propId && String(propId).trim() !== "") {
    return SpreadsheetApp.openById(String(propId).trim());
  }
  var active = SpreadsheetApp.getActiveSpreadsheet();
  if (!active) {
    throw new Error(
      "找不到綁定的 Google 試算表。請從目標 Google Sheet 的「擴充功能 -> Apps Script」建立此腳本，或在指令碼屬性設定 SPREADSHEET_ID。"
    );
  }
  return active;
}

/**
 * 將 Date 物件或各種日期字串（如 2026-12-29、2026/12/29、2026/12/9）統一正規化為 YYYY-MM-DD
 */
function _normalizeDateStr(val, tz) {
  if (val === null || val === undefined || val === "") {
    return "";
  }
  if (Object.prototype.toString.call(val) === "[object Date]" && !isNaN(val.getTime())) {
    return Utilities.formatDate(val, tz || "Asia/Taipei", "yyyy-MM-dd");
  }
  var s = String(val).trim();
  var m = s.match(/^(\d{4})[\/\-](\d{1,2})[\/\-](\d{1,2})/);
  if (m) {
    var yyyy = m[1];
    var mm = ("0" + parseInt(m[2], 10)).slice(-2);
    var dd = ("0" + parseInt(m[3], 10)).slice(-2);
    return yyyy + "-" + mm + "-" + dd;
  }
  return s;
}

function _jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
