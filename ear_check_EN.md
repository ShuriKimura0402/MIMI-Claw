---
name: ear_check
description: "Triggered when the user types 「覚えたか確かめて」 or 「ちゃんと覚えた?」 (check what you learned) as text. Tests the word just trained on a fresh utterance that was never used in training, to confirm it was really learned rather than memorized."
---

# Check what it learned

**Trigger: when the user types 「覚えたか確かめて」 or 「ちゃんと覚えた?」
*as text*.**

The quality gate measures on the very same three recordings the training was
seeded with. All that can say is "it learned those three clips."
**It does not say "it can now hear that word."**

Here, the test runs on **the utterance just spoken**. It was never used in
training, so passing it means this is not memorization.

> Throughout this file, "the ear" means the ASR model (`ear_current.nemo`).

## Workflow

**Split this across two turns.** Run nothing on the first.

---

### Turn 1: Ask for it again

The word is known automatically from `corrections.jsonl`, so there is no need to ask.

  "Sure. Say the word you just taught me one more time.
   A slightly different delivery is fine."

**Do not issue a command on this turn.** No audio has arrived yet.

Adding "a slightly different delivery is fine" matters. **An identical delivery
weakens the distinction from memorization.**

---

### Turn 2: Listen, and compare

Run this once the audio arrives.

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_verify.py 2>/dev/null
```

One `###RESULT###` line comes back:

```
###RESULT###{"target":"約定","heard":"約定","cer":0.0,"ok":true,"fresh":true,"seconds":2.1,"took":0.9,"via":"常駐","note":"..."}
```

- `target` — the word being checked (kanji)
- `reading` — its reading. **Use this when speaking.** If null, read `target` as written
- `heard` — what the current utterance was recognized as
- `cer` — character error rate (lower is better)
- `ok` — a pass at 20% or below
- `fresh` — **was this audio unused in training** (it must be true)

---

### Reporting the result

**When `ok: true`**

  Screen  "I heard 『約定（やくじょう）』! Error rate 0%"
  Speech  "I heard やくじょう! Error rate zero.
           And this was a fresh recording, not one from the practice,
           so it didn't just memorize the clips — it learned the word."

**If `reading` is present, always speak that instead.** Handing the kanji
straight to TTS gets it wrong (約定 → やくどう). Mispronouncing the word it has
just learned is conspicuous.

**Always mention that `fresh` is true.** That is the whole point of this check.
Giving the number alone does not clear the suspicion that it only memorized
three clips.

**When `ok: false`**

  **Say it straight.** "Hmm, I still hear 『○○』.
  Want to train it again, or try saying it differently?"

Do not massage the numbers. **Admitting when it cannot hear something is what
makes the numbers believable when it can.**

---

## Stronger checks (offer these if asked)

When the user says they want to verify further:

- **In a different voice** — have another speaker, such as a synthetic voice,
  say the same word. Passing across speakers means it learned the word, not the
  acoustics of one person
- **Did anything else break** — say an ordinary sentence it was never trained on.
  Check whether learning one word cost it the others

Both are measured by using this skill again (for the second, pass the word as an argument).

## Constraints specific to this environment (skip one and it fails)

- Every path is absolute, starting from `/sandbox/...`
- `PYTHONPATH=/tmp/.local/lib/python3.13/site-packages` must always be set
- Append `2>/dev/null` (to drop logs and see only `###RESULT###`)
- **Run it only after the audio arrives.** Running it earlier reads the previous recording
- Pass an argument only when a specific word is wanted: `zarigani_verify.py 建玉`

## Files this depends on (directly under workspace)

- `zarigani_verify.py` — compares the current utterance against the trained word
- `corrections.jsonl` — where the trained word is read from
- `ear_current.nemo` — the ear currently in the crayfish
