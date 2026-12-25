# 安裝、操作與驗收

[回到專案首頁](../README.md) · [線上控制台](https://zhuang-smart-parking.onrender.com/) · [公開看板](https://zhuang-smart-parking.onrender.com/display)

## 本機模擬

只想體驗進出場時，用這個方式即可。請在乾淨的專案資料夾執行，勿帶入正式站的環境變數或資料庫。使用 Windows PowerShell 與 Python 3.12 以上版本。

```powershell
git clone https://github.com/Chuang-Chih-Hao/zhuang-smart-parking.git
Set-Location zhuang-smart-parking
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

若已下載 ZIP，解壓縮後在包含 `app.py` 的資料夾開啟 PowerShell，從建立虛擬環境那一步執行。開啟 [本機控制台](http://127.0.0.1:5000/) 或 [本機看板](http://127.0.0.1:5000/display)。全新本機資料庫預設使用 SIM。控制台免密碼，請只在本機使用。結束時按 Ctrl+C。

### 自動模擬

在 SIM 任一頁按上方 **「↩ 切回 HARDWARE」** 即可返回主控制台。此按鈕只切換頁面，不會清空模擬資料或向閘門發送指令。

直接開啟[線上 SIM](https://zhuang-smart-parking.onrender.com/sim/) 或 [本機獨立 SIM](http://127.0.0.1:5000/sim/)。這兩個網址各自使用所在主機的獨立模擬資料庫。同一主機上的 SIM 訪客共用場地。正式控制台選擇 SIM 時會前往獨立區，無須中斷 USB 連線。

1. 選白名單車牌，例如 ABC-1234。按「模擬進場」後，程式會模擬方向感測、白名單驗證、開閘、通行、停車與關閘。單獨驗證車牌不扣空位。
2. 在空場連續讓兩張不同車牌進入，依序分配 P1、P2，剩餘兩格。再選同一車牌進場會遭拒，不增加紀錄。
3. 從在場清單指定 P1 的車離場，P2 的車應保持原位。離場會更新原紀錄，包含停車格及停留時間。完成後可再次進場。
4. 若四格已滿，先讓一輛車離場。若有尚未結束的手動流程，先完成通行或清空 A、B，再使用自動按鈕。

### 手動感測器

1. 進場先觸發 A 外側，離場先觸發 B 內側。保持觸發，按「前往通道監控」，輸入啟用的車牌，依序驗證、開閘。可輸入 ABC1234 或 ABC-1234。
2. 按「完成模擬通行並記錄」，或回到「模擬進出場」觸發另一側，再依序清空兩側。完成後會自動更新車格、紀錄並關閘，不需再按車格一次。
3. 在「通道監控」或「模擬進出場」按 **取消本次通行**。驗證前、開閘後、觸發對側但尚未清空兩側時均可取消。系統會清空 A、B、撤銷授權並關閉模擬閘門，保留 P1 至 P4 與既有進出紀錄。未觸發對側就清空第一個感測器也會自動取消。閒置或通行已完成時按鈕停用，不能撤回已完成的通行。此功能不控制實體閘門。
4. 手動測試移車時，先清空對應車格，再觸發新車格。只有一張在場車牌待停妥時會自動綁定。沒有可辨識的車牌時顯示「手動占用」。
5. 「重設感測器」保留在場資料與既有車格，清除臨時感測及通行狀態。「刪除全部紀錄」會清除 SIM 在場紀錄及車格，保留白名單。「清空所有模擬資料」另會還原十組預設名單。線上模擬區為共用，重設前請確認沒有其他人正在操作。

SIM 停用車牌後會禁止通行。若已在場，請先在模擬白名單重新啟用再離場。獨立 SIM 不提供裝置操作、模式切換或實機鏡頭控制。實機的車牌配對由 USB 程式獨立處理。

## Windows 與實體模型

實體啟動會驅動 SG90。請先確認車道及閘桿活動範圍清空、有人看管，並關閉 Thonny 或其他占用 COM5 的程式。已在執行的電腦不必重開第二份程式。現有接線見[首頁 GPIO 表](../README.md#硬體與-gpio-接線)。

### 環境準備

- Windows 需具備 Python、Tkinter、Tesseract OCR 及英文辨識資料。程式預設讀取 `C:\Program Files\Tesseract-OCR\tesseract.exe`。
- 將已安裝 MicroPython 的 ESP32 與 C270 接上 USB。原模型使用 COM5 和 DirectShow 索引 1。若移植到其他電腦，先核對裝置與程式設定。
- 雙向 USB 程式預設連向專案正式站。重建自己的站台時，請先將 [parking_bridge.py](../parking_bridge.py) 的 `REMOTE` 改成自己的 HTTPS 網址，並在該站設定 `DEVICE_TOKEN`。不要把憑證放入 Git。沒有裝置憑證也能執行本機模擬及離線測試。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
.\.venv\Scripts\python.exe device_setup.py
```

在本機對話框輸入與自己站台一致的裝置憑證。憑證透過 Windows DPAPI 保存在目前使用者的電腦上。控制台免密碼不代表裝置可省略驗證。

### 手持鏡頭與車牌測試

在有人看管時，雙擊 [手持實測.cmd](../手持實測.cmd)，或執行下列指令。

```powershell
.\.venv\Scripts\python.exe -B -u handheld.py --supervised
```

1. 等待控制台顯示 ESP32 已連線，並確認閘門待命及白名單同步完成。
2. 在「手持鏡頭測試」按「開啟測試視窗」。視窗出現在連接 C270 的電腦，可拖移及縮放。
3. 用 C270 對準圖片，再觸發 A。十張車牌每輪洗牌一次，在車道空閒時按空白鍵換圖。F2 選取在場車牌，用於重複入場測試。
4. 關閉視窗只會隱藏圖片，背景 OCR 和 USB 仍會運作。若要停止程式，待閘門已關、A 和 B 都清空後，在視窗按 Esc。

[Render啟動.cmd](../Render啟動.cmd) 是固定使用 AMH-8306 圖片的另一種實機啟動方式。這個模式仍會驅動閘桿，請勿與手持程式同時執行。

### 現場驗收順序

| 操作 | 預期結果 |
| --- | --- |
| 用啟用的 AMH-8306 觸發 A，通過 B 後清空兩側 | 記錄一次進場 |
| 120 秒內停入 P1，讓訊號穩定至少 0.7 秒 | 總覽 P1 顯示 AMH-8306 |
| 再用同一車牌要求進場 | 提示重複進入，不核發授權 |
| 用未列入名單的 AZR-6072 要求進場 | 提示非白名單，不核發授權 |
| 關閘且沒有其他車等待停妥時，將車從 P1 移至 P3 | 紀錄顯示 P1 → P3，在場數不增加 |
| 清空 P3 後，120 秒內通過 B、A 並清空兩側 | 配對離場，之後該車可再次申請入場 |

若兩車同時移動或無法判斷車牌，請先核對現場，再到「進出紀錄」人工配對。「刪除全部紀錄」會解除現有在場限制，實體模式還會同步清除電腦端通行紀錄。日常示範不需要執行此操作。

## 重跑測試

以下指令都在專案根目錄執行。完整測試使用上述 Windows 套件及 Tesseract，不需實體裝置或正式憑證。

```powershell
.\.venv\Scripts\python.exe -B -m pytest tests test_auto.py test_bridge.py test_duplex.py test_handheld.py test_spots.py -q
.\.venv\Scripts\python.exe -B "莊停車場_USB整合版\ZhuangUSB\tests\test_gate.py"
.\.venv\Scripts\python.exe -B verify_usb.py
```

- 第一行執行網站、USB 模擬、車格追蹤和手持鏡頭測試。只驗證網站時，可安裝 `requirements.txt` 和 `pytest` 後執行 `python -m pytest tests -q`。
- 第二行在電腦模擬板端狀態機。Windows 略過限 Unix 使用的虛擬序列埠測試。
- 第三行逐張比對辨識結果與 PNG 檔名、白名單判斷，再檢查空白圖。成功時最後會顯示 `OCR PASS`。請勿加上實機參數。

## 重建網站

[render.yaml](../render.yaml) 定義網站啟動方式。Render 執行 `pip install -r requirements.txt` 後，由單一 Gunicorn worker 載入 `app:app`。健康檢查使用 `/healthz`。

正式站設 `APP_ENV=production`，由平台管理 `SECRET_KEY`、`DEVICE_TOKEN`、`CAMERA_TOKEN`。既有部署範本保留 `ADMIN_PASSWORD` 欄位供受保護模式使用，目前公開控制台不要求輸入。若需長期保存紀錄，請設定持久化的 `DATABASE_URL`。未配置時，網站使用 SQLite，重新部署可能遺失資料。

獨立模擬區使用 instance/simulation.db，與主站資料庫分離。重新部署時暫存資料可能重設。
