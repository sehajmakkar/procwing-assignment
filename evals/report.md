# How well replies are understood

Written by `uv run python -m scripts.score_replies report` from saved Gemini answers.
It scores what the agent would do after our checks, against results written down before
any prompt was tried. The new replies were not used to improve the prompt. Two of them
were typed on real Gmail. The rest were written for this test, so real customers will be
harder.

| Model | Replies | Right kind | Everything right | Promise dates and amounts | Payment, dispute or stop missed | Needed another try |
|---|---|---|---|---|---|---|
| `gemini-3.5-flash-lite` | 41 samples | 41 of 41 | 41 of 41 | 13 of 13 | 0 | 0 |
| `gemini-3.5-flash-lite` | new replies | 20 of 20 | 20 of 20 | 11 of 11 | 0 | 0 |

## Every miss

None.
