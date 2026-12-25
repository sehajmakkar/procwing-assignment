"""Finds what the customer newly wrote, without our quoted email or their signature.

The original text is always kept beside the result, so a person can check it.
"""

import re

ORIGINAL_MESSAGE = re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}\s*$", re.IGNORECASE)
FORWARDED = re.compile(r"forwarded message", re.IGNORECASE)
WROTE = re.compile(r"^On\b.*\d.*\bwrote:$", re.IGNORECASE)
ANY_LANGUAGE = re.compile(r"^.*\d.*<\S+@\S+>.*:$")
"""The same line in other languages: a date, an address in brackets, and a colon."""
SENT_FROM = re.compile(r"^(Sent from (my|Outlook|Yahoo|Mail)\b|Get Outlook for\b).*", re.IGNORECASE)
LONGEST_INTRODUCTION = 3  # mail programs wrap "On ... wrote:" over a few lines


def new_text(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    lines = _drop_quoted_lines(_cut_unmarked_original(lines))
    lines = _cut_signature(lines)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _cut_unmarked_original(lines: list[str]) -> list[str]:
    """Outlook and Yahoo copy the original below the answer without marking each line."""
    for i, line in enumerate(lines):
        if ORIGINAL_MESSAGE.match(line) or _is_header_block(lines, i):
            return _without_divider(lines[:i])
        for length in range(1, LONGEST_INTRODUCTION + 1):
            introduction = _join(lines[i : i + length])
            if WROTE.match(introduction) and "@" in introduction:
                after = next((later for later in lines[i + length :] if later), "")
                if not after.startswith(">"):
                    return lines[:i]
    return lines


def _is_header_block(lines: list[str], i: int) -> bool:
    if not re.match(r"^\*?From:", lines[i]):
        return False
    if any(FORWARDED.search(line) for line in lines[max(0, i - 2) : i]):
        return False  # a forwarded email is something the customer wants us to read
    following = "\n".join(lines[i + 1 : i + 6])
    return bool(
        re.search(r"^\*?(Sent|Date):", following, re.MULTILINE)
        and re.search(r"^\*?(To|Subject):", following, re.MULTILINE)
    )


def _without_divider(lines: list[str]) -> list[str]:
    while lines and re.fullmatch(r"[_\s]*", lines[-1]):
        lines = lines[:-1]
    return lines


def _drop_quoted_lines(lines: list[str]) -> list[str]:
    """Answers written between the quoted lines are kept."""
    kept: list[str] = []
    in_quote = False
    for line in lines:
        if line.lstrip().startswith(">"):
            if not in_quote:
                _drop_introduction(kept)
            in_quote = True
            continue
        in_quote = in_quote and not line
        kept.append(line)
    return kept


def _drop_introduction(kept: list[str]) -> None:
    end = len(kept)
    while end and not kept[end - 1]:
        end -= 1
    for length in range(1, LONGEST_INTRODUCTION + 1):
        start = end - length
        if start < 0:
            return
        introduction = _join(kept[start:end])
        if WROTE.match(introduction) or ANY_LANGUAGE.match(introduction):
            del kept[start:]
            return


def _cut_signature(lines: list[str]) -> list[str]:
    for i, line in enumerate(lines):
        if line == "--" and any(lines[:i]):
            lines = lines[:i]
            break
    return [line for line in lines if not SENT_FROM.match(line)]


def _join(lines: list[str]) -> str:
    return " ".join(line.strip() for line in lines)
