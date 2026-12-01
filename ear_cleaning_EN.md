---
name: ear_cleaning
description: "Triggered when the user types 「耳のお掃除」 (clean out your ears) as text. Deletes the recordings and augmented data accumulated during practice and restores the clean, never-trained ear. Used to clear what rehearsals have piled up so that each performance starts from the same conditions."
---

# Clean out the ears

**Trigger: when the user types 「耳のお掃除」 *as text*.**

Repeated rehearsals overwrite the ear a little more each time, and the practice
recordings and augmented data (3,000 samples, about 165MB) pile up. This clears
them and **restores the ear to one that has never been trained.**

It also empties the audio exchanged over Telegram. That is not for disk space —
it is **to prevent mix-ups.** Recognition reads "the most recent audio," so if
old audio is left behind, it will read the previous recording when nothing new
was recorded.

Nothing about training strength is changed. **This is the control for starting
every performance from the same conditions.**

> Throughout this file, "the ear" means the ASR model (`ear_current.nemo`).

## Workflow

**Run step 1 then step 2, straight through.** Do not ask the user to confirm in between.

---

### Step 1: Look at what is there now

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_reset.py 2>/dev/null
```

One `###RESULT###` line comes back:

```
###RESULT###{"total":3,"phrases":[{"text":"おばけやしき","count":3}],"augmented":3000,"audio":{"inbound":37,"staged":37,"voice_in":1,"voice_out":12},"note":"..."}
```

**Say what has accumulated, and how much, before deleting any of it.** Show it first.

  "Right now there are three recordings of 『おばけやしき』, 3,000 augmented
   samples, and 37 audio files you've sent me so far. I'll clean up."

When `total: 0` and `augmented: 0`, it is **already clean.**
The ear may still be trained, so run step 2 regardless.

---

### Step 2: Restore to factory state

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_reset.py --factory 2>/dev/null
```

`###RESULT###`:

```
###RESULT###{"restored_ear":true,"cleared":3,"augmented_cleared":3000,"audio_cleared":{"inbound":37,"staged":37,"voice_in":1,"voice_out":12},"freed_megabytes":165.0,"total":0,"note":"..."}
```

- `restored_ear` — was the clean ear restored
- `cleared` — how many recordings were deleted
- `augmented_cleared` — how many augmented samples were deleted
- `audio_cleared` — how many audio files were deleted
  (received audio, OpenClaw's copies, converted input, reply audio)
- `freed_megabytes` — space freed

### When `error` comes back

```
###RESULT###{"error":"綺麗な耳の控えがありません","path":".../ear_pristine.nemo","hint":"..."}
```

**Without the backup, it cannot be restored.** Do not substitute some other file
on your own initiative. Pass it on as it is:

  "I can't find the backup of the clean ear. Could you put `ear_pristine.nemo`
   in from the host?"

---

### Step 3: Report the result

  "All cleaned up! The ear is back to how it was before any training, and I've
   deleted the practice records, the 3,000 augmented samples (165MB), and the
   37 audio files you sent. You can start again from scratch with 『耳を鍛えて』."

**Say specifically what was deleted.** Do not stop at "done."
What was deleted does not come back, so leave the counts and the size on record.

---

## About the backups

- `ear_pristine.nemo` — the ear that has never been trained. **This is what it restores to**
- `ear_backup.nemo` — the ear from before the most recent swap. **Not factory state**
  (it contains the previous training). Not used by cleaning
- `corrections.jsonl.bak` — a list of the deleted recordings (text only; the audio is gone)

**Do not confuse it with `ear_backup.nemo`.** That one is "one step back," not "the beginning."

## Constraints specific to this environment (skip one and it fails)

- Every path is absolute, starting from `/sandbox/...`. There is no `/home/user` or `/home/sandbox`
- `PYTHONPATH=/tmp/.local/lib/python3.13/site-packages` must always be set
- Append `2>/dev/null` (to drop logs and see only `###RESULT###`)
- **Without `--factory` the ear is not restored.** No argument only inspects;
  `--all` deletes the records but leaves the ear as it is
- Deleted audio does not come back. **Show the contents in step 1 before deleting**
- Audio exchanged over Telegram is deleted too. **That is intended.**
  If old audio is left behind, it will read the previous recording when nothing was recorded

## A nearby control

Only when the user says they want to keep the ear and delete the records alone:

```bash
PYTHONPATH=... python3 /sandbox/.openclaw/workspace/zarigani_reset.py --all 2>/dev/null
```

**Do not use it unless asked.** The default is `--factory`.

## Files this depends on (directly under workspace)

- `zarigani_reset.py` — inspect / delete records / restore to factory state
- `ear_pristine.nemo` — the never-trained ear (without it, nothing can be restored)
- `ear_current.nemo` — the ear currently in the crayfish

Places it tidies:

- `/sandbox/.openclaw/media/inbound` — audio arriving from Telegram
- `/sandbox/.openclaw/workspace/media/inbound` — OpenClaw's copy of the same audio
  (**a separate set of files**, so it survives deleting the one above)
- `/sandbox/.openclaw/workspace/voice_in` — input converted to 16kHz
- `/sandbox/.openclaw/workspace/voice_out` — replies produced by TTS
- `/sandbox/.openclaw/workspace/corrections_audio` — the practice recordings
- `/sandbox/.openclaw/workspace/augmented_audio` — the 3,000 augmented samples
