# 後段 agent 步驟換模型：agy、codex ultra、Claude opus 的比較

日期：2026-12-10

## 結論

`grill.toml [agents.models]` 每個步驟都維持目前的設定：

| 步驟 | 目前設定 | 試過的候選 | 結果 |
|---|---|---|---|
| reveals | `codex/gpt-6.2-sol/ultra` | `agy/gemini-4-neon/high`、`claude/claude-opus-5-5/high` | 都不換：兩個候選都切得太少 |
| refine | `codex/gpt-6.2-sol/ultra` | agy | 不換：agy 幾乎只改格式 |
| glossary | `codex/gpt-6.2-sol/ultra` | agy | 不換：agy 只改了 2 塊 |
| telop | `codex/gpt-6.2-sol/high` | agy、codex ultra、Claude opus | 不換：agy 略差；ultra 和 Claude 與現況互有勝負，沒有明顯比較好 |
| notes | `claude/claude-opus-5-5/high` | agy、codex ultra | 不換：ultra 選題不穩定，agy 的證據無法查核 |

### agy（名探偵津田 1 集）

- **refine 和 glossary 不能換。** 同一份 chunk 輸出，codex ultra 的 refine 實質改了 142 塊，agy 只改了 27 塊，而且幾乎都是格式：誒→欸、重複詞上限、標點、刪多補的主詞。glossary 方面，codex 改了 33 塊，agy 只改了 2 塊。用 15 個明確的誤譯和專名錯誤來核對（見「agy：已知錯誤核對」）：codex 鏈修好 14 個；agy 鏈即使接上 Claude proofread，也只修好 10 個。漏掉的 5 個都是意思錯了，例如 #326「怖い」譯成「對」、#787「顔良くなってる」譯成「直覺變超準」。codex refine 另外還做了 100 多處對照畫面的補漏和潤飾，agy 鏈都沒有。
- **Claude proofread 補不回差距，反而工作變多。** proofread 在 agy 鏈上修了 9 塊外加 4 處 briefing，在 codex 鏈上只修了 2 塊。它補回的多半是 codex glossary 本來就會修的專名和字卡誤譯；refine 層級的語意錯誤，它不是沒發現，就是列為存疑但沒改（#208）。代價是 proofread 的 output 從 14.2k 增加到 25.8k，耗時從 183 s 增加到 287 s，watch_clip 從 $0.0049 增加到 $0.0120。
- **reveals：agy 少抓了將近一半。** codex 19 刀，agy 10 刀，其中 9 刀相同。codex 多出的 10 刀，用 agy 的切點重建 transcript 後全部沒切開，答案會和鋪陳擠在同一條字幕，例如「私、｜感謝祭のPもやってますんで」「南川さんは台湾に、そして津田さんは｜山梨ね」。agy 獨有的 1 刀（「で俺に報告したら」）不算揭曉。
- **telop 互有得失，agy 略差。** 兩邊都留的有 25 張，codex 獨有 10 張，agy 獨有 12 張。agy 多留的是說話反應字卡和地點標籤；codex 多留的是情節線索，例如駕照出生日、內心獨白大字卡、「10分後」。agy 還有兩個錯：把ホラン千秋譯成「霍蘭千秋」，和字幕的「賀蘭千秋」不一致；另外重譯了一行對白字幕已經出現的 LINE 訊息。
- **notes 選題相當，但 agy 的證據無法查核。** 兩邊都寫的有 4 則。agy 抽查的事實大致正確，《VIVANT》續篇播到 11 月這點甚至比 Claude 的「播出中」更準。但 agy 的 `evidence` 全是 `vertexaisearch.cloud.google.com/grounding-api-redirect/…` 轉址，看不出來源，連結也會失效。
- **額度：這 5 個步驟的 agy 用量約等於這集翻譯本身。** 合計 input 1.03M、output 216k（另有 10.4M cached）；這集 prepass 加 chunks 是 input 1.03M、output 306k。換算成 2026-11/12 一集 agy 用量的中位數（約 590k input、180k output），約為 1.75 集的 input、1.2 集的 output。總耗時 2,077 s，現行模型跑同樣幾段合計 1,207 s。

### codex ultra（telop 1 集、notes 5 集）

- **telop：和現行的 codex high 差不多。** ultra 選了 33 張，和 high 重疊 30 張，差的那幾張和重跑一次的雜訊差不多大。ultra 沒留駕照出生日、內心獨白大字卡、須浦履歷；多留了津田心聲字卡和製作人那句「弁当持っていっていいですよね？」，但也把節目固定的角落標題「芸能人たちが持ち寄った説を検証」留了下來。耗時從 151 s 增加到 204 s。
- **notes：ultra 選題不穩定。** 名探偵津田這集 ultra 寫得比 Claude 廣，補了《LOST10》的保險調查員、Amuse 在山梨開的 A VILLAGE 等有用的背景。但加測 4 集之後問題就出來了：ガキの使い 只寫 1 則（Claude 寫 4 則）；THE MANZAI 的 Knights 段子，笑點在於提到的名人今年都過世了，ultra 一則都沒交代，反而寫了 DHC 訂購專線號碼這類瑣事；另外寫錯 1 個年份。Claude 在 5 集裡都沒漏掉關鍵背景。

### Claude opus（reveals、telop 各 5 集）

- **reveals：Claude 切得太少。** 5 集合計 Claude 25 刀、codex ultra 102 刀，Claude 的 25 刀裡有 24 刀 codex 也切了。codex 多出的 78 刀大多是真的揭曉或爆點，例如「感謝祭のPも」「山梨ね」、ガキの使い 的翻牌結果、THE MANZAI 翻牌揭曉出場組合。Claude 速度快很多（14–47 s，codex 64–239 s），但這個步驟要的是抓得齊。
- **telop：和現況互有勝負。** Claude 共留 128 張、codex high 161 張，重疊 115 張。
  - Claude 比較少留旁白或對白已經說過的重複字卡，テンダラー 也譯對了（「Ten Dollar」，codex 譯成「Tenderler」）。
  - 但 Claude 漏了一些情節資訊卡（駕照出生日、「10分後」、提問字卡），留了下週預告、預購這類依 prompt 應該丟掉的宣傳字卡，也沒有翻 ガキの使い 那 12 張片假名道具卡。
  - 速度相近：Claude 24–105 s，codex high 35–151 s。

## agy：各步驟數字（名探偵津田）

`基線` 是 2026-12-09 封存的原始執行，`agy` 是這次的執行。token 格式是 input / output，取自 `session/result.json`。所有呼叫都沒有觸發修復（repairs 0）。

| 步驟 | 基線輸出 | agy 輸出 | 基線耗時 | agy 耗時 | 基線 token | agy token（cached） |
|---|---|---|---|---|---|---|
| reveals | 19 刀 | 10 刀 | 139 s | 356 s | 776k / 5.2k | 150k / 42.5k（480k） |
| refine | 實質改動 142 塊 | 27 塊 | 352 s | 474 s | 2.08M / 14.3k | 230k / 46.9k（2.73M） |
| glossary | 33 塊 + briefing 5 處 | 2 塊 + briefing 2 處 | 426 s | 388 s | 4.18M / 14.0k | 265k / 38.3k（3.73M） |
| telop | 35 張 | 37 張 | 151 s | 468 s | 452k / 5.8k | 238k / 57.1k（2.00M） |
| notes | 6 則 | 8 則 | 139 s | 391 s | 333k cached / 9.9k | 149k / 31.0k（1.47M） |
| proofread（兩邊都是 Claude） | 2 塊 | 9 塊 + briefing 4 處 | 183 s | 287 s | 250k cached / 14.2k | 522k cached / 25.8k |

「實質改動」指去掉空白和標點後內容仍然不同。codex 的 input_tokens 包含 cached，agy 的不包含，所以兩邊的 input 不能直接比。

## agy：已知錯誤核對

清單列的是 chunk 輸出中意思明確錯誤或專名錯誤的區塊，每一塊都對照過日文原文，有字卡時也對照了字卡。純措辭差異不列入，因為同一模型重跑也會有這種差異。

| # | chunk 的錯 | codex 鏈最終 | agy 鏈最終 |
|---|---|---|---|
| 87 | 「そもそもないんやろ」譯成「這是什麼東西」 | 修好（proofread） | 修好（proofread） |
| 748 | 「ウソやないよな」意思譯反 | 修好（proofread） | 修好（proofread） |
| 142 | ふくらP 沒照固定詞彙表譯 | 修好（glossary） | 修好（proofread） |
| 289 | 「何やってんのこんなとこで」譯成「講這種話」 | 修好（glossary） | 修好（proofread） |
| 434 | LINE 訊息「雪乃も頑張ってね」譯成署名 | 修好（refine） | 修好（proofread） |
| 527 | 「知らーん」譯成「不需要」 | 修好（glossary） | 修好（proofread） |
| 545 | 現場配音譯成「即時翻」 | 修好（refine） | 修好（proofread） |
| 686 | 「ドラム化」譯成問句 | 修好（glossary） | 修好（glossary） |
| 1074 | 暱稱ハリさん譯成全姓「張本桑」 | 改成「張桑」 | 改成「Hari 桑」（proofread 依固定詞彙表 2(b)） |
| 689 | 兩行說話者錯位 | 沒修 | 修好（proofread） |
| 208 | 「こっち来るんだ」譯成「別過來」，意思譯反 | 修好（refine） | 沒修（proofread 列為存疑） |
| 326 | 「怖い」譯成「對」 | 修好（refine） | 沒修 |
| 787 | 「顔良くなってる」譯成「直覺變超準」 | 修好（glossary） | 沒修 |
| 839 | 字卡「鍵が掛かってます」，譯成「你看我們用這個木盒」 | 修好（glossary） | 沒修 |
| 857 | 原文沒有「拿去，南川」 | 修好（refine） | 沒修 |

briefing 裡護照事件的主詞（南川，不是津田）兩邊都修好了：codex 鏈在 glossary 修，agy 鏈在 proofread 修。以下是 codex 鏈做了、agy 鏈沒做的：

- 依字卡補漏：#207「兇手也不明」、#303「請大家為名偵探加油」；
- 補回敬稱：#222、#315、#317、#743；
- 修正主詞：#43、#465、#534；
- 修正事實：#462「錄完」改「上完」（感謝祭是直播）；
- 譯名統一：Ururun 改用台灣播出名《旅人日誌》，共 15 塊。

其餘上百處是讓語意更貼切的潤飾，例如 #573「這樣推不動」改成「案子查不下去」，以及 #818、#1143、#1172。

## telop 分歧（名探偵津田）

用字卡 id 標示，括號內是字卡在片中出現的時刻。基線是 codex high。

- **codex 留、agy 丟**：
  - 情節線索或資訊：969（14:03）駕照「平成10年2月18日生」、564/565（7:11）「俺のやつ?」「感謝祭のやつ?」內心獨白大字卡、1324（21:40）「10分後」、1104（16:53）「ムカつくわあいつ…」；
  - 可留可不留：118、170 工作人員台詞；
  - 留了反而有缺點：1818、1839、1843 須浦履歷，codex 把整段經歷疊在照片上，遮住了人臉。
- **agy 留、codex 丟**：
  - 有加分：1056（16:09）津田心聲字卡「めっちゃ腹立つやんこいつ何やねんマジで」，對白字幕沒有這句；
  - 低價值但無害：732、734「ウソお」，以及 194、802、1432、1773、1992 等反應字卡；
  - 地點標籤：97、377、949；1069 LINE 聊天對象名。
- **agy 的錯**：
  - 9（0:07）只翻了ホラン千秋，而且寫成「霍蘭千秋」，字幕是「賀蘭千秋」；
  - 1076（16:32）多翻了「今日は2人とも大舞台だね!」，這行對白字幕已經出現；
  - 4（0:05）譯文多加了字卡上沒有的「主持人」。
- **codex ultra**（同一集）：和 high 不同的是，少留了 564、565、969、1839、1843，多留了 1056、429，並把角落標題 3 留了下來，沒有譯名錯誤。

## notes 查核（名探偵津田）

| block | 主題 | Claude（基線） | agy | codex ultra | 查核 |
|---|---|---|---|---|---|
| 20 | 全明星感謝祭 | 有 | 無 | 有 | — |
| 181 | 保險調查員（《LOST10》小栗旬） | 無 | 無 | 有 | 角色與 2026-10-16 開播已確認；下一句是「週五日劇組」 |
| 196／206／213 | VIVANT | 「續集自 2026 年 7 月起播出中」 | 「2026 年 7 至 11 月播出續篇」 | 拆成「乃木」「TENT」兩則，「第二季 11 月 8 日完結」 | 續篇 2026-11-08 完結，agy 和 ultra 較準；ultra 的「電影版 12/4 上映」沒查到 |
| 310 | Goigoisu | 無 | 有 | 有 | 合理 |
| 407 | 劇團一人 | 有 | 有 | 無 | 一致 |
| 497 | 潔師匠（西川潔） | 無 | 「1986 至 2004 年連任三屆參議員」 | 無 | 與已知經歷一致 |
| 544 | 聲優（林原惠美） | 有 | 無 | 無 | — |
| 565 | 津多屋 | 無 | 「1972 年創業」 | 無 | 創業年經 Oricon 與徵才資料確認；「招牌為梅子芝麻」查不到，官方的招牌是海苔二段和二色肉鬆 |
| 656 | 小島君（天山和小島的摔角梗） | 無 | 無 | 有 | 題目確實套用了天山、小島兩人；「1+1=200 10倍」的出處沒查到 |
| 717 | 成吉思 | 無 | 「當晚由模仿藝人金太郎。扮裝」 | 「諧星模仿該角色」 | agy 的細節無法驗證；ultra 只寫到能確認的部分 |
| 742 | 旅人日誌 | 有 | 有 | 有 | 一致 |
| 928 | 拍到吐（國道拉麵馬拉松） | 無 | 無 | 有 | 9/2 播出的企劃已確認，是否真的吐沒查到 |
| 1004 | 張本勳 | 有 | 有 | 有 | 一致 |
| 1181 | Amuse 開設 A VILLAGE | 無 | 無 | 有 | 2026-05-04 在山梨西湖開業，已確認 |

agy 寫的 8 則注釋，證據欄全部是 Google grounding 的轉址連結。Claude 的 6 則和 codex ultra 的 11 則都附了原始網址；Claude 還註明了網頁裡的哪段內容支持這則注釋。

## notes：codex ultra 加測 4 集

每集只跑一次 `codex/gpt-6.2-sol/ultra`，和封存的 `claude/claude-opus-5-5/high` 比較。輸入是封存的字幕和 telop。notes 的程式在 2026-11-02 之後沒改過，所以兩邊用的 prompt 相同。

| 集數 | Claude 則數 | ultra 則數 | Claude 耗時 | ultra 耗時 | 判斷 |
|---|---|---|---|---|---|
| 真空ジェシカ川北 M-1 討論（NEWSクライシス，YouTube，12/09） | 1 | 1 | 27 s | 88 s | 平手。兩邊都只註 M-1：Claude 補播出台，對應「他局ですが」；ultra 補川北所屬組合連續 6 年進決賽 |
| ガキの使い ジジ抜き（12/06） | 4 | 1 | 54 s | 66 s | Claude 較好。ultra 只寫了伽利略的口頭禪，漏了松健森巴、山醬即月亭方正（原名山崎邦正）、麻將的天和 |
| あちこちオードリー（12/08） | 4 | 9 | 88 s | 179 s | ultra 略好但有錯。Claude 的 4 個主題 ultra 都有寫（吉本醜聞、煙、MEGUMI、魔王窮神），另外補了《歡迎新婚夫婦！》、Yasu 合約、進研講座、友繁等；但寫錯一個年份：藤本敏史的當て逃げ是 2022 年 10 月，ultra 寫成 2023 年 |
| THE MANZAI 2026 マスターズ前編（12/06） | 8 | 13 | 149 s | 207 s | Claude 明顯較好。Knights 段子的笑點是加藤一二三、Guts石松、美輪明宏、中村玉緒都在 2026 年過世（所以才會講到戒名），Claude 每則都寫明了，ultra 一則都沒提，也漏了「喪中」。ultra 反而多寫了生肝禁令、倖田來未、超商停售成人雜誌、DHC 訂購專線號碼這類瑣事 |

加上名探偵津田，5 集合計 Claude 23 則、ultra 35 則，兩邊的證據都是原始網址。抽查找到的事實錯誤，ultra 有 1 個（年份），Claude 沒有發現。

## reveals 與 telop：Claude opus 對照現行設定（5 集）

基線：reveals 是 `codex/gpt-6.2-sol/ultra`，telop 是 `codex/gpt-6.2-sol/high`。名探偵津田、NEWSクライシス、あちこちオードリー 的 reveals 用封存結果；THE MANZAI 和 ガキの使い 是在 2026-12-08 reveals 上線前封存的，沒有 reveals，所以另外補跑了 codex ultra。telop 一律用封存結果。每一邊每一集都只跑一次。

| 集數 | reveals codex／Claude（共同） | 耗時 codex／Claude | telop codex／Claude（共同） | 耗時 codex／Claude |
|---|---|---|---|---|
| 名探偵津田 第5話前編 | 19／6（6） | 139 s／36 s | 35／24（21） | 151 s／95 s |
| 真空ジェシカ川北 M-1 討論 | 3／2（1） | 64 s／14 s | 11／12（11） | 35 s／24 s |
| あちこちオードリー 12/08 | 23／6（6） | 233 s／26 s | 32／27（24） | 79 s／61 s |
| THE MANZAI マスターズ前編 | 48／10（10） | 239 s／47 s | 17／21（17） | 40 s／41 s |
| ガキの使い ジジ抜き | 9／1（1） | 175 s／20 s | 66／44（42） | 97 s／105 s |
| 合計 | 102／25（24） | | 161／128（115） | |

- **reveals**：切點時間相差 2 s 內算同一刀。用各自的切點重建 `ja.srt` 之後，codex 獨有的切點在 Claude 版都沒有開出新字幕，答案會和鋪陳擠在同一條字幕。Claude 獨有的 1 刀是 NEWSクライシス 的「噛まれます」，算合理的爆點。
  - codex 獨有切點抽看：名探偵津田的 13 刀，品質和 2026-12-08 報告的判讀一致；あちこちオードリー 的 17 刀多是對話爆點（「終了くん」「江戸時代から7代」）；THE MANZAI 的 38 刀包括多次翻牌揭曉出場組合，以及 Knights、ミルクボーイ 段子的爆點。
  - 漫才段子會不會切得太碎，2026-12-08 報告已經列為待看。
- **telop**：用卡片 id 對齊；兩邊看到的候選卡相同，因為都用 `be9c6ba` 之前的 pre-filter。
  - Claude 少留的多半是旁白或對白已經說過的重複字卡，例如「地獄のエア罰ゲーム執行」、令和浪漫拿過兩次 M-1；但也漏了名探偵津田的駕照出生日、「10分後」、提問字卡「手がかりを知っているのはみなみかわ？」。
  - Claude 多留的有下週預告和「網路書店預購中」，依 prompt 應該丟掉。
  - ガキの使い 那 12 張道具卡（電鍋、循環扇等片假名物品），codex 逐張翻譯，Claude 全部不留。這些片假名對台灣觀眾不好讀，這點算 codex 好。
  - 譯名：兩邊都照固定詞彙表（見取り図→示意圖、タカアンドトシ→小崇小敏）；テンダラー，codex 譯成「Tenderler」，Claude 譯成「Ten Dollar」，Claude 正確。

## 方法

- **樣本**：
  - agy 和 codex ultra 的 telop：水曜日のダウンタウン「名探偵津田 第5話 海を渡った漢と血塗られたごいごいすー 前編」（tver `epxzwz1a6q`，2026-12-09 封存，1,208 塊）。
  - notes 加測，以及 Claude 的 reveals、telop：再加 4 集不同類型的節目，涵蓋 YouTube 談話、漫才、談話節目、企劃遊戲（tver `epjta7k3iz`、`epgxg4iow8`、`epwonckvgm`，YouTube `IaxuAu-oFdc`），都是 2026-12 封存。
- **程式版本**：在固定 `83a23e4` 的乾淨 worktree 上執行，不含當時工作目錄裡尚未提交的 telop 修改。
  - 名探偵津田的基線執行時，最近的提交是 `b306fa2`；之後的 `83a23e4` 只改了對白字幕的底框和 telop 避開對白的位置，不影響這幾個步驟選了什麼、怎麼譯。
  - `be9c6ba` 改了 telop 的 pre-filter，封存的 telop 基線都是用它之前的版本跑的，所以 Claude telop 也用 `83a23e4` 跑。
  - 當時的設定還是角色制（`postprocess`、`utility`、`editor`），所以每個 home 都用角色來指定模型；`cf300ec` 之後改成每個步驟各自指定。
- **隔離**：把封存的專案完整複製到七個獨立的 `GRILL_HOME`，各自有自己的 `grill.toml` 和 `projects/`，archive 和 package 也都指向該 home。
  - A：`postprocess`、`utility`、`editor` 都設為 agy。先 `grill reset <id> --only telop` 再 `--break-after telop`，notes 也照做。telop 的輸入是基線的最終字幕和 telop 掃描結果。notes 還會讀 telop 的譯文（`.subs/telop.cht.json`），而 notes 是在 agy telop 之後跑的，所以讀到的是 agy 的 37 張，不是基線的 35 張。
  - B：只把 `postprocess` 設為 agy，`editor` 維持 Claude。執行 `reset --from refine`，再 `--break-after finalize`。refine 吃的是基線同一份 `merged.srt`；glossary 和 proofread 吃的是上一步 agy 的輸出。
  - C：`postprocess` 設為 agy。執行 `reset --from reveals`，再 `--break-after reveals`。transcript 建好之後 reveals 就不會再跑，所以 A 沒辦法單獨重跑它。接著 `--break-after transcript`，這步不呼叫 agent，只用 agy 的切點重建 `ja.srt`，檢查每個 codex 獨有的切點有沒有切開。
  - D：`utility` 和 `editor` 設為 codex ultra。先 `reset --only notes` 再 `--break-after notes`，這時讀到的是基線的 telop 譯文；之後 telop 也照做。
  - E：設定和 D 相同，放入加測的 4 集，各自執行 `reset --only notes` 再 `--break-after notes`，4 集同時跑。
  - F：`postprocess` 和 `utility` 設為 Claude opus，放入 5 集。每集先 `reset --only telop` 再 `--break-after telop`，存下 telop 結果；接著 `reset --from reveals`，再依序 `--break-after reveals`、`--break-after transcript`，存下 `reveals.json` 和重建的 `ja.srt`。
  - G：`postprocess` 設為 codex ultra，替 THE MANZAI 和 ガキの使い 補跑 reveals 基線，步驟和 F 的 reveals 部分相同。
- **比對方式**：
  - 字幕：用區塊編號對齊 chunk、refine、glossary、proofread、最終字幕，比較兩條鏈；
  - reveals：切點時間相差 2 s 內算同一刀；
  - telop：用卡片 id 對齊，分歧的字卡把兩邊的選擇連同對白燒進同一張靜止畫面，左右並排目視判讀；
  - notes：逐則對照字幕，抽查有出入的事實，用網路搜尋確認。
- **呼叫與花費**：
  - agy 5 次；
  - codex ultra 8 次：telop 1 次、notes 5 次、reveals 基線 2 次；
  - Claude opus 11 次：proofread 1 次、reveals 5 次、telop 5 次；
  - 計費的只有 watch_clip $0.0120（Scribe 加 Muse），ASR 沒有重跑。

## 前提與限制

- agy 和 codex ultra 的 telop 只比了一集；notes 和 Claude 的 reveals、telop 比了 5 集。每個模型在每集都只跑一次，沒有量重跑變異，所以主要用已知錯誤和逐則判讀，不比措辭差異。不過 refine 改動 142 對 27、glossary 33 對 2、reveals 102 對 25 這幾個差距，都遠大於重跑變異。
- 錯誤清單和 telop、notes、reveals 的判讀都是同一個人看的，沒有雙盲。
- agy notes 讀到的 telop 譯文和基線不同（見方法 A），差在多留 12 張、少留 10 張字卡。注釋的主題來自對白，影響應該不大，但這不是嚴格的單一變因比較。
- agy 和 codex 的 token 欄位定義不同（cached 是否計入 input），額度只能各自和自家的中位數比。
