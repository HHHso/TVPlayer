# 📺 TVPlayer — 電視模式萬用影片播放器

一款專為 Windows 桌面打造的 **Apple TV (tvOS) 風格沉浸式影音播放系統**。  
只要貼上 **Bilibili（單片、分P、合集、`b23.tv` 短網址）** 或 **YouTube（單片、播放清單）** 網址，即可像看電視一樣自動連播、智慧記憶觀看進度，並透過原生瀏覽器保留登入狀態與擴充插件。

---

## ⬇️ 直接下載（Windows 免安裝版）

不想安裝 Python 環境？直接下載打包好的執行檔即可使用：

1. 前往本專案的 **[Releases（最新發行版本）](https://github.com/HHHso/TVPlayer/releases/latest)** 頁面。
2. 下載最新版本的壓縮檔（`TV電視播放器_v1.0.0.zip`）或單檔執行檔（`TV電視播放器.exe`）。
3. 解壓縮後直接雙擊 **`TV電視播放器.exe`** 即可啟動（若 Windows 跳出 SmartScreen 提醒，點「其他資訊 → 仍要執行」即可）。

> 💡 建議電腦已安裝 **Microsoft Edge**（Windows 內建）或 **Google Chrome**，以獲得最佳高畫質解碼體驗。

---

## ✨ 核心特色

- **🎬 Apple TV 風格電影級介面**
  - 深藍黑沉浸式 Hero Banner 主視覺、橫向 16:9 海報卡片列、平滑滑動式模式選擇器（Segmented Control）與浮動控制中心。
  - 支援高 DPI 清晰字體渲染，並提供「主首頁」與「置頂極簡遙控器」雙視圖切換。
- **📡 像看電視一樣自動連播**
  - 透過 Playwright 驅動本機 **Microsoft Edge / Google Chrome** 完整支援 H.264/AAC 高畫質編碼。
  - 自動排除片頭廣告不計入進度；正片觀看達 **90%** 自動標記已看，播畢後自動接續下一集。
- **🔀 三種獨立記憶播放模式**
  - **不重複隨機**：看過的不再抽到，全部看完自動重置進入新一輪。
  - **完全隨機**：每次從整個清單隨機抽取。
  - **順序播放**：依清單順序連播，下次啟動自動接續上次進度。
  - 每個清單、每種模式的觀看紀錄完全獨立，依 `平台:影片ID:分P` 記錄，日後新增網址或重排清單不會錯亂。
- **🔍 多來源合併與智慧集數檢查**
  - 支援單一清單貼入多個網址並自動合併、依標題集數連續排序（例如 1–200 集自動銜接 201–353 集）。
  - 內建集數異常檢查報告，自動標示**缺集、重複集數、多集合一、非正片項目（OP/ED/花絮）**，並支援一鍵排除不播。
- **🔑 保留帳號登入與瀏覽器擴充插件**
  - 採用持久化設定檔（`browser_profile/`），登入 Bilibili / YouTube 一次即可永久保存高畫質與會員狀態。
  - 支援直接從 **Edge / Chrome 官方擴充商店**安裝擋廣告、字幕或畫質插件。

---

## 🛠️ 使用技術

- **介面框架**：Python 3.11+ / Tkinter / ttk（支援 Windows 原生深色標題列與高 DPI）
- **清單解析**：`yt-dlp` + Bilibili 公開稿件 API（僅讀取集數中繼資料，不下載影片）
- **播放與偵測**：`Playwright`（持久化 Chromium Context，優先呼叫 Edge / Chrome）
- **打包工具**：`PyInstaller`（附自動備份／還原使用者資料的一鍵打包腳本）

---

## 🚀 從原始碼執行（開發者）

### 1. 複製專案並建立虛擬環境

```bash
git clone https://github.com/你的帳號/TVPlayer.git
cd TVPlayer
python -m venv .venv
.\.venv\Scripts\activate
```

### 2. 安裝相依套件

```bash
pip install -r requirements.txt
```

> **提示**：程式預設會直接呼叫 Windows 內建的 **Microsoft Edge** 或 **Google Chrome**，通常不需額外執行 `playwright install`。

### 3. 啟動程式

```bash
python main.py
```

---

## 📦 自行打包成獨立 `.exe` 應用程式

若希望自行打包成 Windows 執行檔（免開終端機或 PyCharm），直接執行專案內附的打包腳本即可：

```bash
python build_exe.py
```

- 腳本會自動檢查套件並將相依模組完整打包至 `dist/TV電視播放器/`。
- 重新打包時會**自動保護並還原**既有的 `tv_player_data.json`（觀看紀錄）與 `browser_profile/`（登入狀態與插件）。
- 打包完成後，對 `dist\TV電視播放器\TV電視播放器.exe` 按右鍵 → **傳送到 → 桌面（建立捷徑）** 即可使用。

---

## 🎨 選用視覺強化

- **推薦字體**：於 Windows 安裝免費的 [Inter](https://fonts.google.com/specimen/Inter)（英文／數字／時鐘）與 [Noto Sans TC](https://fonts.google.com/specimen/Noto+Sans+TC)（繁體中文），重開程式即自動套用（未安裝時會自動退回系統內建字體）。
- **本地封面圖支援**：若未來需啟用清單本地封面圖模糊背景，可選裝 `pip install pillow`。

---

## 📁 專案結構

```text
TVPlayer/
├── main.py              # 主程式（UI、清單解析、資料管理與 Playwright 播放引擎）
├── build_exe.py         # PyInstaller 一鍵自動打包腳本（含個人資料保護機制）
├── requirements.txt     # Python 相依套件清單
├── .gitignore           # 排除登入資料、觀看紀錄、虛擬環境與打包輸出
└── README.md            # 專案說明文件
```

> ⚠️ **隱私提醒**：執行程式後自動產生的 `browser_profile/`（含網站登入 Cookie）與 `tv_player_data.json`（個人觀看紀錄）皆已透過 `.gitignore` 排除，請勿手動上傳至公開倉庫。
