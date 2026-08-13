# Router Web & Label Verification Tool V1.0.12

本工具以 Router Web GUI 擷取結果為基準，使用 Camera、Barcode、QR Code、OCR 或人工輸入取得底殼標籤資料，逐欄比對 Model、Serial Number 與 LAN MAC。

## 主要流程

1. 輸入 Router IP、Protocol、Username、Password。
2. 按「登入並抓取 DUT 資料」。
3. 選擇 Camera，啟動 Camera 並視需要啟用自動對焦。
4. 按「擷取標籤 OCR/條碼」，確認或人工修正標籤欄位。
5. 按「執行比對」。
6. 按「儲存 Excel 與證據」。

判定包含 PASS、FAIL、REVIEW。資料缺失或格式無效時不會誤判 PASS，而會進入 REVIEW。

## GitHub 編譯

將全部檔案上傳至 Repository 根目錄，進入 Actions，執行 `Build Router Label Verification Tool`。下載 Artifact：`Router_Label_Verification_Tool_V1.0.12_Windows`。

原始碼 Repository 不需要上傳 Tesseract-OCR；GitHub Actions 會在編譯時自動安裝並放入發布 ZIP。

## 輸出

- 每日 Excel：`Router_Label_Verification_YYYYMMDD.xlsx`
- 每次檢驗證據：`runs/YYYYMMDD_HHMMSS/`
- `execution.log`
- `test.log`
- `debug.log`
- `status_page.html`
- `label_capture.jpg`
- `result.json`

## 第一版比對欄位

- Device Name / Model
- Serial Number
- LAN MAC Address

後續 Web GUI 頁面與欄位應以獨立 Parser 模組擴充，不需改寫 Camera 與比對核心。


## V1.0.12 GitHub build fix
- Add `pytest.ini` so `app` and `router_oqc` are importable during test collection.
- Set `PYTHONPATH` to the repository root in GitHub Actions.
- Replace invalid Windows wildcard `py_compile` usage with `python -m compileall`.
- Run tests through `python -m pytest` and preserve the real exit code after `Tee-Object`.


## OCR Runtime
正式 GitHub Artifact 會自動包含 `Tesseract-OCR`。程式依序搜尋 EXE 旁的 Runtime、Program Files 與 Windows PATH，不需要使用者自行安裝或修改 PATH。


## V1.0.12 Barcode Scanner
Use a USB HID keyboard-mode scanner configured with Enter suffix. Open the Barcode Scanner tab, click Start, scan all codes, then click Complete and Parse. Model is record-only when absent; mismatches produce WARN.

## V1.0.12 GPON SN 固定演算法核對

GPON SN 預期值由 Web GUI 的 LAN MAC 推算：

```text
Expected GPON SN = 434D5444 + LAN MAC 後 8 碼
```

例如：

```text
Web LAN MAC       1C:64:99:AF:B4:07
MAC 去除分隔符    1C6499AFB407
MAC 後 8 碼       99AFB407
Expected GPON SN  434D544499AFB407
```

Label GPON SN 可由 Barcode Scanner、Camera 條碼或手動輸入取得。比對採正規化後完全一致，不使用模糊比對。


## V1.0.12 新增
- `/admin/wlmlobasic.asp`：解析 2.4G/5G SSID
- `/admin/wlwpa.asp`：解析並 Base64 解碼 WPA Key
- SSID/WPA Key/GPON SN 比對
- Camera 即時自動辨識
- 欄位連續兩次 PASS 後 LOCK，不再被後續畫面覆蓋
- 全部必要欄位 LOCK 後自動儲存
- WPA Key 僅顯示遮罩、長度及 Hash


## V1.0.12 WAN Default Check
預設檢查欄位：
- Interface
- VLAN ID
- Connection Type
- Protocol

不納入預設比對：
- IP Address
- Gateway
- Status

Profile：
`config/wan_default_grg4297u.json`


## V1.0.12 S/N Password Auto Login
1. 選擇 S/N/Admin Password Excel。
2. 設定 S/N 長度，預設 18。
3. 條碼槍刷入待測物 S/N 並送出 Enter。
4. 程式查找唯一 Admin Password。
5. 自動登入 Router 並抓取資料。
6. Web Serial Number 必須與掃描 S/N 相同。
7. 原有 Camera、Barcode、SSID、WPA、GPON、WAN 流程不變。

Password 不會寫入報告或 Log。


## V1.0.12 Configuration Tool Phase 1
The EXE now has two independent tabs. Verification Tool remains unchanged. Configuration Tool reads Factory PPPoE, previews and applies Bridge VLAN 160, then verifies readback and produces a separate report/log set. Hardware reset is required after testing.


## Release identity check
Source root: `Router_Label_Verification_Tool_V1.0.12_Configuration_Tool_Phase1`

GitHub artifact: `Router_Label_Verification_Tool_V1.0.12_Windows`


## V1.0.12 PON Status Check
After Router login, the tool automatically reads `status_pon.asp`.

Record-only fields:
- Temperature
- Voltage
- Rx Power
- Bias Current
- ONU State

Evaluated field:
- Tx Power using user-entered lower and upper limits.

Use **查看 PON Status / 設定 Tx 規格** to enter or update the Tx limits. Values are saved and reused on the next launch. All numeric values are displayed with two decimal places.


## V1.0.12 PON placement
PON Status Check is located under **Configuration Tool → PON Status Check**.

It is independent of Verification Tool:
- It does not run during Verification login/fetch.
- It does not affect Verification Overall.
- It creates a separate `PON_Status_Report_YYYYMMDD.xlsx`.
- It creates separate PON execution/test/debug logs.


## V1.0.12 PON Version Check
Configuration Tool → PON Status Check reads both PON optical status and OMCI version information.
OMCI information is record-only and is never written back to the Router.


## V1.0.12 OMCI layout
PON optical information is displayed on the left and OMCI information on the
right of the same PON Status Check screen.


## V1.0.12 cable-change recovery
After each LAN port test, the old Router session is closed. The tool waits for the
operator to move the RJ-45 cable, tolerates the expected network outage, then logs
in again through the new port. Cable-change timeouts no longer immediately abort
the full test.


## V1.0.12 LAN settings migration
Old LAN Port Check settings are upgraded automatically. Missing cable-change
parameters are added with safe defaults before the test starts, and startup
validation errors are written to the LAN run logs.


## V1.0.12 WLAN Setting
Configuration Tool now includes a WLAN Setting tab for the validated
Auto(DFS) → Channel 36 operation. The tool reads the current MLO Basic Settings,
calculates the Router form security flag, submits Channel 36, reads the page back,
and fails if any protected WLAN setting changed.


## V1.0.12 WLAN apply recovery
WLAN Apply now waits 10 seconds before the first read-back. A POST timeout is
classified as acknowledgement unknown rather than failure. The original session is
closed, a fresh session logs in, and the final result is decided from Channel 36
read-back plus the protected-setting side-effect check. The Channel 36 POST is never
repeated during recovery.


## V1.0.12 FQC Production Flow
The application now starts in an operator-oriented FQC Production Flow. Existing
Verification and Configuration pages remain available for engineering use. The
FQC flow combines automated and manual tests into one DUT session and produces a
single Final FQC Excel report.


## V1.0.12 A01 WAN Flow Fix
FQC A01 now calls the validated WAN parser/apply functions through a dedicated
service instead of inferring completion from the Configuration Tool `busy` flag.
Already-target Bridge VLAN160 units skip Apply and are verified by read-back.


## V1.0.12 FQC Session / Final Gate / Next DUT
Manual PASS/FAIL dialogs now keep action buttons visible in a fixed bottom bar. Formal Final Report generation uses a completion gate, and a saved report unlocks the new `開始下一台` production workflow while preserving station settings.
