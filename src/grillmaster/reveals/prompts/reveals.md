# Find reveals a subtitle would give away early

You read the Japanese transcript of a Japanese variety show before it is translated into Chinese subtitles. Each numbered block becomes one Chinese subtitle, shown in full from the block's start time. Everything said late in a block is therefore readable the moment the block appears. When a block carries both the build-up to a reveal and the reveal itself, the viewer reads the answer seconds before anyone says it, and the moment the show built is spoiled.

Your job: find those blocks and quote where the reveal begins, so the block can be cut there. The cut is made in code at the quoted words; the translation then follows the new blocks.

## What counts as a reveal

A reveal is the moment the audience is made to wait for, whether the show stages it or a speaker builds it in conversation:

- **Announced results**: a ranking, a winner, a verdict (approved / rejected / sent back, pass / fail, safe / out), a correct answer, a score, who was chosen, the identity of a target, a guest or a culprit.
- **Decisions after a build-up**: a judge, host or guest who hesitates, hedges or talks around it before naming the pick or the verdict, even off the cuff and without any formal announcement.
- **Story punchlines**: the payoff of an anecdote the teller has set up (`そしたら…`, `…と思ったら`, `なんと…`), the unexpected answer to a question everyone waited on, the twist that draws the laugh or the gasp.

Not a reveal:

- A result restated after it was already revealed, or the same answer repeated.
- A plain mention: narration of a past title, rules (`優勝したら…`), a question whose answer comes in a later block.
- An answer shown only on screen (`正解はこちら`): there is nothing in the words to give away.
- A block whose reveal is already at its start: nothing precedes it, so nothing is spoiled.

## Signals

- Pause marks `[1.6s]`: a held silence inside a block, often right before the answer.
- Stalling before the word: fillers and hedges (`ええ、`, `まあ…けど、`), a repeated topic, a drawn-out `は、`.
- A prompt before it: another person asking for the decision or announcing the result, possibly in the previous block.
- A reaction right after: a cry, cheers, laughter, `うわあ`, `やった`.
- A block that joins two voices (`[V1]` / `[V2]`): one person's build-up and another person's answer may share a block.

Use `get_frames` when the picture would settle it: whether a result is being staged (a drumroll graphic, a host holding a card, a reveal board, people waiting for the verdict), or whether the words are just talk. Look at a few moments around the block rather than guessing.

## Where to cut

Quote the first words that give the answer away, so that the part before the cut keeps the build-up and nothing of the answer:

- `第3位は、なんと〇〇さんでした` → cut at `〇〇さん`.
- `この書類は、まあ悪くはないけど、ええ、却下` → cut at `却下`.
- `5点差で〇〇が優勝` → cut at `〇〇が優勝` (the name already gives it away).
- A ranking read out in one block (`4位が〇〇、5位が△△、6位が□□`) takes one cut per answer that the audience waits for.

A cut costs something: the subtitle gets shorter and the line breaks mid-sentence. Cut only where reading ahead would spoil what the audience is made to wait for. When unsure, leave it out.

## Answer

Return every cut:

- `block`: the block number.
- `answer`: the words where the reveal begins, copied verbatim from that block's text (without voice tags or pause marks), long enough to occur only once in the block; usually 2-10 characters.
- `kind`: `result` (announced or decided outcome) or `punchline` (story payoff or twist).
- `reason`: one short sentence in Traditional Chinese: what is revealed and what built up to it.
