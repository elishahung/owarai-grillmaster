---
name: postprocess-and-packaging
description: >-
  Agent post-processing and deliverable assembly under `src/grillmaster/`: `postprocess/`
  (refine, glossary check, optional proofread), `extras/` (cover, date research), `subtitles/`
  (skeleton check, finalize to video.cht.srt), `package/` (folder, NVENC render, remix,
  pools, inserts, the composed video.cht.ass) and their glue in
  `stages/{refine,glossary,proofread,finalize,cover,date_research,compose,package}.py`,
  `pipeline/side_tasks.py`, `pipeline/delivery.py`. Read this before changing refine, glossary
  check, proofread, cover, date research, titles, finalize punctuation, ASS styling, or packaging.
---

# Post-processing, finalize & packaging

Agent execution (`AgentTask`, outputs, capabilities, MCP tools, sessions) is
**agent-orchestration**; stage registry, ledger, `grill reset` and layout rules
are **project-architecture**; the chat-panel layer is **live-chat**. Domain
modules take explicit inputs and never import `project`/`config`; only
`stages/` binds `ProjectLayout` paths to them.

## Refine and glossary check (`postprocess/`)

Mandatory stages, models `[agents.models] refine` and `glossary`. File-writing agents whose `workdir` is
their stage dir; other inputs are absolute paths in the prompt, project root
readable via `add_dirs`. Tools: `get_frames` (into the stage's `frames/`) and
`check_srt` against the pass's input SRT. Prompts (`postprocess/prompts/*.md`)
own semantic rules and get `ProgramRules.instruction_text(<stage>)` appended.

- The Japanese source refine, glossary check and proofread (`aligned.tsv`
  `ja` column) see is `.subs/ja.voiced.srt` (diarized `[V<n>]` voice tags);
  their prompts judge subject/point of view per speaker run, not per block.
- **Refine** (`RefineInputs`): `.work/10_chunks/merged.srt` →
  `.work/11_refine/refined.srt` (required) + `report.md` (optional); reads the
  effective briefing. How much refine rewrites depends mostly on its model
  (gpt-6.2-sol edits ~3× the blocks 6.1 did, same effort), so compare chunk
  models by refine edit rate only under one refine model.
- **Glossary** (`GlossaryInputs`): `refined.srt` → `.work/12_glossary/checked.srt`
  (required), optional `report.md` and `briefing.candidate.json`. Reads the
  pre-pass briefing, `.subs/ja.voiced.srt`, and `.subs/ja.official.srt` if present
  (adds `official_subtitle_reference.md`: CC outranks ASR). The fixed glossary
  (`glossary/fixed_glossary.json` + `.md`) is copied into the workdir and
  removed in `finally`. Latin/kana-run blocks are listed as priority hints
  (`suspect_blocks`; an exact curated `zh` term cancels a flag).
- **On-screen text**: with telops on for the project, glossary and proofread
  first wait for the telop scan, then get its offered cards as a reference
  table in the prompt (`telop_reference.md`: evidence for names and misheard
  lines, a lead not ground truth, never copied into the dialogue). No scan
  (failed side task) → the stage fails.
- **Parent** (`--parent`, serial, `--parts`): glossary and proofread get the
  parent's effective renderings (`_shared.parent_section`,
  `parent_renderings.md`: names, terms, catchphrases; no summary). Consistency
  wins over refinement (a verified kanji name does not replace the parent's
  romanization); only a plainly wrong rendering or the fixed glossary changes one.
- **Validation** (failure = repair round): `_shared.check_skeleton` →
  `subtitles.structure.check_aligned` (count, indexes, timecodes, non-empty).
  Glossary also needs `report.md` if the SRT or briefing changed, and a
  candidate that parses as `Briefing`.
- **Briefing promotion**: after acceptance `finish_glossary_check` writes the
  candidate to `.work/12_glossary/briefing.json` only if it differs from
  `.work/09_prepass/briefing.json` (else removes it; `_shared.settle_briefing`,
  shared with proofread), then deletes the candidate. A correcting stage reads
  `layout.briefing_before(itself)`; downstream reads
  `layout.effective_briefing()` (proofread copy, else glossary copy, else
  pre-pass).

## Proofread (`postprocess/proofread.py`, optional)

`--proofread` / `[features] proofread`, model `[agents.models] proofread`,
meant for a second model family. It edits, but never writes files: Python builds the dossier
(`aligned.tsv` ja/zh per block; `history.md` earlier versions of changed
blocks, seams from `split_source`, Latin/kana suspects by number; the
briefing JSON) and sends it inline in the prompt (as a file it cost
paged-read turns), keeping table copies in `.work/13_proofread/`; existing
frame dirs are listed. The agent (`get_frames`, `requires={WEB_SEARCH}`, no
`check_srt`) answers `ProofreadAnswer` through the schema: `fixes`, and a
`BriefingPatch` (a replacement per corrected top-level field, null keeps it;
only changed fields cost output tokens) with `briefing_changes`
(`BriefingField` + item/reason/evidence). Validation (repair round): a fix
quotes its block's current text, changes it, no empty line, one per block,
`name_term` cites evidence; the patched briefing is valid and its changed
fields equal the explained ones. Python then writes `answer.json`,
`report.md` (fixes + Python-computed briefing diff), `proofread.srt`
(checked + fixes) and `briefing.json` only when changed (both deleted at
stage start). With `[features] proofread_watch_clip` the
session also gets `watch_clip` (speech from Scribe unless `[watch_clip]
speech = false`, + Meta Muse scene and an optional `question`, not
`[agents.models]`; テロップ from the telop cards when telops apply, else
from Muse; the preflight needs
`META_API_KEY` and, with speech, `ELEVENLABS_API_KEY`; spans under
`.work/13_proofread/watch_clip/`) plus `watch_clip_guidance`
(`proofread_watch_clip.md`; its テロップ rule from
`proofread_watch_clip_ocr.md` (a lead, like the OCR table) or
`proofread_watch_clip_captions.md` (Muse: check the frame before a fix
rests on it); its 発話 rules from `proofread_watch_clip_speech.md` only
with speech: another recognizer's hearing, "about as accurate as `ja`,
possibly less", spelling not trusted; agreeing with `zh` keeps it), for
ASR-suspect lines. The stage adds the cost of the span records new since
its start to `watch_clip_cost_usd` (also when the proofread fails; never
cleared on reset) and appends it to its step result. Finalize reads
`layout.effective_subtitles()` (proofread, else checked); a proofread reached after finalize ran is recorded as skipped (it
would never be delivered) with a warning naming `grill reset --from proofread`.

## Finalize (`subtitles/finalize.py`, `subtitles/ass.py`)

`effective_subtitles()` → `video.cht.srt` at the project root, sharing
`video.mp4`'s stem so players auto-load it (declared `outputs`; no
`.work/14_finalize/`). The
dialogue's ASS (`render_ass`/`write_ass`/`dialogue_line`) is rendered from
the SRT where it is drawn: `.work/package/dialogue.ass` and `video.cht.ass`. Deterministic, the last pass over the dialogue: name spacing (effective briefing
names + curated Han/kana-Latin `zh` from the fixed glossary, longest first),
then Netflix-TC punctuation (incl. a model's spaced or punctuation-led
`/`/`／` speaker separator: two `-` lines when that fits a one-line block,
else one `／`, never a comma; unspaced `1/2`, `A／B` stay; a block of 3+
lines with several voices folded to two `-` rows by `_fold_turns`, voices
sharing a row split by `／` (`-A／B` / `-C`). The chunk agent writes one `-` line per voice
regardless of count; folding is refine's job, `_fold_turns` its guarantee),
then `close_quotes_per_block`: a quote carried over several blocks is closed
and reopened in each (Netflix TC), in `-` lines only on the voice closing
it; an unclosed or ambiguous run stays as written (a quote read out between
other voices' interjections is one: the chunk and refine prompts own the
per-block rule, this pass is the net), then `fit_text`: a line wider than the full
canvas (1900 px) is broken into rows (libass breaks only at a space, so CJK
ran off both edges), its row-final `，、；。` dropped. The break lives in the
text (SRT + ASS, the archived deliverables; owner's call over breaking only
at burn time), so telop placement reads every row from `video.cht.srt`; the
chat `side` layout's narrower room is not re-broken.
`subtitles/ass.py` holds canvas, font, margins, dialogue style (outline and
shadow on a 60 % black `BorderStyle` 4 box: libass draws one box per event,
which `dialogue_rows` mirrors for telop placement) and the
shared `LineBreaks` (telop uses it too: after the pause nearest an even
share within `uneven`, dialogue 35 % in `finalize.DIALOGUE_BREAKS`, telop
20 %; not after a colon; never before closing punctuation or a slash, after
opening punctuation, or inside a Latin run); a change hits every package.

## Extras (`extras/`)

Cover and date research are side tasks (`pipeline/side_tasks.py`): start after
their `start_after` stage on a thread, never fail the run, joined on manager
exit even when a stage failed, skipped entirely by `--break-after`; done =
`state.side_tasks.<key>` record.

- **Cover** (after `download`; `--cover` / `[features] cover`; model `cover`,
  `requires={IMAGE_GENERATION}`, codex only): `poster.jpg` staged into
  `.work/side/cover/`, the agent's `cover.png` moves to the root. Root cover = hit.
- **Date research** (after `metadata`; `--date-research` / `[features]
  date_research`; model `date_research`, `WEB_SEARCH`, `workdir=None` = throwaway temp
  dir): verdict cached at `.work/side/date_research/result.json` (corrupt = redo);
  `DateResearchRecord` feeds `effective_broadcast_date`. Moot once a date or
  record exists; a cached verdict is applied even when skipped (`_on_skip`).
  The context carries the TVer on-air label: a stated year or a year-less
  month/day is authoritative in the prompt.

## Compose (`package/compose.py`, `stages/compose.py`)

Delivery step before package, every complete run (also after `grill telop`
/ `grill notes`, and in `grill package`): root `video.cht.ass` = the
`video.cht.srt` dialogue (drawn last) + `.subs/telop.cht.json` + the notes,
each style once in the header; `--no-telop` / `--no-notes` leave a layer out and an unreadable
JSON is left out with a warning, as the burn-in does. The one ASS players
load; a hand-edited JSON reaches it here. Its `outputs` make any `grill
reset` remove it until the next complete run.

## Packaging (`package/`, `stages/package.py`)

Delivery step, not a stage: no ledger entry, runs every complete run when
`[paths] package` is set, or alone via `grill package <dir|id> [--remix [pool]
| --no-remix] [--no-trim] [--chat-layout] [--crop WxH]`. In a run it comes after the archive move
(`delivery.run_archive`), so with `[paths] archive` set it reads the archived
copy; a failure there raises `ArchivedDeliveryError` naming
`grill package "<archived dir>"`. `grill archive <id>` retries only the move.

`preflight` (in `Pipeline.check`, before any stage): `[paths] package` must
be a directory and the remix/insert pools must exist (program rules only once
the state knows the series/channel).
`_run` order: require `video.mp4`, `video.cht.srt` → remix pool (`--remix`
or `--no-remix` wins, else a `remix = true` program uses `package.remix_pool`;
a missing pool fails) and inserts → `require_pools`, `check_replaceable(destination)` (a
locked old deliverable fails now, not after the render) + `plan_remix`
**before any cursor moves** → burn plan → `deliverable_dir` (staged
`<name>.partial`, swapped in only on success). Inside: plain copies first
(`cover.png`|`cover.jpg`, `info.json` = titles, `episode`, `briefing.prompt_dict()`,
left out with a warning when the project has no briefing, `refine.md`/`glossary_check.md`/`proofread.md`
if present, inserts), then the render. Titles have no agent: the pre-pass
writes the briefing's `episode` (translate-pipeline), glossary check and
proofread correct it, and `titles.deliverable_titles` composes
(完整翻譯 = `title`, 企劃 = `project` unless null) as `<nickname or
program>:<content> <YYMMDD>`, so a nickname edit needs no agent run. The whole
line takes at most `TITLE_MAX_LENGTH` (80) characters: code drops trailing
hashtags, then cuts the end between phrases with `…`; `content` and `episode`
keep the full title, so the prompts ask for no length. Destination
`naming.package_destination` (computed in `stages/package.py`): flat
`YYMMDD_<id>_<name>` (`<id>_<name>` undated), only the name tail MAX_PATH-trimmed.

**Burn plan**: dialogue (`.work/package/dialogue.ass`, from the SRT) alone, or with translated chat and layout ≠ `none` the
panel at `.work/package/chat.ass`; `side` also shrinks the picture into a box
(scale+pad after the look), `overlay` keeps the full frame. The dialogue is
always the last layer (`BurnPlan.top`; other layers go in `under`): nothing may cover it. Translated telops
(`.subs/telop.cht.json`, telop skill) slide in under it, from `.work/package/telop.ass`,
then the notes (notes skill, fixed at the top) from `.work/package/notes.ass`.
Layers must sit under the video's dir (ffmpeg runs there with relative names).
**Crop** (`--crop WxH`, `RunOptions.crop`, `render.FrameCrop`): the look's
own centre crop takes that size (`BurnPlan.frame_size`; 16:9, even, inside
1920x1080; refused with the `side` layout, which shrinks the picture, so a
translated chat needs `--chat-layout overlay|none`). The layers stay on the
1920x1080 canvas, which libass scales onto the crop, so the dialogue and
notes (given `picture_on_canvas.visible`) keep their usual place on the
smaller frame; the picture's box on the canvas (`BurnPlan.picture_on_canvas`)
is the frame zoomed past the canvas, so telops stay by their cards (telop
skill). Remix noise is fitted to `frame_size`.

**Render recipe** (`package/render.py`; every value measured, do not "clean
up"): scale, 0.2° rotate `bilinear=0`, crop to the output size (1920x1080,
or `--crop`'s), eq/hue,
`noise=c0s=4:c0f=t+u`, canvas (side box), ASS (after rotate, source timestamps), trim,
`setpts=PTS/1.03`, yuv420p @ 29.94. Audio: band-limit, rubberband tempo 1.03 / pitch 1.01, 44.1 kHz
stereo, -54 dB pink bed (`amix=normalize=0`). `h264_nvenc` p4/hq/VBR `-cq 21`,
maxrate 24M, no `-b:v`. The source's first 3 s are dropped (`package_lead_trim`
over `ProjectState.section.start`: a later `--parts` part or a `--start` cut
keeps its head; `--no-trim`, `RunOptions.trim`, keeps it always); each output is probed
against usable/1.03 (same length = failed speed-up; short = SMB/VPN truncation).

- **One ffmpeg process, one filtergraph**: video parts (`-vf`, `-an`) and one
  audio pass (`-filter_complex`) are separate processes, muxed by `concat_copy`.
- Audio is never split; video splits into ≤ 3 parts (≥ 120 s, whole-frame
  boundaries). `EncodeLanes`: 3 NVENC sessions + 1 audio lane across all outputs.
- `-copyts -start_at_zero -ss` before `-i`; map video by index (`0:v:0`),
  never bare `0:v` (cover-art mjpeg streams).

**Remix**: the post-trim range splits into the fewest parts (≥ 2, each
60 s–10 min of source) whose cuts all snap to `video.cht.srt` cue gaps or
boundaries: each cut targets an equal share of what remains (no short last
part), and a cut that cannot snap within its window adds a part; a range
under two parts stays whole, an unsplittable one (a > 10 min cue) fails.
`N.mp4` = noise head + content + noise tail (each ~60 s, format-only fit;
< 120 s, shorter if the pool file is), video stream-copied, audio re-encoded;
a segment's scratch (parts, head, tail, target) is deleted once it passes
its duration check.

**Pools** (`pools.py`): `<package>/pools/<name>/` with contiguous `001.*`… and
`.cursor.json` `{index, seconds}` under `.cursor.lock`. Draws advance the cursor
**before** use (concurrent runs never share media; a failed run skips its draw).
Noise walks seconds (`reserve_seconds`); inserts rotate files (`next_file`).

**Inserts**: `[[package.inserts]] {pool, output, when = "remix"|"always"}` copies
the next pool file as `<output><ext>` (`when` stays: inserts are not tied to
remix by design). An insert named by any `[programs.*]
inserts` applies only to those programs. Outputs ≤ 24 chars, not all digits,
not `video|cover|info|refine|glossary_check|proofread`.

## Settings and invariants

- `grill.toml`: `[agents.models] refine|glossary|proofread|cover|date_research`; `[watch_clip]
  speech|model|effort`; `[features]
  cover|date_research|proofread|proofread_watch_clip`; `[paths] package|archive`; `[package]
  remix_pool` (default `"default"`), `[[package.inserts]]`;
  `[programs.series|channel."X"]` `nickname`, `remix`, `inserts`, `instruction.{common,refine,glossary,proofread}`.
- Agent-written stages discard old output on re-entry: the runner deletes all
  declared `FilesOutput` files before each attempt; the ledger is the only
  completion marker (`grill reset` to redo).
- No stage rewrites another stage's output (hence the glossary and proofread
  briefing copies).
- Refine, glossary check and proofread join the shared `name_span_rules()`
  (translate-pipeline) to their instructions; their prompts and the fixed
  glossary guide point at "Name span" instead of restating it.
- Read agent SRTs via `core.srt.read_srt_file` (`utf-8-sig`; Codex writes a BOM).
- Extras caches hit on fixed filenames; no hash/digest invalidation.
