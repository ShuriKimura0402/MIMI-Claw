---
name: zarigani-chat
description: "Triggered when the user says 「ねえザリガニ」 (hey crayfish). Transcribes the user's speech with the crayfish's ear (NeST-ja), composes a reply as the crayfish, and sends it back as a voice message. A two-turn exchange: invite the user to speak, then transcribe the voice message that arrives."
---

# Talking with the crayfish

**Trigger: when the user says 「ねえザリガニ」.**
Any voice message the user sends afterwards is handled by this skill too.

Transcribe the user's audio with the crayfish's ear (NeST-ja), compose a reply
as the crayfish, and send that reply back as speech.

> Throughout this file, "the ear" means the ASR model (`ear_current.nemo`).

## Workflow (always split across two turns)

### Turn 1: Invite them to speak (run nothing)

When the user says 「ねえザリガニ」 **as text**, **run nothing yet.**
Answer as the crayfish and wait:

  "Yes! Go ahead, talk into the mic."

**Important: do not run a script at this point.**
No new audio has arrived, so it would pick up an older recording instead.
Always wait for the user to speak.

### Turn 2: Listen, think, and answer aloud (once the voice message arrives)

When the user sends a voice message, run **step 1 → step 2 → step 3, in order.**

---

#### Step 1: Transcribe the most recent audio

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_listen.py 2>/dev/null
```

Exactly one line beginning with `###RESULT###` is printed:

```
###RESULT###{"heard":"ジがに日は。","seconds":2.97,"source":"98762f36-....ogg","corrections":0}
```

- `heard` — what the crayfish's ear made of it
- `seconds` — length of the audio
- `corrections` — how many correction records have accumulated so far

This command finds the **most recent** audio file in
`/sandbox/.openclaw/media/inbound/`, converts it to 16kHz mono, and transcribes it.

---

#### Step 2: Compose a reply as the crayfish

Read `heard` and **write a reply as the crayfish.**

- **A friendly crayfish, one or two lines.** Do not go on at length
- When the transcription came out garbled, **show it honestly, as it is,**
  and ask "what was that?"
- Do not quietly correct it into proper Japanese, and do not hide the transcription

**The ear has not been trained yet, so it mishears things.**
Mishearing is where this demo starts, so do not hide it.

---

#### Step 3: Send the reply as speech

**(1) Turn the reply into audio** (replace `<返事の文>` with the line from step 2)

```bash
PYTHONPATH=/tmp/.local/lib/python3.13/site-packages python3 /sandbox/.openclaw/workspace/zarigani_speak.py "<返事の文>" 2>/dev/null
```

`###RESULT###` returns the path to the audio file:

```
###RESULT###{"audio":"/sandbox/.openclaw/workspace/voice_out/reply_1793086525.mp3","text":"...","bytes":36480,"voice":"eve","language":"ja"}
```

**(2) Send that audio as a voice message with the `message` tool**

```json
{
  "action": "send",
  "target": "<the chat ID of whoever is talking right now>",
  "media": "<the audio path from ###RESULT###>",
  "asVoice": true
}
```

**(3) Send the transcription and the reply as text as well**

  "I heard 『ジがに日は。』"
  "My ear is still learning — can you tell me what you said?"

**Put out both the voice and the text.** Having the transcription stay on screen
is what matters in this demo.

---

## Constraints specific to this environment (skip one and it fails)

- Every path is absolute, starting from `/sandbox/...`. There is no `/home/user` or `/home/sandbox`
- `PYTHONPATH=/tmp/.local/lib/python3.13/site-packages` must always be set (imports fail without it)
- Append `2>/dev/null` to both scripts (to drop logs and see only `###RESULT###`)
- Audio is saved automatically to `/sandbox/.openclaw/media/inbound/` via Telegram (.ogg / Opus)
- `zarigani_listen.py` always picks the **most recent** audio. That is why it must not run on turn 1
- Neither script calls an LLM. **Composing the reply is your own job.**
- When `zarigani_speak.py` returns an error in `###RESULT###`, give up on the voice
  and reply with text alone. Do not fall silent

## Files this depends on (directly under workspace)

- `zarigani_listen.py` — the ear. Transcribes audio
- `zarigani_speak.py` — the voice. Turns text into mp3 (xAI TTS, voice=eve, language=ja)
- `zarigani_common.py` — path definitions and state handling
- `ear_current.nemo` — the ear currently in the crayfish (NeST-ja)
- `.xai_key` — the xAI API key (a single line)

To swap the ear, replace `ear_current.nemo`. No change to the scripts is needed.
