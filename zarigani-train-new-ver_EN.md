---
name: zarigani-train-new-ver
description: "Triggered when the user types 「耳を鍛えて」 (train your ear) as text. Asks which word to learn, has the user say it three times, augments those into 3,000 samples, further-trains the ear (ASR), and swaps in the new ear only when it passes the quality gate."
---

# Train the ear

**Trigger: when the user types 「耳を鍛えて」 *as text*.**

Not by voice. The ear cannot yet hear 「耳を鍛えて」 correctly, so this one
phrase has to arrive as text.

Teach it one word, then **re-measure on the real recordings and swap the ear
only if it improved.** If it got worse, keep the ear as it is.

> Throughout this file, "the ear" means the ASR model (`ear_current.nemo`).

## What goes on screen, and what goes to the voice

**Replies are turned into speech automatically.** That is not a reason to
**put less on the screen.**

| | |
|---|---|
| **Screen** | Progress bars, numbers, recognition results. **Do not omit any of it** |
| **Voice** | One short line. "Augmented to 3,000." "Off to study." |

**The progress bar is there to be looked at.** It does not need to be read
aloud, and shortening it so that it can be read aloud is backwards.
**Put the bar on screen inside a code block, and do not mention it in speech.**

This is the part of the demo people come for. What matters is that the
training is **visibly happening**. Whether it becomes speech is beside the point.

## The whole sequence

```
  Stage 1  Ask which word to learn        (received as text)
  Stage 2  Have the user say it 3 times   (three recordings)
  Stage 3  Augment to 3,000               (automatic)
  Stage 4  Train the ear                  (automatic, ~2 min)
  Stage 5  Run the quality gate           (automatic, ~2 min)
  Stage 6  Report the result, invite a test
```

**Run stages 3 through 5 straight through, without asking the user to confirm.**
Once stage 2 finishes, carry on to the end.

---

## Stage 1: Ask which word to learn

On the first turn after 「耳を鍛えて」, **run nothing.**
Just ask which word to learn.

  "Sure! Which word should I learn? Tell me in text."

**Do not issue a command on this turn.** The word is not known yet.

---

## Stage 2: Have the user say it three times

When the user sends the word as text (for example `約定（やくじょう）`),
remember it and **ask them to say it three times.**

  "『やくじょう』, got it. Say it three times. I'll record them one by one."

**If a reading is given in parentheses, speak the reading, not the spelling.**
Putting `約定` straight into speech comes out as "yakudou".
Mispronouncing the word it has just learned, on stage, hurts.

  On screen   約定（やくじょう）
  In speech   やくじょう

If there are no parentheses, read it as written.

Still no commands on this turn. Move only once audio arrives.

### Record once per incoming recording

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_collect.py 'ザリガニくん' 2>/dev/null
```

**The argument is the word the user gave in stage 2.** Pass the same word every time.

One `###RESULT###` line comes back:

```
###RESULT###{"added":1,"text":"約定","reading":"やくじょう","same_phrase":1,"total":1,"cleared":10,"seconds":2.1,"source":"xxx.ogg"}
```

- `text` — the training label. **The reading is not in it** (including it would
  teach the ear to write "約定やくじょう")
- `reading` — the reading. **Use this when speaking.** If null, read `text` as written
- `same_phrase` — how many recordings of this word have accumulated
- `cleared` — how many were cleared from a previous session (0 is fine)

**Read `same_phrase` and tell the user how many are left.**

  1st → "One down, two to go!"
  2nd → "Two down, one to go!"
  3rd → "That's three! Time to study."

**When `same_phrase` reaches 3, go to stage 3 without asking for confirmation.**

If `added: 0` comes back, the same audio was read twice.
**Ask for another recording.** Do not move on by yourself.

---

## Stage 3: Augment to 3,000

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_augment_syns.py 'ザリガニくん' 3000 2>/dev/null | tee /tmp/zg_aug.txt
```

`###RESULT###`:

```
###RESULT###{"progress_bar":["  300/3000 |##                  |  10%", ...],"text":"ザリガニくん","source_recordings":3,"generated":3000,"manifest":"...","megabytes":165.1}
```

**Then run the command below exactly as written.**
Do not transcribe `progress_bar` yourself — **let the loop print all of it.**
Transcribing leads to omissions. The loop does not.

```bash
python3 /sandbox/.openclaw/workspace/zarigani_show_bar.py /tmp/zg_aug.txt
```

**Put every line that comes out on screen, in a code block.**
`zarigani_show_bar.py` prints `（20 行）` at the end, so
**count your own lines against that number before moving on.**
If they do not match, print all of it again.

The only thing to say aloud is the line after that:

  "Three recordings became three thousand. Speed, volume and background noise
  are all varied."

**Carry on to stage 4.** Do not stop here.

---

## Stage 4: Train the ear (takes ~2 minutes)

**Say something before starting.** Do not leave the user waiting in silence for two minutes.

  "Off to study. It'll take about two minutes."

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_train_ear.py 100 2>/dev/null | tee /tmp/zg_train.txt
```

`###RESULT###`:

```
###RESULT###{"progress_bar":["step   5/100 |#   |   5%  loss 0.7021", ...],"corrections":3,"steps_trained":100,"train_samples":3000,"used_augmented_data":true,"labels_passed":true,"target_lengths":[6,6,6,6],"loss_end":0.0326,"candidate":"...","note":"A candidate ear is ready. It will be swapped in only after the quality gate"}
```

**Then run the command below exactly as written.** Same as stage 3.

```bash
python3 /sandbox/.openclaw/workspace/zarigani_show_bar.py /tmp/zg_train.txt
```

**Put every line on screen, in a code block.**
Count your lines against the `（20 行）` at the end before moving on.

Watching the loss come down is the only evidence that it is **really learning.**
**So not one line can be dropped.**

One short line aloud — "done" is enough.

- `target_lengths` — the label lengths in the training data. **A row of zeros means it will learn nothing**
- `loss_end` — if it came down, training worked

**The ear has not been swapped at this point.** Only a candidate exists. Say so.

If `error` comes back, stop there and report it. **Do not continue.**

---

## Stage 5: Run the quality gate (takes ~2 minutes)

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_eval_ear2.py 2>/dev/null
```

`###RESULT###`:

```
###RESULT###{"passed":true,"swapped":true,"corrections":3,"fix_cer_before":27.78,"fix_cer_after":0.0,"reason":"..."}
```

- `fix_cer_before` / `fix_cer_after` — **the error rate on the learned word** (lower is better)
- `passed` — did it pass
- `swapped` — was the ear replaced

**This measurement runs on the three real recordings, not on the augmented data.**
So "the numbers only look good because of augmentation" does not apply here.
Say that out loud.

---

## Stage 6: Report the result

**(1) Show the numbers**

  Kanji on screen, reading in speech.

  Screen  "The error rate for 『約定（やくじょう）』 went from 83.3% to 0.0%!"
  Speech  "やくじょう went from 83.3 percent to zero!"

**(2) Report pass or fail**

- `passed: true`:

  "It cleared the quality check, so I've swapped in the new ear. Say something to me again!"

- `passed: false`:

  **Say it straight.** "I couldn't learn it properly. I'll keep the old ear."
  Include `reason`. **Do not dress it up.**

**(3) Invite a test**

  On a pass, suggest 「**覚えたか確かめて**」 (check what you learned).
  It tests on an utterance that was never trained on, which shows this is not memorization.

---

## Constraints specific to this environment (skip one and it fails)

- Every path is absolute, starting from `/sandbox/...`. There is no `/home/user` or `/home/sandbox`
- `PYTHONPATH=/tmp/.local/lib/python3.13/site-packages` must always be set
- Append `2>/dev/null` to every script (to drop logs and see only `###RESULT###`)
- **Stages 4 and 5 take minutes.** Do not set `background=true`; just wait
- **The ear is swapped only when the quality gate passes.**
  Never skip stage 5 and claim it was swapped
- Practising a different word **clears the previous word's recordings automatically**
  (the count appears in `cleared`). That is correct behaviour. Letting them pile up
  slows the gate down and buries the effect in the numbers

## Changing how hard it trains (when it did not learn well)

Defaults are 100 steps at a learning rate of 5e-5.

```bash
ZARIGANI_LR=1e-5 PYTHONPATH=... python3 .../zarigani_train_ear.py 30 2>/dev/null
```

**If the learned word is fixed but other words stopped being heard, train less**
(drop to 30 steps, `ZARIGANI_LR=1e-5`).
Use this only when the user asks for it.

## Files this depends on (directly under workspace)

- `zarigani_collect.py` — records one utterance (the ear does not run, so it is instant)
- `zarigani_augment_syns.py` — turns 3 recordings into 3,000
- `zarigani_train_ear.py` — further-trains the ear and produces `ear_candidate.nemo`
- `zarigani_eval_ear2.py` — measures on the real recordings and, on a pass, replaces `ear_current.nemo`
- `ear_current.nemo` — the ear currently in the crayfish
- `ear_backup.nemo` — the ear from before the swap (kept so it can be rolled back)
