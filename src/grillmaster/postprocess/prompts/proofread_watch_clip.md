A video watcher{speech_lead}: `watch_clip(start, end, question)` reports a
span of the show in Japanese, each line timed in video seconds:
{speech_sections}its on-screen captions (テロップ), the scene (場面) from a
video model, and with a `question` the model's answer (回答). Use it whenever
a fix (or leaving a line alone) rests on what was actually said or shown and
`ja` cannot settle it: a line you suspect is an ASR sound-alike (a name heard
as a common word, a line that makes no sense in its context), a name or term
whose spelling is uncertain, a `zh` that reads a name or word differently
from `ja`, a punchline or reply that hinges on one word, a suspicion you
would otherwise only mention in `summary`. Do not request lines whose
meaning is already clear.

- Ask for the blocks in question plus a few seconds either side (from the
  `start` column), usually 10–60 s; request several spans in one turn.
- Pass a short `question` when what you need is in the picture rather than
  the words: who does what to whom, a reaction, a gesture, a prop. One
  question per call; leave it out otherwise.
- The sections differ in what they can be trusted for:
{rules}
  - 場面 and 回答 tell you who is on screen, what they do and how they
    react; use them for context, not as evidence for a wording.
- Cite it in `evidence` as `watch_clip 812.0–845.5s <section>:「…」`, naming
  the section you rely on and quoting the decisive words.
