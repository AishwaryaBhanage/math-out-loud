"""Compare what the transcriber heard with the words we meant to say.

This is the word check. It is deliberately strict: the only clean-up is the kind
that cannot hide a wrong reading (case, punctuation, and digits written as words).
Sound-alike substitutions such as "why" for "y" are NOT forgiven here; they are
reported, so we can count them before deciding what to do about them.
"""
import difflib
import re
from dataclasses import dataclass, field

from speech import number_words


@dataclass
class WordCheck:
    ok: bool
    expected: list
    heard: list
    differences: list = field(default_factory=list)   # (kind, expected words, heard words)

    def report(self):
        if self.ok:
            return "MATCH"
        lines = []
        for kind, expected, heard in self.differences:
            lines.append({"missing": f"missing: {' '.join(expected)!r}",
                          "extra": f"extra: {' '.join(heard)!r}",
                          "changed": f"expected {' '.join(expected)!r}, heard {' '.join(heard)!r}",
                          }[kind])
        return "; ".join(lines)


def normalize(text):
    """Lowercase words with punctuation removed and numbers spelled out."""
    text = text.lower().replace("-", " ")
    text = re.sub(r"\d+(\.\d+)?", lambda m: " " + number_words(m.group()) + " ", text)
    return re.sub(r"[^a-z ]", " ", text.replace("-", " ")).split()


def check_words(expected_words, heard_text):
    """`expected_words` from speech.expected_words; `heard_text` is the raw transcript."""
    expected, heard = list(expected_words), normalize(heard_text)
    differences = []
    matcher = difflib.SequenceMatcher(a=expected, b=heard, autojunk=False)
    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag != "equal":
            kind = {"delete": "missing", "insert": "extra", "replace": "changed"}[tag]
            differences.append((kind, expected[a0:a1], heard[b0:b1]))
    return WordCheck(not differences, expected, heard, differences)
