# Changelog

## V1.0.12 — Global Abort / Aborted Session Recovery
- Fix: 中止本台 FQC 現在會真正停止流程，而非只改 Session 狀態。
- Global abort + session generation invalidation，阻止 late callback 回寫/Advance。
- A03 LAN 執行中 Abort 會送出 stop_test。
- Overall 顯示 ABORTED；Abort 後可直接「開始下一台」。
- 新增 abort_record.json，保留中止 Step、時間、各測項狀態。
- 保留 execution.log / test.log / debug.log 追溯。


## V1.0.2
- 新增 GPON SN 固定演算法核對。
- 規則：`434D5444 + Web LAN MAC 後 8 碼`。
- Barcode Scanner/Camera/手動輸入皆可提供 Label GPON SN。
- 新增 GPON SN PASS/FAIL/REVIEW、Excel欄位、test/debug/execution紀錄。
- 核心 Router、Camera、OCR、SN、MAC、Model 邏輯維持不變。


## V0.2.0
- Fixed Tesseract runtime discovery after GitHub packaging.
- Added packaged-runtime and language-data integrity checks.
- Added OCR runtime logs and tests.
- Preserved Barcode operation when OCR is unavailable.

## V0.1.1
- Fixed GitHub pytest import path and Windows wildcard compile issue.

## V0.2.0
- Fixed GitHub Tesseract verification failure caused by Chocolatey PATH not refreshing in the current process.
- Added deterministic Tesseract runtime resolver and release integrity validation.

## V1.0.2
- Added PON Status Check.
- Records Temperature, Voltage, Rx Power, Bias Current and ONU State.
- Evaluates only Tx Power using configurable lower/upper limits.
- Formats all PON numeric values to two decimal places.

## V1.0.3 — A03 LAN Production Flow Live Status
- A03 now mirrors LAN1~LAN4 live state directly in FQC Production Flow Current Action.
- Cable-change prompt from LAN Port Check is shown on the home flow page.
- Current link/speed/duplex/Ping #1 and progress are shown without switching tabs.
- Existing Configuration Tool LAN Port Check engine is retained.

## V1.0.12 — Production Flow Improvement / Step Retest
- PON Tx Power default limits are 2~4 dBm and remain editable.
- Success/storage notifications use non-blocking 2-second auto-close notices; critical confirmations remain modal.
- Added Step Jump / single-step Retest after A01~C05 are complete.
- Retest keeps immutable Attempt History (e.g. FAIL -> PASS) and updates Final Result/Overall.
- Saved Final Report is synchronized in-place after Retest; Summary is updated and Attempt History is appended without duplicate rows.

## V1.0.12 — Phase-aware Retest / C04 Result Synchronization
- B04 completion now opens an A/B Retest Checkpoint before C01 Restore Default.
- At the checkpoint, A01~A05 and B01~B04 can be re-tested without waiting for Phase C.
- Entering Phase C requires operator confirmation because Restore Default changes the PON/WAN environment.
- After Phase C is complete, A/B Retest requires an explicit environment-recovery confirmation.
- Fixed active-Retest dispatch deadlock in Execute/Continue.
- Verification Tool Label comparison now automatically synchronizes C04 normal/retest result back to FQC Flow.
- C04 clears stale Verification rows before every new attempt.

## V1.0.12 — Scanner / Keyboard Operator UX + Fixed Action Area
- Manual PASS/FAIL dialog now focuses PASS when opened.
- Enter and keypad Enter select PASS; Escape selects Cancel.
- Added dialog close/re-entry guards so scanner Enter cannot reopen a second manual dialog.
- FQC Execute/Continue is ignored/disabled while a manual dialog is active.
- Overall / Final Report / Next DUT / Abort moved to a fixed bottom action area.
- Next DUT remains visible and becomes enabled after Final Report save or ABORT.
- V1.0.7 Phase-aware Retest and C04 automatic synchronization retained.

## V1.0.12 — Modal Guard / Fixed Retest Panel / Fixed Label Model
- Label Model is now fixed to GRG-4297u, read-only and visibly LOCKED.
- Camera/OCR can no longer overwrite Label Model.
- Fixed Label Model is formally compared with Web Model; mismatch = FAIL.
- Step Jump panel moved into its own fixed row and no longer gets clipped by long Current Action text.
- Added shared modal guard for FQC Yes/No flows to prevent Enter/scanner re-entry.
- C01 consumes Enter/KP Enter/Escape and cannot bypass the PON-fiber interlock.
- PASS Retest skips redundant Yes/No confirmation; FAIL/REVIEW/ERROR retain confirmation.

## V1.0.12 — C04 Deferred Review / Late PASS-FAIL Synchronization
- C04 REVIEW caused by incomplete label data is now non-terminal.
- C04 stays ACTION_REQUIRED and does not advance to C05 while label data is incomplete.
- A later fresh PASS/FAIL comparison automatically completes C04.
- Added same-DUT late synchronization for an already-completed legacy C04 REVIEW.
- Late synchronization does not create a fake Retest attempt or advance the normal flow again.
- If Final Report was already saved, late C04 synchronization updates the same report.
- V1.0.9 fixed Label Model / Modal Guard / fixed Retest panel are retained.

## V1.0.12 — Auto Final Report / Auto Next DUT
- Overall PASS at end of A01~C05 now automatically runs Final Gate and saves the FQC Final Report.
- Next DUT starts automatically only after report_saved/report_path verification succeeds.
- FAIL/REVIEW/ERROR never auto-next.
- Final Report save errors stop the auto transition and preserve the current DUT Session.
- A short 1.2-second PASS/report-saved status is shown before READY FOR NEXT DUT.
- Auto transition locks Execute/Retest/Final/Next controls to prevent duplicate operator/scanner callbacks.
- Retest or C04 late-sync that changes a completed DUT to PASS also supports auto final/auto next.
- Manual Final Report and Manual Next DUT controls remain as engineering fallback.

## V1.0.12 — Production Identity Guard / Verification Final Sync
- Added configurable S/N Range, MAC Range and MAC Step production checks.
- Identity Guard is configured in Configuration Tool > S/N & MAC Range.
- Duplicate S/N/MAC is INFO-only and never causes FAIL/REVIEW.
- Repeated DUT testing no longer requires the old duplicate-S/N confirmation gate.
- Duplicate counts use V1.0.12 Identity history plus legacy Label Verification reports.
- Identity Guard participates in FQC Overall and Final Gate; pending/failed identity checks block Auto Final PASS.
- FQC Final Report now includes Identity Guard columns and a dedicated Identity Guard sheet.
- Label Verification report now preserves Original result and synchronizes Final Overall/WAN after FQC Retest.
- Legacy Label Verification workbook headers are upgraded in place.
- Existing V1.0.11 Auto Final/Auto Next, V1.0.10 C04 Sync and prior protections are retained.
