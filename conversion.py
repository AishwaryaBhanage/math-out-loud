"""LaTeX -> MathML with checks that catch bad conversions.

`convert(latex)` never returns a tree it cannot vouch for. The status is one of:
    OK                 every check passed
    UNSUPPORTED        the input is outside what we handle
    CONVERSION_FAILED  the converter raised, or its output disagrees with the source
"""
import json
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

import latex2mathml.converter

from latex_tokens import UnsupportedLatex, expected_leaves, structure_counts, tokenize

LEAF_TAGS = {"mi", "mn", "mo", "mtext"}
# Invisible operators (function application, invisible times/separator/plus).
INVISIBLE = {chr(c) for c in range(0x2061, 0x2065)}
# Characters that mean the same thing on both sides of the comparison.
SAME_AS = {"−": "-"}   # MathML minus sign vs the ASCII hyphen in the source


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Conversion:
    latex: str
    status: str
    message: str = ""
    mathml: str = ""
    root: ET.Element = None
    tags: Counter = field(default_factory=Counter)
    leaves: list = field(default_factory=list)
    checks: list = field(default_factory=list)


def _strip_namespaces(root):
    for element in root.iter():
        element.tag = element.tag.split("}")[-1]


def _clean(text):
    text = "".join(ch for ch in (text or "").strip() if ch not in INVISIBLE)
    return "".join(SAME_AS.get(ch, ch) for ch in text)


def mathml_leaves(element):
    """Leaf texts in source reading order, skipping invisible operators."""
    if element.tag in LEAF_TAGS:
        text = _clean(element.text)
        return [text] if text else []
    children = list(element)
    if element.tag == "mroot" and len(children) == 2:
        # MathML stores (radicand, index); the source writes the index first.
        children = [children[1], children[0]]
    leaves = []
    for child in children:
        leaves.extend(mathml_leaves(child))
    return leaves


def shape(element):
    """Compact one-line view of a tree, e.g. (mfrac (mrow x + 1) (mrow 2))."""
    if element.tag in LEAF_TAGS:
        return _clean(element.text) or "<invisible>"
    return "(" + " ".join([element.tag] + [shape(child) for child in element]) + ")"


def convert(latex, whitelist=None):
    """Convert and check. `whitelist` is the set of MathML tags we accept."""
    # 1. Tokenise the source. Unknown commands and characters stop here.
    try:
        tokens = tokenize(latex)
        expected = expected_leaves(tokens)
    except UnsupportedLatex as error:
        return Conversion(latex, "UNSUPPORTED", str(error))
    if not tokens:
        return Conversion(latex, "UNSUPPORTED", "empty input")

    # 2. Run the converter.
    try:
        mathml = latex2mathml.converter.convert(latex)
        root = ET.fromstring(mathml)
    except Exception as error:   # the converter raises many unrelated types
        return Conversion(latex, "CONVERSION_FAILED",
                          f"converter error: {type(error).__name__} {error}".strip())
    _strip_namespaces(root)
    tags = Counter(element.tag for element in root.iter())
    leaves = mathml_leaves(root)
    result = Conversion(latex, "OK", mathml=mathml, root=root, tags=tags, leaves=leaves)

    # 3. The converter must not have reported or hidden an error.
    backslashed = [leaf for leaf in leaves if leaf.startswith("\\")]
    result.checks.append(Check(
        "no converter error", "merror" not in tags and not backslashed,
        f"merror={tags.get('merror', 0)}, raw commands in output={backslashed}"))

    # 4. Only tags we have seen and accepted.
    if whitelist is not None:
        unknown = sorted(set(tags) - set(whitelist))
        result.checks.append(Check("element whitelist", not unknown,
                                   f"not in whitelist: {unknown}" if unknown else ""))

    # 5. Leaf round trip: same symbols, same order.
    result.checks.append(Check(
        "leaf round trip", leaves == expected,
        "" if leaves == expected else f"source {expected} != MathML {leaves}"))

    # 6. Structure counts: nothing flattened or invented.
    want = structure_counts(tokens)
    got = {
        "fractions": tags["mfrac"],
        "roots": tags["msqrt"] + tags["mroot"],
        "scripts": (tags["msup"] + tags["msub"] + tags["munder"] + tags["mover"]
                    + 2 * (tags["msubsup"] + tags["munderover"])),
    }
    result.checks.append(Check("structure counts", want == got,
                               "" if want == got else f"source {want} != MathML {got}"))

    failed = [check for check in result.checks if not check.ok]
    if failed:
        only_whitelist = all(check.name == "element whitelist" for check in failed)
        result.status = "UNSUPPORTED" if only_whitelist else "CONVERSION_FAILED"
        result.message = "; ".join(f"{c.name}: {c.detail}" for c in failed)
    return result


def save_whitelist(tag_counts, path="mathml_whitelist.json"):
    with open(path, "w") as f:
        json.dump({"tags": sorted(tag_counts), "counts": dict(tag_counts)}, f, indent=2)


def load_whitelist(path="mathml_whitelist.json"):
    with open(path) as f:
        return set(json.load(f)["tags"])
