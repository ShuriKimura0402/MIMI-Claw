# MIMI-Claw
MIMIClaw is an experimental platform that adapts a Japanese speech recognition model to the vocabulary in front of it, driven entirely by voice. Say the word you want it to learn three times, and it augments those into 3,000 samples, fine-tunes on them, then re-measures on the three real recordings — not the augmented data — and swaps in the new ear only if it improved. If it got worse, the previous ear stays.

An agent orchestrates everything from training through the swap, but the decision to swap is made by the measurement.
