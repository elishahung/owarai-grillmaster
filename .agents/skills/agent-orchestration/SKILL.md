---
name: agent-orchestration
description: >-
  The agent layer `src/grillmaster/agents/` (AgentTask/AgentJob, AgentRunner,
  strict schema, repair loop, errors, events, `process.py`,
  agy/gemini/codex/claude adapters) and the MCP tool server `src/grillmaster/agent_tools/`
  (`get_frames`, `check_srt`, `watch_clip`, `core/tool_session.py`). Read this before
  touching either package, adding a backend, capability or tool, or changing
  prompts, media, schema, repair, retries, concurrency or session records.
---

# Agent orchestration (`agents/` + `agent_tools/`)

## Invariants

- Every agent call goes through `AgentRunner` (built in
  `pipeline/runner.py`, exposed as `StageContext.agents`); domain code builds
  an `AgentTask` and never touches an adapter or CLI.
- Child processes are spawned only by `agents/process.py` (agent CLIs) and
  `media/ffmpeg.py`, both as `core.process.spawn_tree` `ProcessTree`s
  (Windows Job Object / POSIX process group, killable after the leader
  exited) held via `track`/`release` in `LIVE_PROCESSES`. The Claude SDK's
  CLI is `adopt_tree`d by `RegisteredTransport` after `connect` (Job Object;
  failure → `AgentConfigError`) and its tree always ends on `close`. Abort
  (TUI/CLI) and `atexit` call `kill_all()`: it latches the process-wide
  `core.process.ABORT` (new spawns then raise `ProcessAbortedError`), then
  kills every tree.
- `agents` and `agent_tools` never import `config`/`project` (import-linter
  `domain-purity`); `ModelSpec`, `Role` and `ToolSession` live in `core/`.
- No silent degradation: missing capability/model/input file or a non-strict
  schema raises `AgentConfigError` before any slot is taken.
- Workspace isolation: agy, gemini and codex load every `AGENTS.md`/`GEMINI.md`
  and `.agents/` skill from their cwd (and agy's `--add-dir`s) up to the
  nearest `.git`. `workspace.seal_workspace_root` puts an empty `.git` file at the
  root holding all agent workdirs and inputs (the pipeline seals
  `projects/`), so a surrounding checkout's dev rules never reach a task.
- A thin layer of our own over the four CLIs, not ACP or an agent framework:
  agy has no native ACP and ACP has no structured output. The event vocabulary
  borrows ACP's; only the gemini adapter speaks ACP to its CLI (`_acp.py`).

## Task API (`task.py`, `schema.py`)

- `AgentTask[T]`: `name` (e.g. `chunks/0001-0119`), `role`, `instructions` +
  `prompt` (sent as ONE user message on every backend), `session_dir`,
  `workdir` (cwd and writable root; `None` = temp dir; concurrent tasks may not
  share one), `output`, `media`, `tools`, `builtin_tools`, `add_dirs`, `validate`
  (raises `ValidationFailure`), `requires`, `max_repairs=3`, `attempts=1`,
  `handoff` (`Handoff(role, instructions)`, not with `FilesOutput`).
- Media (`adapters/base.py`): one tuple of `Media(kind, path)`, `MediaKind`
  IMAGE/AUDIO/VIDEO. `MEDIA_KINDS` gives each kind its capability and whether
  it carries sound (a handoff drops those); a new kind is an entry there plus
  the adapters that take it (gemini's `MEDIA_BLOCKS`, a `view_file_section`
  heading for a `VIEW_FILE` backend).
- `ToolAccess` (the CLI's built-in tools; grill MCP tools come with `tools`):
  the runner gives WRITE to a `FilesOutput`, READ otherwise, NONE to a task
  with `builtin_tools=False`. Mapped once per adapter:
  claude's `BASE_TOOLS`, gemini's `TOOL_SETTINGS`; agy and codex have no
  switch (READ = WRITE there) and lack TOOL_ISOLATION, which NONE requires.
- Outputs: `TextOutput`, `SchemaOutput(model)` (see `schema_delivery`),
  `FilesOutput(required, optional)` (both deleted before each attempt). A
  failed parse is a `ValidationFailure`, i.e. a repair round.
- `run(task) -> AgentResult` or a classified `AgentError`. Fan-out uses
  `run_jobs(jobs) -> list[JobFailure]` with `AgentJob(name, prepare, accept)`:
  `prepare` builds the task on the worker before it takes a slot, `accept`
  persists the result right after its session. An exception fails only its
  job; failures return in input order and the caller raises after the batch.
  Ctrl-C cancels the runner and unstarted jobs; running ones end without a
  new turn and accept what succeeded. After an `AgentQuotaError`, jobs of that
  backend that have not entered `run` fail at once with `AgentQuotaError`;
  other backends' jobs continue.
- `strict_json_schema`: refs inlined, all properties required,
  `additionalProperties: false`, object root; free-key dicts and recursive
  models are rejected (use `T | None`, lists of objects). Pydantic is the judge.

## Roles and capabilities

`grill.toml [agents.models]` → `AgentModels.specs()` → `dict[Role, ModelSpec]`:
one required key per agent step (`Role`: prepass, chunk, repair, reveals,
refine, glossary, proofread, telop, notes, date_research, chat_translate,
cover; no fallbacks), written `backend/model[/effort][/fast]`
(default `high`; `/fast` requires FAST_MODE, checked for the role and a
handoff role). `[agents] max_concurrent` (default 10) sizes the semaphore
of one grill process (concurrent processes each get their own);
`timeout_minutes` bounds each turn (process watchdog; `asyncio.timeout` for
Claude), not the session.

All adapters declare IMAGE_INPUT, SCHEMA_OUTPUT, RESUME, MCP, WEB_SEARCH; agy
and gemini have AUDIO_INPUT, only gemini VIDEO_INPUT (a picture+sound clip),
claude and gemini TOOL_ISOLATION, only codex IMAGE_GENERATION and FAST_MODE. Required =
`task.requires` (what inputs cannot imply: IMAGE_GENERATION for cover,
WEB_SEARCH for prepass/date research) + derived: schema→SCHEMA_OUTPUT,
`max_repairs > 0`→RESUME, each media kind→its `MEDIA_KINDS` capability,
`builtin_tools=False`→TOOL_ISOLATION, tools→MCP,
a tool that shows stills on a `NEXT_MESSAGE` backend→RESUME + IMAGE_INPUT.
Stages check `runner.capabilities(role)` (`accepts_audio`) before adding audio.

## Adapters (`adapters/`, loaded lazily by `AdapterRegistry`)

`base.py`: `media_delivery` (`ATTACHED`, or `VIEW_FILE`: the runner lists
absolute paths to open in one parallel turn), `tool_image_delivery` (frames
tool images: `INLINE`, `VIEW_FILE`, or `NEXT_MESSAGE`: the runner writes
`tools.json` with `pending_frames` = `<session>/frames_pending.txt`,
the tool returns text and appends paths there (`core.tool_session`
`leave_`/`take_pending_frames`), and the runner resumes with
`prompt.frames_message()` + those images; not a repair, at most
`MAX_FRAME_TURNS`, counted as `frame_turns` in `result.json`), `schema_delivery` (`NATIVE`; `FINISH_TOOL`: the runner
tells the model to submit through `finish`, agy otherwise prints the JSON and
its own nag costs a full-context turn; `PROMPT`: the runner states the schema
and reads the answer from `FinalOutput.text` with
`schema.json_object_answer(lead_in=True)`), `preflight`, `session()` →
`AgentSession` (`start`/`resume(session_id, TurnRequest)` → `SessionHandle` →
`FinalOutput(session_id, text, structured, usage, defects)`; `close`, called
by the runner when the session ends). agy, codex and claude are
`PerTurnAdapter`s (each turn its own process); gemini keeps one process per
session. Closing `events()` early stops the turn (the CLI tree is killed). A resume repeats
model, workdir, tools, tool access and schema with a new `message`; its
`media` are only a defect's resends or requested frames, never the start
turn's.

- **agy**: `--input-format stream-json --output-format stream-json -p=`, one
  text-only stdin line, stdin closed on `result`; a tree still running
  `RESULT_EXIT_GRACE_S` (30 s) later is killed and the answer kept (agy
  1.4.1 at times never exits). Model id `<model>-<low|medium|high>` checked against `agy models` (success cached
  for good; a failure answers every task for 60 s). Audio not
  opened by a finished file-read step → `TurnDefect` resending it; since
  1.5.3 the stream names the model's `view_file` steps `read_file` with a
  `Path` parameter, so a CLI rename here silently turns every audio turn
  into repair loops.
  `--json-schema` output trusted only if `finish` ran this turn, else a JSON
  object in this turn's final message (one json fence stripped). MCP from
  `<workdir>/.agents/mcp_config.json` (deleted when no tools). Resume
  `--conversation`. `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GOOGLE_GENAI_API_KEY`
  are stripped so agy stays on the subscription login (its only isolation
  from user settings). Repair wording must never forbid tool calls: `finish`
  is a tool. MCP image results reach the model only as offloaded files it
  must `view_file` (one more turn), so the prompt says so.
- **gemini** (gemini-cli; Code Assist login, needs `GOOGLE_CLOUD_PROJECT`):
  one `gemini --acp --approval-mode yolo
  --allowed-mcp-server-names grill` process per session (JSON-RPC on
  stdin/stdout: `initialize`, `session/new`, one `session/prompt` per turn,
  the watchdog `HANDSHAKE_TIMEOUT_S` (180 s) for the first two, then restarted
  per turn). Not `--resume`: a resumed process
  estimates the stored history counting audio by base64 length (3.8 MB ≈
  1.27M tokens), so it compresses the audio away or refuses every later turn
  without a model call. Media go inline as base64 `image`/`audio` blocks (a video
  rides an `audio` block with `video/mp4`: gemini-cli passes any block's
  mimeType on as `inlineData`; the
  token cost of agy's `view_file` turns is the reason this backend exists);
  `preflight` refuses unknown suffixes and over 100 MB of base64-encoded attachments (the Gemini
  API's inline limit; Code Assist took 21.6 MiB, the top was not probed). ACP text is not
  parsed for `@`. Image tool results are broken through Code Assist (400 on
  3.5/3.8-flash, garbled text after the image on 3.1-pro/flash-lite, the
  nested format drops the image), hence `NEXT_MESSAGE`; `SchemaDelivery.PROMPT`.
  agy and gemini share `_google.py` (key stripping, `mcpServers` entry).
  Effort → `thinkingLevel` (`thinkingBudget` for
  `gemini-2.5*`), the MCP server, `model.compressionThreshold: 1000` (a
  compression would summarize the audio away) and
  `context.includeDirectoryTree: false` (a listed `audio.ogg` lured a model
  into ffmpeg via the shell and a false "audio missing" claim) and the
  `ToolAccess` (READ: `tools.exclude` of the shell, `write_file`, `replace`:
  a pre-pass curl'ed Google instead of `google_web_search`, a clip
  transcription got whisper'd and the project tree browsed, glossary check copies
  files with it; and of `read_file`/`read_many_files`: a chunk re-checking a
  line read its `audio.ogg`/frames, media in a tool result → the 400 above;
  NONE: `tools.core` = [`list_background_processes`], an
  allowlist that leaves MCP tools and keeps one inert built-in because the
  API answers a request without any function with a 400, plus
  `skills.enabled: false`, since `activate_skill` is registered again
  outside `tools.core` when a skill exists; verified live) go into
  `<workdir>/.gemini/settings.json`, read only because
  `GEMINI_CLI_TRUST_WORKSPACE=true` trusts the workdir. Model ids are
  gemini-cli's (`gemini-3.1-pro-preview`, not agy's `gemini-3.1-pro`); with
  media attached, an unknown id or an oversized request ends with
  `stopReason: max_tokens` (no model call) → `AgentConfigError`. Tool calls
  arrive titled `name(arg: value)` without raw arguments. JSON-RPC error
  codes are HTTP statuses (500 = none). A "no capacity" error leaves the
  process alive; gemini-cli rolls back a refused prompt but keeps a turn
  refused after a finished tool call, so the error names the session and
  `turn_kept` = a tool finished this turn. Same API-key stripping as agy.
  Each session runs in its own `GEMINI_CLI_HOME`, a temp dir with copies of
  `HOME_FILES` (login, user `settings.json`) deleted on `close`: no user-level
  `GEMINI.md`, skills or policies load, and the raw stream is the only record
  (the module docstring has why a shared home stalls concurrent startups).
- **codex**: `codex exec --json … -`, `--ignore-user-config`, sandbox bypassed,
  `--image` on the start turn only, `--output-schema` (last `agent_message`),
  `-c mcp_servers.grill.*` (codex strips the MCP server's env, so
  `env_vars` names every variable of the grill process; `tool_timeout_sec`
  = the turn timeout, default 60 s), `-c tools.web_search=true` only when
  required, `-c service_tier=fast` for a `/fast` spec (codex maps it onto the
  model's tier, `priority` for gpt-6.1-sol; a tier the model does not
  advertise is dropped with only an `error` item, which the parser turns into
  `AgentConfigError`).
  `exec resume <thread>` has no `--cd`: the process cwd is the workdir. No
  `--ephemeral` (resume needs the stored thread), so sessions accumulate in
  `~/.codex/sessions`. `--ignore-user-config` skips only `config.toml`: the
  user's `~/.codex/AGENTS.md` still loads (no switch short of `CODEX_HOME`).
- **claude**: SDK `query()` under `asyncio.run` on a per-turn thread (the only
  module allowed asyncio); `setting_sources=[]` + `strict_mcp_config=True`
  (like codex's `--ignore-user-config`: the user's own settings, MCP servers
  and CLAUDE.md never reach a grill session), our one-paragraph
  `SYSTEM_PROMPT` (batch independent tool calls in one turn), `tools` =
  Read/Grep/Glob/WebSearch/WebFetch (+ Write/Edit/Bash for WRITE; none for
  NONE) with `ENABLE_TOOL_SEARCH=false` (the default set inflated every prompt and hid
  MCP/web tools behind ToolSearch turns), `max_buffer_size` 64 MiB (inline
  `get_frames` stills passed the 1 MiB line cap), base64 image blocks,
  `output_format`, `resume=`.
  Stream-captured rate-limit and error details win over the SDK's opaque
  exception.

## Runner loop (`runner.py`)

- Each attempt gets a fresh session dir (`session/` or `session_<label>/`,
  retries `session.2/`, …, a handoff `session_fix/`; names kept short for
  MAX_PATH): `prompt.md`,
  `tools.json` (with tools), `schema.json` (with a schema), `raw.jsonl`
  (verbatim CLI stream; encoded SDK messages for Claude), `result.json`
  (`SessionRecord`); agy adds `agy.log`. Normalized events go only to the
  project's `.logs/events-<ts>.jsonl`, as `AgentActivity` summaries.
- One global slot is held from the first turn through every repair. Pending
  frames (`NEXT_MESSAGE`) first, then adapter defects, then parse +
  `validate`; a failure resumes the same session
  with only `prompt.repair_message(...)`, so the agent keeps its context
  (heard audio, fetched frames) and the prompt is not resent. Exhausted
  repairs → `AgentOutputError`.
- Handoff: with `task.handoff`, every `ValidationFailure` (parse or
  `validate`) ends the session as outcome `handed_off` instead of resuming
  it (a resume resends attached audio, and a resumed gemini shifted a whole
  chunk by one index). The handoff role then runs the task with the
  handoff's `instructions` (the no-audio rendition) and `add_dirs` (default
  none: the task's often exist only to reach the audio), no media with sound, the same
  prompt + `prompt.handoff_section(failed output, failure)`, images, tools,
  output and validator, in `core.paths.handoff_path` (`session_fix/`) with
  its own attempts and in-session repairs. Both roles are checked before any
  slot. Adapter defects still repair in the first session.
  Nested `run`/`run_jobs` inside a slot is
  refused (deadlock). `run_jobs` polls with a timed wait because lock waits
  are not interruptible on Windows.
- Errors: `AgentConfigError`, `AgentQuotaError` (quota/usage-limit phrase,
  any status), `AgentAuthError` (401 + login hint), `AgentTransientError`
  (timeout, crash, no result, a bare 429/rate limit) and its subclass
  `AgentUnavailableError` ("no capacity available": the server's shortage,
  frequent on gemini-3.1-pro), `AgentOutputError`, `AgentCancelledError`; `classify_failure`: capacity
  phrase, quota phrase, then status (401
  auth, 429 transient, other 4xx `AgentConfigError`), then whole-word auth
  markers, else transient. Claude's rejected rate-limit event and
  `billing_error` are quota too. The only retry loop is in `run`:
  transient → new session (up to `attempts`) after 30 s without a slot;
  unavailable counts apart, retried after 5 s each until
  `unavailable_budget_s` (default 300 s) has passed since
  the task's first refusal — wall-clock, since gemini answers a refusal only
  after ~80 s of its own retries. An unavailable
  error carrying `session_id` (the session survived) is retried in that
  session holding the slot: `turn_kept` → `prompt.continue_message()` without
  media, else the same turn again (`refused_turns` in `result.json`, a
  `RETRY` activity).
- Abort (`kill_all`, a `run_jobs` interrupt) sets `core.process.ABORT` for
  good: the retry wait (`ABORT.wait`) wakes, and no session or repair turn
  starts (`AgentCancelledError`, outcome `cancelled`, never retried). An `AgentQuotaError` latches
  its backend for the runner's lifetime: later tasks on that backend fail at
  once with `AgentQuotaError`; other backends keep running.
- Events: adapters yield `Thought`/`ToolCall`/`ToolResult`/`Message`; the
  runner emits `AgentSessionStarted` (on slot), `AgentActivity` via
  `summarize` (final message by length only) and `AgentSessionFinished`.
- No model-side "cannot hear the audio" escape line: in ~400 archived audio
  sessions every such claim was false (gemini, audio inline), and it failed
  gemini-3.8-flash/low clip transcriptions. Delivery is checked mechanically
  instead: `ATTACHED` media go inline, and agy's unopened audio is an
  adapter defect that resends it.

## MCP tools (`agent_tools/`)

The runner launches, by module name (`agents` never imports `agent_tools`),
`python -m grillmaster.agent_tools --session
<session_dir>/tools.json` (argv: codex MCP servers do not inherit env). Only
tools with a sub-config in `ToolSession` exist; a bad manifest exits 2.
`get_frames(times)`: ≤20 timestamps inside the window, saved to `frames_dir`,
returned as MCP image content (with `pending_frames`: text only, paths appended
to that file). Stills, sampled ones too, are as big as the backend of the role should see
them (`[agents.frame_max_side]`, `AgentsConfig.frame_side`): 1920 for agy and gemini,
which count ~1,100 tokens for any size, 1280 for claude, 768 for codex, whose glossary
check would fill its context at 1280
([report](../../../docs/reports/2026-12-23_still-size-by-model.md)). Claude's CLI refuses
a tool result over 25,000 tokens, stills included, hence its `MAX_MCP_OUTPUT_TOKENS`. `check_srt(path)`: skeleton check of an
absolute path against `reference_srt` → `VALID` / `INVALID` + problems.
`preview_board(entries)`: a draft of one telop board drawn on the video, with
notes (telop skill); at most `MAX_PREVIEWS` (5) per board and session. It
calls `telop`, hence `agent_tools` sits above `telop` in `.importlinter`. What a tool
needs numpy, cv2 or onnxruntime for is imported while the server is built
(`colour_model.preload`), never in a call: on Windows their DLLs do not load while the
server waits on stdin, and the call hangs without an error. Tests with fakes do not show
it; try a new native dependency on the real server over stdio.
Tools that show stills (`ToolSession.shows_stills`) return them through
`_media.with_stills`, which honours `pending_frames`.
`watch_clip(start, end, question="")` (`watch_clip.py`, async: parallel calls overlap, ≤8
Muse requests at once; `server.py` marks it `readOnlyHint`, without which
Claude's CLI runs a turn's MCP calls one by one): cuts ≤ `max_span_s` anywhere in `video` into
`<clips_dir>/<start>-<end>/` as `audio.flac` (`media.audio.slice_audio`, FLAC by suffix) and
`clip.mp4` (`media.video.slice_preview`: 480p, 5 fps, mono AAC, ~1 MB per
20 s), then calls two APIs directly, no agent session, each request
bounded by the manifest's `timeout_s`:
- 発話: ElevenLabs Scribe v3, a different recognizer from `ja.srt`'s MAI
  (`build_speech` → `asr.scribe.ScribeClipHearing`, words grouped into
  phrases, no keyterms), cached as `speech.json` (`model` names the
  recognizer), priced by audio length. `speech: false` (config) leaves the
  section, the tool description's mention and the prompt's rules out. Names
  and homophones often get the wrong kanji, and 話者 numbers are per span.
- テロップ（OCR）: with the manifest's `telops` (set when telops apply), the
  cards overlapping the span, no request; without them Muse also reads the
  captions (`watch_captions.md`; it misreads, see
  `docs/reports/2026-12-12_watch-clip-gpt-63-astra.md`).
- 場面: Meta's Muse (`meta.py`, `openai` SDK on use, Responses API, the clip
  inline as a base64 `input_video`, `[watch_clip] model`/`effort`) through
  `watch_clip.md`, cached as `watch.json`.
- 回答, with `question`: its own Muse request (`watch_question.md`) outside
  the span lock, asked anew each call, kept as `question-<n>.json`.
A Muse request billed without an answer leaves a `failed-<n>.json` so its
spend still counts.
Each section stands alone: a failed request leaves its section naming the
failure, the other still answers, and only the failed one is asked again.
The tool shifts every time to video seconds. Keys come from the manifest's
`env_file` alone (`core.env_file.read_env_values`; the `.env` path, never a key): gemini's CLI strips every
`*KEY*` variable from MCP servers. `watch_record.py` holds the records
and `cost_since` (apart so the grill process prices spans without the MCP
stack); the archive move drops the media (`ProjectLayout.archive_discards`).
Muse alone dropped most speech and copied captions; gemini agent sessions
heard well but timed captions tens of seconds off (and took minutes per
call); xAI STT dropped shouted speech (project-architecture
`references/asr-provider-evaluation.md`).
`agents/prompt.py` lists the tools (with the window); stages add guidance via
`core.prompts.frames_guidance`. A new tool = config in `core/tool_session.py`
(`ToolName` + sub-config) + handler module + registration in `server.py` +
line in `agents/prompt.py`.

## Tests

`tests/agents/` uses fakes (`FakeSpawn`, `FakeQuery`); `test_contract.py`
replays real recordings in `tests/fixtures/agents/<backend>/`. `test_live.py`
is `live`-marked (deselected by default; spends quota); after a CLI upgrade
`scripts/record_agent_fixture.py [backend...]` reruns it to re-record the
per-turn fixtures named in `fakes.LIVE_TURNS` (gemini adds `live_frames`; the
other recordings are hand-captured). `live_tool_server.py` honours
`pending_frames` like the real tool.
