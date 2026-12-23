---
name: telop
description: >-
  On-screen text cards (telops) under `src/grillmaster/telop/`: GPU OCR of
  sampled frames (`ocr.py`, optional `telop` extra), rule tracking and
  grouping into cards (`scan.py`), the telop agent that keeps and
  translates them (`select.py`, `prompts/select.md`), the reference table
  glossary/proofread read (`reference.py`), dense screens handled whole
  (`boards.py`), where each translation goes (`placement.py` beside its card,
  `settle.py` with every text on the picture known, `margin.py` as a small note
  against its text), the colours of a card's letters (`colour_model.py`,
  `colours.py`, `paint.py`) and the ASS layer (`render.py`); glue `stages/telop_scan.py`
  (side task), `stages/telop.py` (stage before notes, `grill telop`) and
  `stages/_telop.py`. Read this before changing the OCR engine, the
  grouping thresholds, the selector, the placement or how telops reach the
  other stages and the package.
---

# Telops

Japanese variety shows put much of their content in edited on-screen cards
(commentary/ツッコミ captions, memo cards, name and profile cards, maps)
that ASR never hears. This subsystem reads them, gives them to the
glossary check and proofread as evidence, lets an agent pick and translate
the ones the dialogue subtitles do not carry, and burns those in.

## Principles (owner, 2026-12-21)

They come before every rule below; when two rules pull apart, these decide.

1. **Never touch another scene.** A translation still up after a cut, or up before
   its text, is the worst thing that can happen. When unsure, or when the card is
   animated away, end early: some Japanese left showing is the smaller fault.
2. **Leave the meaning and the artwork as they are.** A translation never replaces a
   text or paints over the picture. It did from 2026-12-20 to 21 ("plates", in the
   card's own colours): five modules of reading colours, cells and surfaces, and still
   patches on anything but a plain table. The owner had it all taken out for the notes
   below; do not bring it back in part.
3. **Few rules, one look.** Two ways to set a translation, no exceptions for a screen:
   beside its card, else a small note against its text; both in the card's colours.

What one OCR model misreads is not fixed by a rule, since the model may change; a rule
must hold for another one too.

## Names

With the owner, a card's translation is one of two (settled 2026-12-22):

- **一般譯文** (`beside`): beside its card, 28-42 px.
- **註解譯文** (`note`, `margin.py`): small, against its text, 20-34 px.

Both are in the dialogue's font (owner, 2026-12-23: the colours set them apart, a font of
their own was not seen to).

The 譯者註 at the top of the picture is no translation of a card: see **notes**.

## Flow and artifacts

On for a project by the most specific explicit choice: `--telop` /
`--no-telop` (`RunOptions.telop`, `None` without either), then its program's tri-state `telop` (series over
channel), then `[features] telop` (`stages._telop.enabled` sees no project
and, without a flag, stays on while the feature or any program may ask;
`applies` decides per project, for the side task and the stage alike).

1. **Scan** — side task `telop_scan`, after `combine`
   (`.work/side/telop_scan/scan.json`, fixed-name cache; delete it to
   re-OCR: the task is done while the file exists, not by its ledger
   record): ffmpeg samples the video at `SAMPLE_FPS` (2) at exactly
   1920x1080 into a local temp dir (`media.frames.sample_frames`; a
   gigabyte of stills, and the project may be on the NAS), then
   `ocr.read_frames`, which saves reads every `BATCH_FRAMES` (200) to
   `telop_scan/batches/` (removed once `scan.json` is written): a scan cut
   short re-samples the whole video (~7 % of the OCR time, measured
   2026-12-03) and OCRs only the frames after the saved batches (up to
   the first missing or unreadable one); no check
   that the video is unchanged (delete `telop_scan/` for that). Boxes are fractions of the frame. Frame `i` shows
   the video just before `(i + 0.5) / fps` (the fps filter; measured), so a
   card's times are its first and last frames' moments widened by
   `_CARD_EDGE_S` (0.1 s) each side (the bare moments cut it short on
   screen; owner's call). It runs beside
   audio → refine, off the critical path. At most `[telop]
   max_concurrent_scans` (4) read at once across all grill processes
   (`core.fs.slot_lock`; a scan holds ~6 GB of VRAM, more than fit slow
   each other down); the others wait, in no order. The slot covers the
   engine's whole life (`_telop._read_video`: the engine must be gone
   before the slot is freed), and the task's `elapsed_s` includes the wait
   (logged), so subtract it when measuring OCR speed.
2. **Reference** — glossary and proofread call `_telop.reference`: wait for
   the scan (`StageContext.side_tasks.wait`), build the cards, pass the
   offered ones as a table (`reference.render_reference`, prompt
   `postprocess/prompts/telop_reference.md`), a repeated text one row
   with all its times. Waiting keeps their input deterministic; no scan
   (failed task, or a `--break-after` run, which skips side tasks) fails
   the reading stage (`TelopError`), never a pass completed without the
   table. Proofread takes the same cards through `_telop.offered_cards` and
   also hands them to `watch_clip` (`WatchClipTool.telops`), whose テロップ
   then come from OCR instead of the video model.
   Measured on 有吉 (2026-10-27): used as cited evidence by both passes, no
   sign it misled them.
3. **Select** — stage `telop` (15, after `chat_translate`, so no work dir
   was renumbered; `.work/16_telop/` holds `cards.json`, the session,
   `frames/` and `previews/`): waits for the scan, else scans itself; `scan.build_cards`
   (rewritten every run); the telop agent gets the offered cards as a TSV
   (seconds, coarse position + `vertical`, `echoes_speech` = numbers of the lines that
   repeat the speech, lines numbered `[n]` and joined ` / `), the
   dialogue as `seconds | ja | final zh` (`ja.srt` paired by index with
   `video.cht.srt`; the two must align, `check_aligned`, else the stage
   fails), the effective briefing and `instruction.telop`, plus
   `get_frames`. Cards that come up together (>= 6 Japanese lines within
   1.5 s, `boards.find_boards`) are taken out of the table and shown as a
   **board** laid out as on screen, lines named `[card.line]`, with the
   recurring cards (`*`) and the scores that are offered nowhere else: as
   table rows the model could not tell that a ranking is one thing, nor that
   half its names had been held back. What else stays or comes back (recurring
   cards on no offered board; a score table's names, a picture's label, a banner)
   is offered in a table of its own, once, as it is first up for >= 5 s
   (`returning.py`; `Offer` holds all three); `TelopSubtitle.returning` marks one: it is
   explained then, for `MAX_SHOWN_S`, where it is in nobody's way, or not at all. The moment alone
   makes a board (aligned rows missed half of the dense screens translated before, 2026-12-20).
   Boards are only how cards are shown: `cards.json`, the reference tables
   and `telop.cht.json` know nothing of them. Answer = kept cards only
   (`{id, lines, zh}`), a ranking or table one entry per row or cell, so an
   `id` may come back with other lines; validation: known id, non-empty
   `zh`, `lines` non-empty and on the card, no line translated twice.
   Words in another colour than the rest of their line (`accents.py`, read before the
   selection for the offered cards, `CardLine.accents`) are in « » in the tables; the
   answer pairs them with the words of `zh` that say the same (`accents`: `{ja, zh}`,
   validated as parts of both). The model is never told or asked a colour.
   Before it answers it draws each board with the MCP tool `preview_board`
   (`telop/preview.py`, guidance `prompts/preview.md`, given only when there
   are boards): a still of the draft placed by the code that places the final
   one, which works since many that come up together are placed before everything
   else, and notes on what is wrong: only what its wording or its choice of lines can
   change (told more, the model rewrote hopeless entries three times).
   The item's `ja` and `boxes` (one per line) are those lines', its
   `beside` the boxes of the card's lines no entry translates (avoided, not anchored
   on), so the translation sits beside them: a name plate grouping joined to a caption that repeats the
   speech is translated alone, beside the plate (grouping cannot split
   them, see the strict xfails in `test_scan.py`). A translation that
   normalizes to its lines' text (a kanji place name) is dropped by Python. Deliverable
   `.subs/telop.cht.json` (`TelopSubtitles`, the stage's declared output), hand-editable;
   `grill reset <id> --only telop` selects again. The compose delivery step
   puts the full-picture layer into the root `video.cht.ass` with the
   dialogue (drawn on top) and the notes, every complete run, so a hand
   edit reaches it there.
4. **`grill telop <dir|id>`** runs the stage on a finished or archived
   project (`pipeline.delivery.as_delivery_step`, then compose, in
   `registry.TELOP_ONLY`) whatever the ledger says — archives cannot be
   reset — and records it in the ledger; it scans first when no scan is kept.
5. **Package** — `package.assemble.with_telops` renders
   `.work/package/telop.ass` inside the picture (a `side` layout's shrunk
   box is passed as `subtitles.ass.PictureBox`; a `--crop`'s zoomed one
   reaches past the canvas: cards map through it, translations stay in
   its `visible` part), placed against
   `video.cht.srt` where the layout sets it (`BurnPlan.dialogue_margins`), and
   burns it **under the dialogue** (`BurnPlan.top`), which is always the top layer. `--no-telop`
   (`RunOptions.telop = False`, on `run`, `serial` and `package`) leaves it out.

## Cards (`scan.py`)

Rules only shape the selector's input; the agent decides what a viewer
sees. Thresholds are tuned constants (on a memo show and a caption-heavy
location show), not settings.

- **Numbers**: a line that keeps another number for >= 3 frames in the same words is
  another line (`結成2年`, then `結成4年` in its place, `_by_number`); words read
  differently are one text misread.
- **Place**: a line's box is the last one it was read whole in (`TrackedLine.box`)
  and kept for two frames: a card wiped off is still read in part, one that
  flies off whole but elsewhere.
- **Tracking**: a box continues a line at (overlap, reading match) ≥ (0.5,
  0.75) or (0.3, 0.9); the match is over the shorter reading, so a fade-in
  fragment matches fully, but a new name in a label's place (熊元MEMO →
  小橋MEMO) starts a new line. Noise: < 1 s, one char, confidence < 0.7.
- **Recurring**: > 60 s on screen episode-wide (asymmetric: a text counts
  near-identical reads and longer texts it is a fragment of). Recurring
  lines never join fresh lines into a card (a logo under a row of name
  plates chained them); they form their own `recurring` cards, never
  offered, and a recurring line set flush on a card (≤ half the smaller
  line height above/below) that stays up across it and starts or ends with
  it is copied in as its label (`熊元MEMO` over successive memos). Under
  such a label, recurring lines up only while the card is (starting or
  ending with it, for ≥ half its time: `_ROW_SHARE`, shorter ones were
  prints, logos and whiteboards read for a moment) that touch it or each
  other are the card's other rows
  and are copied in too (`_rows_of`: a caption whose wording is then kept
  up as the corner title is recurring row by row, and its translation
  landed on the rows left out, 2026-11-12), except a row two cards up
  together could each claim (a wall of titles, `_copied`). Known cost: a
  fixture's track that comes and goes with a card within `CARD_TIMING_S`
  joins as a row past `_LABELLING` (a logo fragment, a whiteboard scribble
  by a caption); timing cannot tell those from a caption's rows. Two
  fresh groups on screen together on either side of one such label are
  one card (a plate whose middle column is also the corner title); boards
  bridged this way are left to the selector. Only an edited-in text labels
  or bridges: one whose 3 steadiest places hold ≥ half its time or whose
  character size varies ≤ 0.2 (`_Recurs.OVERLAY`). Scene text moves and
  rescales with the shot (a shirt print by a name plate, bottles, menus,
  product copy, measured 2026-10-29); a memo label in two rows or a
  recommender's label on plates anywhere stays a label (cases in
  `test_scan.py`). And only where it labels: at a place (same box, same
  text or a fragment) where it labels cards < 5 % of the time it is up
  there it labels nothing (`_LABELLING`; logos and corner titles 0–4 %,
  labels and tags 7–100 %, measured 2026-11-03), so a logo flush on a
  name plate stays out of it. Unlike the rejected per-place recurrence
  (below), recurrence stays episode-wide; only the labelling share is per
  place. Known cost: a survey card's attribution kept up across the answers
  (`38歳·男性`) leaves its card. Effect on selection unmeasured (no live
  run; kept selections had translated 3 of ~280 regrouped moments):
  suspect it when a label goes missing from a card.
- **Recurring cards offered all the same** (thresholds and rejected
  rules in [the 2026-12-10 report](../../../docs/reports/2026-12-10_telop-recurring-title-cards-and-cast-plates.md)):
  a title card (`_title_card`: edited in, ≥ `_TITLE_AREA` of the frame,
  no Japanese line's text shown in its place again; a full-screen topic,
  question or 説 card whose words become the corner title) and a cast
  plate (`_cast_plate`: a cast name on screen ≤ `_PLATE_S` in all plus
  another Japanese line; a guest's plate re-shown each time they speak),
  less the lines already copied into a card (`_copied`). `build_cards`
  takes the names as `cast` (`_telop.cast`: `characters` `name_jp` and
  proper nouns rendered as a `name_zh`), so every caller, the probe
  included, reads the effective briefing at that moment: a briefing the
  proofread corrects can change the cards between the reference tables
  and the telop stage. Rules on place, time or layout alone could not
  tell these from logos, corner titles and scene text.
- **Grouping**: same timing (±1 s) and touching: stacked ≤ 0.5 of the
  smaller line height apart, on one row ≤ 0.25 of it apart (a space; two
  memos or name plates side by side sit further apart), or diagonal within
  the bigger character size sideways unless both lines already have a line
  straight above/below (a memo's corner label joins its text; the label of
  the right one of two side-by-side memos does not join the left; a
  vertical line's length as the reach let a corner title join a far name
  plate, 2026-11-03). Lines
  above each other whose character sizes differ > 3.5× stay apart (name
  plate over a caption, footnote under a title, logo by a caption; owner's
  call, 2026-10-28); a smaller lead-in over a big caption stays under the
  ratio and joins it. So do lines set the same way that read as one row (a
  big caption's box reaching up into a small tagline's row; signs, posters,
  ages beside a caption); a lead-in label over 3.5× smaller now splits off
  too (accepted, 2026-10-28). Recurring labels pass the same check.
  Lines read row by row, left to right.
- **Orientation**: a line ≥ 1.2× taller than wide (pixels) is vertical; a
  card is vertical when its biggest-character line is, unless most of its text is not
  (`_MOSTLY`; 後攻 in a column on a name plate), and reads in columns
  right to left. Two vertical lines are measured transposed: columns side
  by side are stacked rows, gaps in character width (a vertical group name
  labels its name plate). A vertical and a horizontal line (fresh or a recurring
  label) join only as label and text: the label ≤ 6 characters and ≤ 0.75
  of the other's character size (このあと, 私の好きは, 理由 stay; a speech
  bubble beside a vertical caption, a corner title over one split; owner's
  calls 2026-10-28, cases in `test_scan.py`).
- **Kinds**: `speech` (every fresh line ≥ 60 % found in the ASR ±3 s;
  each such line is marked `CardLine.echoes_speech`, also on other cards)
  — a card can echo the line and still add a label or a point;
  `candidate`; `recurring`.
- **Offered** (`TelopCards.offered`, per card after grouping): also needs
  kana or kanji; the rest (~25–35 % on six episodes) are timer digits,
  prints, English marks, garbage. `cards.json` keeps them.
- **Cards that read right as written** (kanji, amounts, dates, scores) are
  offered; the selector drops them, whatever they are made of (owner's
  calls, 2026-10-27 and 2026-12-20). A Python rule
  was measured and rejected: it also dropped Japanese-only terms (対抗,
  芸歴) and a profile plate's kanji half when grouping split the plate.

## Placement (`placement.py`, `settle.py`)

`settle.py` decides, `render.py` draws the events. Many that come up together are
small notes (below); `placement.py`, which knows the translated cards only, places
the rest. There every translation sits beside its own card (`\pos`, 0.8 of its
letters, 28-42 px: beside a small corner caption 42 outshouted it, owner 2026-12-21;
owner's call: one place for the eye, where the card is — a top line plus
some beside cards made the gaze drift): right below it (one side for every
item of a list), right above only when below does not fit in the picture;
anchored on the edge facing the card, so the estimated height never opens
a gap. Above/below is measured per line, on the translated lines sharing
its columns (a tab or corner label off to one side made the union box
push it away, 2026-10-28). Card lines count by the text's own extent
(`ocr.text_box`): the detector's box reaches past big text by up to 80 px,
which left a visible gap. Each spot is costed: share
of the smaller of the two covered by another translation (×10), a
translated line of any up card, its own or another's (×10: one hidden
leaves its translation nothing to be read against; at ×1 a translation
squeezed onto its own plate's group name, 2026-10-28), or a `beside` line
(×1; a short label half
hidden counts as half), distance from the preferred
spot (×3 per picture height, sideways too) or from the same spot on the
card's other side plus `_OTHER_SIDE` (0.3), whichever is less
(from the preferred spot alone, crossing the card cost its height: a big
caption's translation stayed under the dialogue, owner: plainly wrong,
2026-10-29; from the nearest card line, a board's translation jumped to
its far lines), being nearer another card than
its own (+1); spots tried are centred or against any obstacle's side
edges, times above/below or against any obstacle's top/bottom edges, kept
inside the picture. Widths are estimated (wide char = 1 em, other 0.55).
libass breaks a line only at a space, so CJK wider than the picture ran
off both edges; `placement._breaks` (`subtitles.ass.LineBreaks`, rules there
and in postprocess-and-packaging; uneven 20 %, owner's call) breaks such a
line itself into evenly filled rows (`\N`; vertical columns the same way).
A translation leaves with its card, or `MAX_SHOWN_S` after it appears when
the card is up longer than that plus `SHOWN_TOLERANCE_S` (owner's call:
long cards stayed up long after they were read); its card
stays an obstacle until the card itself leaves. `telop.cht.json` keeps the
card's real times.
The translation of a vertical text is set vertically (owner's call, 2026-10-28), told by
the lines it is of alone, not by the whole card (`Card.column`, 2026-12-23):
libass's own vertical mode (style `TelopVertical`: font `@<font>`, angle
270; one event per column), right of the card or left when right does not fit, centred on it
top to bottom. That mode turns Latin runs but keeps horizontal glyphs for
brackets, ellipses, dashes and waves beside CJK, so `placement._VERTICAL_FORMS`
swaps in the vertical presentation forms (measured; commas and stops stay), and
`set_upright` the full-width forms of letters and digits where all in the column are
single ones (`第1輪`; with a `12` or `M-1` among them they all lie: one column, one way).
Lines split into evenly filled columns no taller than 1.5 times their text (or five
letters; in one column a long sentence ran up over faces, 2026-12-23), and 2-3× shorter
column layouts are tried at `_MORE_COLUMNS` per extra column, so it fits beside a card
with another card above or below it.
**Where there are places at all** (`placement.places`, the only source of them): over or
under the text (right or left of a column), with at least a quarter of the shorter of the
translation and the card's main line shared. Before or after the text there is none: a
translation there reads on as the rest of it (owner, 2026-12-22: no rule against it, no
such place). It was a check in the second round only, and the first put one there
between two close texts. At half, translations that stuck out from under the dialogue went back
beneath it. A card with no room over or under it gets a note, whose own places
(`margin.py`) are over and under its text by how it steps.
The dialogue draws on top (2026-10-29). It only chooses between the spot
the costs above pick and spots right by the card (within `_GAP`: the other
side, along an edge), never one away from it: weighed against distance it
pulled translations 70-500 px off their cards and over other cards' ones
(owner: unacceptable; tests lock both). Among those, each cue's rows are
estimated as libass draws them (`subtitles.ass.dialogue_rows`: the
`BorderStyle` 4 backing box, every row as wide as the widest, 64 px a row,
padding 8, measured; one row per SRT line, which finalize
keeps inside the canvas; a line too wide for a narrower layout wraps only
at its spaces, else runs past), a translation line counts hidden for the part of its length a
row covers at least half across, and the share of
lines and time hidden counts squared (`_COVER_DIALOGUE`). A translation
the rows only touch or come within `_GAP` of counts `_CROWDED` (half) of
that and may only take its card's other side, no further off the card's
middle (`_slid`): slid along an edge for it, translations left their
cards (owner's call, 2026-10-29). One they cover, crowding not counted
(counting it there slid several 40-180 px), takes its card's other side
when that is better if it sits under its card, else slides along an edge;
above or beside its card both are weighed at once (below is nearer the
dialogue and the edge). Forbidding the slide for covered ones was measured
and rejected: four translations it had kept readable beside a cue were
hidden again. Only in a `--crop` package (`clear_covered`), which raises
the dialogue onto low name plates, a translation above its card that cues
covering most of the card's facing lines hide for ≥ half its time rises
right above those cues (`_clear_of_cues`, after `_spot`), when that spot
covers nothing and is nearest its own card. On the full frame the owner
kept translations by their cards (2026-12-11). A card
that groups wrongly lands wrongly, so fix grouping, not placement.
Text nobody translated (kanji left as written, recurring names, labels)
is known to `settle.py` only (2026-12-20):
`screen.Screen` holds every text of the kept `scan.json`, so compose and
package draw a `TelopLayer` (translations with their screen, `_telop.layer`;
telops without their scan fail). Two ways, decided in this order:

- **A crowd** (`settle._crowds`: >= 5 translations up within 1.5 s, before the first of
  them has left, less a caption twice as high as the usual one), and texts set alike in a row or a column while the texts are up at the
  same time (`align.in_list`; a row of plates is often read one plate at a time, a chat
  grows a bubble at a time and the first translations have left by the last; a text that
  outlives those after it is a label, not of their list), and two rows or more of a
  ranking (`align.by_a_column`: next to a column of ranks or scores; one without room
  under it was off to the side, owner 2026-12-23), are
  set as notes: beside their cards that many covered the faces over name plates and
  pushed each other out of place, and a few among them looked out of line. So is a
  translation of lines far apart (`_scattered`: well under each other, or also off to one
  side): beside its card as one block it was by none of them (owner, 2026-12-21).
- Every other one is beside its card, and stays there unless that spot hides >= 30 % of
  an untranslated Japanese text (not small print: under half the card's character size)
  or lies on one with half of itself, or has another text across the gap to its own
  card (`_apart`, small print aside: under the row of plates below its banner a
  translation read as theirs, owner 2026-12-21), or lies on the edge of one while a spot
  by the card is free and no more under the dialogue (`_touches`: over two plates side by
  side one moved and the other not, owner 2026-12-22); every other spot is kept exactly
  (as plain obstacles for every translation such texts made as many spots worse as
  better, 2026-10-28). A text read with a confidence of 0.5-0.7 (drawn lettering;
  `ScreenText.sure`) never makes a translation leave its card, only keeps the spots and
  notes chosen off it, and only when it comes and goes with the card: any other is mostly
  a logo or the scene, and sent translations under the dialogue. A date, a price, a score or one letter by itself (a group's C, an
  answer's A, which no card has) counts as such a text (`ScreenText.informs`).
  It then moves to a spot facing its card that hides nothing (`_free_spot`), else becomes a note. The `returning`
  ones come last, and keep a spot only right by their text and hiding nothing.

**Notes** (`margin.py`; owner, 2026-12-21: like a gloss, small, in the card's colours,
tidy). Their letters, not their rows, lie against the box of their text, and they are
columns when that text is one (`Card.column`). One way to set them: under the text (right
of a column), else on its other side; else over its own edge, by as little as hides no
other text. At each height it is level with the others
first, then (not in a column of rows) anywhere along its text. Texts in a column of rows
(`align.in_column`) take the other side only after every spot under them: there one note
above its row stood out of line and read as the last row's. They keep off the rows of any
cue up with them where there is room, else go under it (owner, 2026-12-21: its backing
box hides no more than leaving them out); where none fits, they are set at `SMALLEST`
(20 px), and last over the middle of their own text (the inset the owner first asked
for): a note is the last resort, never left out (owner, 2026-12-21). A reading mostly
over its own text (`_SAME`) is that text read again, not another. All of
a crowd are one size, 0.42 of the height of their texts (26-34 px), and level with their
left, middle or right as the column these stand in is (`align.py`: three texts or more,
two may be level by chance; a list flush left often ends level too, its long rows
squeezed to its width). Each line of a translation is by its own row. They leave with
their card or after `MAX_SHOWN_S`, as those beside their cards do.

**Colours** (`colour_model.py` → `colours.py` → `paint.py`; owner, 2026-12-21, from
stills side by side: better than pale yellow for all beside their cards). A model tells
the colour of every letter of a line and of its outline, given the text the scan read
there: the recognizer of manga-image-translator, built once per machine by
`scripts/build_telop_colours.py` into `~/.cache/grillmaster/` (its code and weights are
GPL-3.0 and never enter this repository). It runs on CUDA like the OCR, in the telop
stage, compose, package and the `preview_board` server; the preflight asks for the file.
A reading takes no scan slot: it lasts seconds, a scan minutes. What slows every scan to a
crawl is running over the GPU's memory: hence batches limited by their width
(`_BATCH_WIDTH`), and a model loaded for each reading and gone after it; `Screen` keeps
what was read, for the next drafts of a board
([report](../../../docs/reports/2026-12-23_telop-colour-gpu-load.md)). Letters and outline
were right on 97-100 % of 392 labelled lines, against 43-67 % for counting the colours of
the box, which took a glow for the letters
([report](../../../docs/reports/2026-12-23_telop-letter-colours.md)). It says nothing of a
plate, so `ColourModel._ground` measures that.
`colours_of` makes of it the `look` most of a line has and the words that stand out: the
coloured ones of a line that has black or white letters too, however few those are (the
particles of a sentence in pink have no counterpart to mark). Its thresholds each have a
case in `test_colours.py` or `test_paint.py`. White in black, or in nearly black, is
set as black in white (`PLAIN`, also for a text without colours; owner,
2026-12-23: not to be taken for the dialogue), but next to a colour in a dark outline,
where that would be the one light outline (`colours.WHITE_IN_BLACK`, owner, same day; a line
goes by its own colours, one without any by the other lines'). `paint.py` gives each line of a
translation the look of its own line of the card when there are as many, else that of the
biggest, and the `accents` theirs, the rest of that line then being in what does not
stand out. The model takes a letter beside an ornament for its colour now and then, so a
mark can cut a word in two: the selector goes by whole words (`select.md`), since rules on
colours or kana got as many lines wrong as right (same report). Colours are read again
whenever the layer is drawn: `telop.cht.json` holds words, no colours.

Known gap: a card's lines count for its whole span, though one may appear up
to `CARD_TIMING_S` later (`telop.cht.json` keeps card times only), so a
translation can make room for a line not yet up. Filmed text that keeps
still (a whiteboard) counts as untranslated text too.

## OCR engine

PP-OCRv5 server detection + PP-OCRv6 medium Japanese recognition through
RapidOCR on onnxruntime-gpu (CUDA EP, `cudnn_conv_algo_search=HEURISTIC`,
`arena_extend_strategy=kSameAsRequested`). Missing extra or CUDA provider →
`TelopError` (no CPU fallback; the side task logs it and the stage fails
on its own retry). The stage's `preflight` checks the extra is installed
whenever telops are enabled, so a missing one fails before any stage
rather than after the whole translation. Install with `uv sync --extra telop`; `[tool.uv]
required-environments` pins the lock to Windows wheels (the newest CUDA
runtime wheels are Linux-only). A plain `uv sync` removes the extra again.

Chosen in a 2026-10 benchmark (44 hand-labelled frames, RTX 5090; gate:
whole-episode OCR ≤ half the runtime, i.e. ≥ 4 frames/s at 2 fps):

| engine | content CER | missed | fps | note |
|---|---|---|---|---|
| v5 server det + v6 medium ja rec | 1.5 % | 0 | 6.2 | chosen; stable boxes (σ 1–3 px) |
| v5 server det+rec | 4.0 % | 0 | 6.8 | Chinese glyph drift (歷, 宽) |
| v5 mobile | 7.2 % | 5 | 10.5 | boxes jump up to 167 px; breaks tracking |
| v6 medium (det+rec) | 6.2 % | 8 | 8.3 | drops small coloured chips |
| YomiToku | 6.7 % | 2 | 7.8 | 76 garbage lines; CC BY-NC-SA |
| v5 det + PaddleOCR-VL-1.6 rec | 1.9 % | 0 | 1.8 | best overall, too slow per frame |
| Surya / EasyOCR / manga-ocr | ≥ 13 % | | | rejected |

PaddleOCR-VL-1.8 was checked on 2026-12-04 as the recognizer behind the v5
det. It ran on 67 new hand-checked card lines, through transformers, with the
recognizer timed alone. It reads best, at 1.4 % CER against v6 medium's 4.8 %
and VL-1.6's 11.5 % in the same harness. It runs at only about 1 frame/s,
loops on noise boxes, and emits `<ruby>` tags. It is too slow per frame.
Re-reading one crop per card line is untested
([report](../../../docs/reports/2026-12-04_mai25-paddleocr-vl18.md)).

Whole-frame OCR-VLMs (PaddleOCR-VL, HunyuanOCR, DeepSeek-OCR-2) run at
0.3–0.8 fps; general VLMs (Qwen-VL) are out by the owner's choice (VRAM,
time). Measured on two 24-min episodes read from the NAS: ~10 min scan
(beside the translation) + ~5 min selection (now on the critical path,
accepted for selecting beside the final subtitles).

## Policy

- The selector joins the shared `name_span_rules()` (translate-pipeline):
  a name on a card keeps the span the card writes.
- The chunk translator never selects or sees telops: the weaker model only
  translates. Selection belongs to the `telop` model, after finalize, so card
  wording follows the final subtitles and briefing.
- A recurring text is explained once, when it first comes up (`returning.py`): kept for
  as long as its text a translation stayed up far too long (owner's call, 2026-10-27).
- A rule must help most shows it touches, not the reported one (owner, 2026-12-20).
- `prompts/select.md` and `telop_reference.md` stay show-agnostic: no one
  show's card conventions and no examples quoted from the test episodes
  (they inflate those tests and hide consistency gaps). A show's convention
  goes in its `instruction.telop`.
- Do not force what OCR cannot read (a card missing from the scan stays
  missing); guide the rules and the agent instead.

## Acting on feedback

The owner reviews episodes and reports cards by timestamp. Use
`scripts/telop_probe.py` (run it from the Bash tool, which shows its UTF-8
output as is; its docstring lists the commands) rather than ad-hoc scripts.
It rebuilds cards with the working tree's rules from the kept scan, so no
OCR or agent run is needed; a project needs its briefing (after
`prepass`), and a baseline `scan.py` must take `cast` (2026-12-10 on).
Per item:

1. Trace it down the chain before changing anything: `cards <id> <m:ss>`
   (grouping, kind, offered, the last translation), `lines <id> <regex>`
   (raw OCR lines with pixel boxes; match the raw text, since `normalize`
   drops ー・… and punctuation), `frames <id> <m:ss>...` to look. Name the
   stage that went wrong.
2. Fix it at the layer that owns it (below), as a class of card, never
   this episode's text.
3. Measure a rule change on every scanned project: `diff <HEAD's scan.py>`
   (`git show HEAD:src/grillmaster/telop/scan.py > "$TEMP/old_scan.py"`;
   about a minute over a hundred projects, a process per core). Shape the
   rule on a few named episodes of different kinds first (`diff <baseline>
   <id>...`, seconds), judging each change there as better or worse rather
   than driving the count down, then run the archive. Read what it lets in
   or drops elsewhere. A
   rule that fixes the episode but admits logos, sponsor marks, ad copy or
   board entries elsewhere is rejected. OCR boxes include decoration and
   vary for the same text (one corner title 46 px vs 77 px tall), so size
   thresholds are weak signals. Diff entries you cannot call improvement
   or regression go to the owner as images from `review <HEAD's scan.py>`
   (boxed before/after stills), sent straight into the conversation, each
   with a Chinese line on what the card is and your verdict. The owner
   does not read Japanese: never report cards by their text alone, and
   never as a page to open.
4. Lock each settled case into `tests/telop/test_scan.py` with its real
   boxes (`lines` prints them to ~1 px): the reported card, and any card a
   rejected rule broke elsewhere. A gap with no fix yet is a strict
   `xfail`. The suite accumulates, like `tests/asr/test_srt_builder.py`;
   a new rule must pass every case.
   A placement change is measured the same way with `placement HEAD` (any
   git ref from 2026-12-20 on: its whole package places one side, so a
   change in any module shows): the kept translations of every selection
   placed by both, burned in with the dialogue, before/after per moment.
   Show those, not boxes, whenever the question is where a translation
   lands. `diff` reads every project; one it cannot read is
   migrated to the current format, never skipped. `placement` reads each
   video twice: name a dozen or two projects of different kinds, not the archive
   (owner, 2026-12-21).
5. When no general fix exists, report the cause and the options instead
   of forcing one. Mind intro cards: name, group, age and profile lines
   group into one card; a rule on single lines (length, digits) splits or
   strips them.

For where a translation lands, `placed <id> <m:ss>` says how each is set. Put the bare
still beside it and name the cause before touching a rule:

| On the picture | Look at | Usual owner |
|---|---|---|
| a note far from its text, or over too much of it | the `lines` box against the still | `scan.TrackedLine.box`, `ocr.text_box`, `margin.py` |
| notes out of line, too small or too big | the texts' own boxes and heights | `align.py`, `margin.note_size` |
| hard to read, or not the card's colours | `placed` prints each line's look and accents; the still | `colours.py`, or what the model read |
| the wrong words stand out, or none | `accents` in `cards.json` and in the item | `colours.py`; the pairing is the selector's |
| translations crowded, or notes for a few cards | how many come up within 1.5 s | `settle._crowds` |
| a note over its own text | `placed`: no room around it | `margin.py`; too long or rows run together are the selector's |
| a held or handwritten board, a sign translated | the selector's frames: was the piece edited in? | `select.md` |
| item missing, two cells in one entry | `cards`: what the selector was given | `select.md`, `preview.py` notes |

Say which of these it is and whether it is the program or the selection: a
selection is only as good as its run, and old ones are not cared for (owner,
2026-12-20). Then shape the rule on the reported moment and a few others,
run `placement HEAD` on a sample of projects, and look at every moment whose
place or presence changed: a rule that
fixes the report and breaks a moment elsewhere is made a fallback or gets the
condition that tells the two apart, never a constant for one screen. Lock both
in `test_screen.py`. Send the owner the original, before and after side by
side with a Chinese caption, the flaws left included.

Where a fix belongs:

- **Pre-filter rules** (`scan.py`, deterministic, before any agent): only
  what one line's or card's text, box and timing decide and is noise in
  every show: confidence, duration, one character, no kana/kanji,
  long-running fixtures; speech echo is marked, not dropped. The bar: the
  cross-episode diff loses no real card.
- **Placement** (`placement.py`, `settle.py` and what it uses,
  deterministic, after selection): where a
  correctly grouped and selected card's translation lands: the costs and
  spots above. Lock cases in `tests/telop/test_render.py` and
  `test_screen.py` with real boxes.
- **Selector agent** (`select.md`, show-agnostic): anything needing
  meaning or context: edited caption vs scene text, logos/titles/ads,
  running readouts, echoes of speech, what a viewer needs, wording and
  consistency, English parts. A show's own convention goes in its
  `instruction.telop`.
- **New step or algorithm** (propose with measurements, owner decides):
  when the signal is across lines or time rather than in one line, so
  neither a single-line rule nor the prompt can see it: same text in
  another place or form (below), a box whose text keeps changing (a
  readout). Expect these to need a richer model of the scan
  (positions, layouts, sequences), not another threshold.

Known gap (2026-12-21): two texts side by side that OCR reads as one now and then swap
their tracks, so one comes up late (チャンスの時間 #390, 43:25). Four ways to follow
them through it were tried and dropped: each lost whole texts to fragments or missed
the reported case
([report](../../../docs/reports/2026-12-21_telop-slanted-and-joined-text.md)).

Known gap (2026-10-27): whether a text recurs is judged by text alone,
wherever and however it appears (only labelling looks at places and sizes,
above). A corner label's text reused elsewhere is absorbed: an
intro name plate whose name is also a long-running label (one with a
fresh line, such as a date, keeps its rows: `_rows_of`), a small card
(big ones come back as title cards, above). Size/orientation
"set apart" exceptions were measured and rejected (on other episodes they
mostly admitted logos, sponsor marks and boards). Recurrence counted only
at a line's own place was measured and rejected for labelling (2026-10-29):
memo labels alternate between rows, and a plate's group name recurs only
as the corner title. A plate re-shown each time its guest speaks comes
back as a cast plate (above) only when the briefing names the guest.

Scene text seen once (a poster, a whiteboard) still reaches the selector,
which drops it (the reference tables keep it on purpose: it tells glossary
and proofread what is on screen). Boards people hold up or write on are scene
text too, also when the talk is about them, and over a filmed board only the
edited graphics are translated (owner, 2026-12-20); "added in editing" stands
before every rule to keep a card, since a rule to keep boards the cast deals with
had let them in. Filtering scene text by box motion was measured and
rejected (2026-10-29, 22 selections): a card whose box keeps moving between
same-reading frames is ~5 % of those offered and kept 1 % of the time (19 %
when still), but zooming, bouncing or shaking overlays move too, some
translated; tripod shots and short cards are not caught.
