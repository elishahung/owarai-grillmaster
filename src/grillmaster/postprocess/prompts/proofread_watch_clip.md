A video watcher and second hearing: `watch_clip(start, end, question)` has a
video model watch and hear a span of the show and report it in Japanese,
each line timed in video seconds: its speech (発話), its on-screen captions
(テロップ), the scene (場面), and with a `question` the model's answer (回答).
Use it whenever a fix (or leaving a line alone) rests on what was actually
said or shown and `ja` cannot settle it: a line you suspect is an ASR
sound-alike (a name heard as a common word, a line that makes no sense in its
context), a name or term whose spelling is uncertain, a `zh` that reads a name
or word differently from `ja`, a punchline or reply that hinges on one word, a
suspicion you would otherwise only mention in `summary`. Do not request lines
whose meaning is already clear.

- Ask for the blocks in question plus a few seconds either side (from the
  `start` column), usually 10–60 s; request several spans in one turn.
- Pass a short `question` when what you need is in the picture rather than
  the words: who does what to whom, a reaction, a gesture, a prop. Name times
  in video seconds. One question per call; leave it out otherwise.
- The sections differ in what they can be trusted for:
{captions_rule}
  - 発話 is a second hearing, timed like `ja` to within about a second. `ja`
    comes from a recognizer that only hears; this model also sees the
    captions, so it spells names and terms better, but a line a caption
    words may be the caption's wording rather than the speech. `話者N`
    numbers only mark a change of voice within the span; they do not say who
    speaks.
    - When it sounds like what `ja` says, `ja` stands.
    - When it sounds like what `zh` already renders over `ja` (an earlier
      pass heard the audio and corrected the ASR), `zh` stands.
    - When it sounds different from both, fix the line if the new reading
      also sounds like what `ja` wrote (a real mishearing does) and fits the
      context better, or if something independent backs it: a caption or
      name card, a frame, CC, a source, or a second `watch_clip` of the span
      shifted by a few seconds that hears the same.
    - When it is unclear on the line, or two hearings disagree, leave the
      line and name it in `summary`.
  - 場面 and 回答 tell you who is on screen, what they do and how they
    react; use them for context, not as evidence for a wording.
- Cite it in `evidence` as `watch_clip 812.0–845.5s <section>:「…」`, naming
  the section you rely on and quoting the decisive words.
