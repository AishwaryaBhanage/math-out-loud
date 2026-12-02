"""One call from LaTeX to a checked spoken form (no audio yet)."""
from dataclasses import dataclass, field

from conversion import convert
from speech import CoverageError, UnsupportedSpeech, speech_text, to_spoken
from tree import UnsupportedStructure, build_tree, find_flags


@dataclass
class Reading:
    latex: str
    status: str            # OK, FLAGGED, UNSUPPORTED, CONVERSION_FAILED
    message: str = ""
    tree: object = None
    flags: list = field(default_factory=list)
    tokens: list = field(default_factory=list)
    text: str = ""         # what would be sent to Gradium


def read(latex, style="C", functions=(), variables=(), whitelist=None):
    conversion = convert(latex, whitelist=whitelist)
    if conversion.status != "OK":
        return Reading(latex, conversion.status, conversion.message)
    try:
        tree = build_tree(conversion.root)
    except UnsupportedStructure as error:
        return Reading(latex, "UNSUPPORTED", str(error))

    flags = find_flags(tree, functions=functions, variables=variables)
    if flags:
        # Flagged notation gets no guessed reading. The literal, symbol-by-symbol
        # reading is not built yet.
        return Reading(latex, "FLAGGED", "; ".join(f.message for f in flags),
                       tree=tree, flags=flags)
    try:
        tokens = to_spoken(tree, style, functions=functions)
    except UnsupportedSpeech as error:
        return Reading(latex, "UNSUPPORTED", str(error), tree=tree)
    except CoverageError as error:
        return Reading(latex, "CONVERSION_FAILED", f"coverage check: {error}", tree=tree)
    return Reading(latex, "OK", tree=tree, tokens=tokens, text=speech_text(tokens))
