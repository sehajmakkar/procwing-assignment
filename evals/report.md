# How well replies are understood

Written by `uv run python -m scripts.score_replies report` from saved Gemini answers.
It scores what the agent would do after our checks, against results written down before
any prompt was tried. The new replies were not used to improve the prompt. Two of them
were typed on real Gmail. The rest were written for this test, so real customers will be
harder.

| Model | Replies | Right kind | Everything right | Promise dates and amounts | Payment, dispute or stop missed | Needed another try |
|---|---|---|---|---|---|---|
| `gemini-3.1-flash-lite` | 41 samples | 38 of 41 | 38 of 41 | 12 of 13 | 0 | 0 |
| `gemini-3.1-flash-lite` | new replies | 20 of 20 | 20 of 20 | 11 of 11 | 0 | 0 |
| `gemini-3.5-flash-lite` | 41 samples | 41 of 41 | 41 of 41 | 13 of 13 | 0 | 0 |
| `gemini-3.5-flash-lite` | new replies | 20 of 20 | 20 of 20 | 11 of 11 | 0 | 0 |

## Every miss

### `gemini-3.1-flash-lite`, 41 samples

- **#5** (INV-104): expected INV-104 paid (HDFCN52026122104471); got INV-104 paid (HDFCN52026122104471); INV-105 paid (HDFCN52026122104471)
- **#8** (INV-107): expected INV-107 promise, Rs 20,000 by 2026-12-25, Rs 18,470 by 2027-01-15; got INV-106 unreadable; INV-107 unreadable
- **#20** (INV-120): expected INV-120 other; got INV-120 promise, Rs 3,79,700 by 2027-01-03
