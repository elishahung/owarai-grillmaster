# Owarai GrillMaster

下載日本綜藝節目，生成繁體中文 SRT / ASS 字幕方便個人使用識讀

![](docs/images/tui.png)
![](docs/images/image1.jpg)

截至目前已翻譯 [1020 個項目](https://space.bilibili.com/277428027/upload/video)，流程算滿穩定。

## 說明

- 目標是 one shot 即可直接觀看，不想校準 (避免被暴雷)
- 只有 ASR 計費：Azure MAI-Transcribe-2 $0.10 美元／小時（開了 `proofread_watch_clip` 另有 ElevenLabs Scribe v3 與 Meta Muse，一次最終校對約 $0.02）。一集 20 多分鐘節目從下載到輸出字幕約 35 分鐘
- 設定偏好都是個人主觀，如需修改請自行 fork
- 更詳細說明請查看以下或直接把這個 repo 丟給你的 agent
  - [心得1](https://www.bilibili.com/video/BV1ZwRQB5ETf)
  - [心得2](https://www.bilibili.com/video/BV1X5bu6REDU)  
  - [心得3](https://www.bilibili.com/video/BV1Fw466EENG)

## 模型

經過各種嘗試，覺得以下方式最合適

- **ASR**：`Azure MAI-Transcribe-2`（時間軸不會在吵雜段落被拉長或疊在一起、說話者分得出附和與快速對答）；`ElevenLabs Scribe v3` 只在最終校對的 `watch_clip` 當第二次聽寫
- **翻譯**：`Gemini` 系列最能抓住日本綜藝的韻味，且是全模態可讀音檔
- **潤飾**：交給 `GPT` / `Claude`，修飾 `Gemini` 輸出，並且會更願意調用工具去上網查詢、截圖驗證字句

## 流程
先對整部片做一份簡報（人物、專有名詞、梗的譯法、語氣），再把字幕切塊平行翻譯。翻譯時會參考音檔，模型也能透過自帶的 MCP 工具（`get_frames`）自己挑時間點截圖，辨識人物、場景與畫面上的文字

```
下載影片 → 語音辨識 → 揭曉切點（可選）→ 全片簡報 → 分塊翻譯 → 潤飾 → 名詞校對 → 最終審閱（可選）→ 輸出 ASS + SRT → 字卡翻譯（可選）→ 歸檔（可選）→ 燒錄字幕（可選）
```

## 安裝

需要 Python 3.13+、FFmpeg（加入 PATH）、uv，以及登入好的 agent CLI（`gemini`、`agy`、`codex`；Claude 走內建的 SDK；`gemini` 的 Code Assist 登入需要環境變數 `GOOGLE_CLOUD_PROJECT`）

> Antigravity 有 Token 用量較高，以及尺度審查較嚴格而拒絕翻譯的問題。而 Gemini CLI 有 Gemini 3.1 Pro 常常會 429 錯誤 (負載過高) 問題。

```bash
uv sync
uv tool install --editable .   # 把 grill 裝到 PATH
```

要用字卡翻譯的話改用 `uv sync --extra telop`（多裝 GPU 文字辨識套件），並安裝 [Noto Sans CJK TC](https://github.com/notofonts/noto-cjk/tree/main/Sans/OTF/TraditionalChinese) 的 `NotoSansCJKtc-Medium.otf` 與 `NotoSansCJKtc-Bold.otf`（蓋在原文上的譯文用這套黑體；沒裝不會報錯，但字會變成別的細體）

或者把 `bin/` 加到 PATH，用 `bin/grill.bat` 執行 repo 內 `.venv` 的 `grill`（`bin/` 只放這個啟動器；`scripts/` 是開發工具，不要加進 PATH）。啟動器留在你下指令的目錄執行，並把 `GRILL_HOME` 設成 repo 根目錄，所以 manifest、`--out` 這類相對路徑以你所在的目錄為準

`grill` 會從目前目錄往上找 `grill.toml`，找不到就用 `GRILL_HOME` 指定的目錄；`projects/` 與 `.env` 都放在 `grill.toml` 旁邊。用 `uv tool install` 在其他目錄執行時，把 `GRILL_HOME` 設成 repo 根目錄即可

`grill doctor` 可以檢查 FFmpeg、各 agent CLI、Claude 登入與 `grill.toml` 是否就緒

## 使用方式

```bash
grill <影片 ID 或 URL> [翻譯提示]
```

翻譯提示可省略；影片標題與說明會自動帶入，翻譯提示是額外補充（例如 bilibili 標題太隱晦時）。已存在的專案在 pre-pass 跑完前仍可補上提示

```bash
grill BV18KBJBeEmV
grill BV1CakEBaEJp "華大千鳥 - 全力100萬 - 間諜 1/7"

# 只處理一段（完整影片仍會下載）
grill BV18KBJBeEmV --start 0 --to 5:00

# 跑到某個 stage 就停
grill BV18KBJBeEmV --break-after asr

# 太長的影片：下載後平均切成四段，變成四個專案依序翻譯；中途失敗就重打同一行
grill BV18KBJBeEmV "翻譯提示" --parts 4

# 同上，但自己指定切點（以下載後的影片時間為準），可以給多個
grill BV18KBJBeEmV --split-at 47:12,1:20:00

# 依序處理多集，前一集的譯名會帶到下一集；中途失敗會印出接續的指令
grill serial ep100001 ep100002 ep100003

# 重新燒錄已完成的專案（本機專案可用 ID；已歸檔的請用歸檔資料夾）
grill package <專案 ID 或資料夾>

# 歸檔失敗時只重做歸檔（之後再對歸檔資料夾執行 grill package）
grill archive <專案 ID>

# 從某個 stage 起重跑（清掉該 stage 及之後的結果）；--only 只清單一 stage；只限本機專案
grill reset <專案 ID> --from refine

# 查看專案進度、模型與成本
grill status [專案 ID]
```

其他選項：`--cover`（產生封面）、`--date-research`（查不到播出日時上網找）、`--proofread`（名詞校對後再用另一個模型做最終校對，修正字幕與 briefing）、`--telop` / `--no-telop`（強制開／關字卡翻譯，蓋過 `[features]` 與節目設定）、`--notes` / `--no-notes`（強制開／關譯者註，同上）、`--chat`（翻譯 YouTube 聊天室並燒進畫面，`--chat-layout side|overlay|none`）、`--remix [素材池]` / `--no-remix`（強制開／關 remix，蓋過節目設定）、`--no-trim`（打包時保留來源開頭的 3 秒，預設會切掉）、`--parent <專案資料夾>`（不帶值時，從最近十天處理完的 archived 專案中搜尋挑選）。完整說明見 `grill --help`

可以同時開多個 `grill` 處理不同影片：每個 agent 工具伺服器都是各自獨立的子行程，互不衝突；同一個 ID 同時只能有一個 `grill` 在處理，第二個會直接報錯

## 設定

### `grill.toml`

複製 `grill.example.toml` 成 `grill.toml`（不進 git），每個鍵都有註解。檔案第一行 `#:schema ./grill.schema.json` 讓 Taplo / Even Better TOML 檢查格式並補全鍵名；修改設定格式後用 `uv run poe schema` 重新產生 schema

```toml
[paths]
archive = 'NAS:\video\ai'          # stage 完成後的歸檔位置（打包前）
package = 'NAS:\video\package'     # 燒錄字幕後的成品位置

[agents.models]                     # 每個 agent 步驟各自的模型，全部必填，格式為 backend/model[/effort][/fast]（fast 僅 codex，較快但耗更多額度）
prepass = "agy/gemini-4-neon/high"  # backend：gemini、agy、claude、codex（agy 與 gemini 能聽音檔）
chunk = "agy/gemini-4-neon/high"
repair = "codex/gpt-6.2-sol/high"   # prepass／chunk 驗證失敗時的無音檔修補
reveals = "codex/gpt-6.2-sol/ultra"
refine = "codex/gpt-6.2-sol/ultra"
glossary = "codex/gpt-6.2-sol/ultra"
proofread = "claude/claude-opus-5-5/high"  # 最終校對（--proofread）
telop = "codex/gpt-6.2-sol/high"    # 字卡（--telop）
notes = "claude/claude-opus-5-5/high"      # 譯者註（--notes）
date_research = "codex/gpt-6.2-sol/high"   # 播出日期查證，需要能搜尋網路
chat_translate = "codex/gpt-6.2-sol/high"  # 聊天室（--chat）
cover = "codex/gpt-6.2-sol/high"    # 封面，需要能生圖的 codex

[watch_clip]                        # 最終校對的看片工具：發話由 ElevenLabs Scribe v3 聽寫（按音訊時長計費），字卡與場景由 Meta Muse 讀（按 token 計費）
speech = true                       # false 為不聽寫發話
model = "muse-spark-1.3-contributor"
effort = "high"

[features]
cover = true                        # 產生風格化封面
date_research = true                # 查不到播出日時上網找
reveals = true                      # 揭曉處切開字幕，避免提早暴雷
proofread = true                    # 名詞校對後再跑最終校對（同 --proofread）
proofread_watch_clip = true         # 讓最終校對能請 watch_clip 看可疑段落（發話、畫面字幕、場景）
telop = false                       # 字卡翻譯（同 --telop）；也可以對特定節目另外開或關，見下方節目設定
notes = false                       # 譯者註：在畫面頂部補充台灣觀眾不知道的梗、時事與典故（同 --notes，節目可另外開關）
```

已完成的專案可以用 `grill notes <專案資料夾>` 補上譯者註；`grill notes <專案資料夾> --probe` 不查資料，只列出模型會挑哪些詞、為什麼，用來調整「要不要註」的判斷。字幕、字卡翻譯與譯者註會合併成影片旁的 `video.cht.ass`

其他可調參數（切塊大小、併發數、抽圖頻率、remix 素材池等）請見 `grill.example.toml`。併發數 `[agents] max_concurrent` 預設 10，是每個 `grill` 行程各自的上限。字卡掃描 `[telop] max_concurrent_scans` 預設 4，則是所有 `grill` 行程合計的上限，超過的會排隊；每個掃描約用 6 GB VRAM，顯卡較小時請調低

字卡譯文遇到表格、排行榜或反覆出現的字時，預設會用原本的底色蓋在原字上；不想要這種融入效果時，把 `[telop] plates` 設為 `false`，或在指令加 `--no-telop-plates`，譯文就一律放在字卡旁邊。切換後重新 `grill package` 即可，不用重選字卡

### 節目設定

`[programs.series."<系列名>"]` 或 `[programs.channel."<頻道名>"]` 依節目系列或頻道設定規則。下載時會自動為新出現的名稱加上空白區段，之後手動編輯：

- `remix`：`true` 打包一律用 remix（素材池是 `package.remix_pool`）、`false` 一律不用；不寫就不用。系列優先於頻道，`--remix` / `--no-remix` 又優先於兩者
- `inserts`：打包時要附上的素材（對應 `[[package.inserts]]`）
- `telop`：`true` 一律做字卡翻譯、`false` 一律不做，不管 `[features] telop`；不寫就照 `[features]`。系列優先於頻道，`--telop` / `--no-telop` 又優先於兩者
- `telop_plates`：`true` 讓字卡譯文蓋在原字上（融入原版面）、`false` 一律放在字卡旁邊，不管 `[telop] plates`；`--telop-plates` / `--no-telop-plates` 又優先
- `notes`：同 `telop`，對這個節目一律開或關譯者註
- `instruction`：給各步驟模型的額外指示，鍵為 `prepass`、`chunks`、`refine`、`glossary`、`proofread`、`telop`、`notes`；`common` 會加到上述每個步驟。頻道與系列都有設定時兩者都會帶入。`telop` 可以寫節目專屬的字卡慣例，例如「MEMO 字卡要標出是誰的筆記」

### `.env`

只放金鑰：

```env
ELEVENLABS_API_KEY=xxx              # Scribe：watch_clip 的發話聽寫
META_API_KEY=xxx                    # 只有開 proofread_watch_clip 才需要
AZURE_SPEECH_KEY=xxx                # Azure Speech 資源（MAI，ASR；需在支援 MAI-Transcribe 的地區，例如 westus）
AZURE_SPEECH_ENDPOINT=https://<資源名稱>.cognitiveservices.azure.com
```

## 輸出

每個專案在 `projects/<影片 ID>/`：

- `video.mp4`、`poster.jpg`、`cover.png`（有開封面時）
- `video.cht.ass`：套好樣式的繁中字幕，與影片同名，播放器會自動載入
- `video.cht.srt`：給不支援 ASS 的播放器
- `.subs/ja.srt`：日文原文字幕（`ja.official.srt` 為平台官方字幕，有才有）
- `project.json`：專案狀態與各 stage 完成紀錄
- `.work/NN_<stage>/`：各 stage 的中間產物與 agent session 紀錄
- `.logs/`：每次執行的 log 與事件紀錄

中間產物都放在點開頭的資料夾，Plex、Infuse 等媒體伺服器不會把其中的影片切片當成節目掃進去。歸檔時會刪掉 proofread `watch_clip` 工具的影片與音訊切片（回傳紀錄保留）。
