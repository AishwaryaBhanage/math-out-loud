"""Turn the tidied tree into the words we expect the voice to say.

Two styles:
    "B"  plain words, no grouping cues      "x squared plus one over two"
    "C"  grouping cues and pauses           "the fraction with numerator x squared
                                             plus one, and denominator two, end fraction"

The wording follows ClearSpeak as far as I recall it. Every form here needs
checking against the ClearSpeak specification, and the dataset's approved
spoken forms are the authority. Known deviations:
  - powers other than squared/cubed are "to the power n", not "to the n-th power",
    because "n-th" is unreliable to speak and to transcribe;
  - closing cues ("end fraction", "end root", "end exponent", "end sub", "end sum")
    are always used in style C for non-simple parts.

Every token remembers which tree node it came from and which source symbols it
speaks, so a word error can be traced to a construct and `check_coverage` can
prove that no symbol was dropped.
"""
from collections import Counter
from dataclasses import dataclass

from tree import LEAF_KINDS, leaves, walk


class UnsupportedSpeech(ValueError):
    pass


class CoverageError(AssertionError):
    pass


@dataclass
class SpokenToken:
    text: str
    role: str            # CONTENT, WORD (connective), CUE_OPEN, CUE_CLOSE, PAUSE
    node_id: str = ""
    leaves: tuple = ()   # the source symbols this token speaks


ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
ORDINALS = {2: "half", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh",
            8: "eighth", 9: "ninth", 10: "tenth"}
ROOT_NAMES = {"3": "cube", "4": "fourth", "5": "fifth", "6": "sixth", "7": "seventh",
              "8": "eighth", "9": "ninth", "10": "tenth"}
GREEK_NAMES = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ϵ": "epsilon", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda",
    "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau",
    "υ": "upsilon", "ϕ": "phi", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
    "Γ": "capital gamma", "Δ": "capital delta", "Θ": "capital theta", "Λ": "capital lambda",
    "Ξ": "capital xi", "Π": "capital pi", "Σ": "capital sigma", "Φ": "capital phi",
    "Ψ": "capital psi", "Ω": "capital omega", "∞": "infinity",
}
FUNCTION_NAMES = {"sin": "sine", "cos": "cosine", "tan": "tangent", "sec": "secant",
                  "csc": "cosecant", "cot": "cotangent", "log": "log",
                  "ln": "natural log", "exp": "exponential"}
OPERATOR_WORDS = {
    "+": "plus", "-": "minus", "=": "equals", "<": "is less than", ">": "is greater than",
    "≤": "is less than or equal to", "≥": "is greater than or equal to",
    "≠": "is not equal to", "≈": "is approximately equal to", "·": "times", "×": "times",
    "*": "times", "÷": "divided by", "/": "divided by", "±": "plus or minus",
    "∓": "minus or plus", "→": "approaches", "!": "factorial", ",": "comma",
}
BRACKET_NAMES = {"(": "parenthesis", "[": "bracket"}


def integer_words(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        rest = " " + integer_words(n % 100) if n % 100 else ""
        return ONES[n // 100] + " hundred" + rest
    if n < 1_000_000:
        rest = " " + integer_words(n % 1000) if n % 1000 else ""
        return integer_words(n // 1000) + " thousand" + rest
    raise UnsupportedSpeech(f"number too large to read: {n}")


def number_words(text):
    whole, _, fraction = text.partition(".")
    words = integer_words(int(whole))
    if fraction:
        words += " point " + " ".join(ONES[int(digit)] for digit in fraction)
    return words


def _is_simple(node):
    return node.kind in ("NUM", "IDENT")


def _is_function_head(node):
    return node.kind == "FUNC" or (node.kind in ("POW", "SUB", "SUBSUP")
                                   and node.slots["base"].kind == "FUNC")


class Speaker:
    def __init__(self, style, functions=()):
        if style not in ("B", "C"):
            raise ValueError("style must be 'B' or 'C'")
        self.cues = style == "C"
        self.functions = set(functions)

    # token helpers
    def content(self, text, node, *leaf_texts):
        return SpokenToken(text, "CONTENT", node.id, tuple(leaf_texts))

    def word(self, text, node):
        return SpokenToken(text, "WORD", node.id)

    def cue(self, text, node, role="CUE_OPEN", *leaf_texts):
        return SpokenToken(text, role, node.id, tuple(leaf_texts))

    def pause(self, node):
        return [SpokenToken("", "PAUSE", node.id)] if self.cues else []

    def close(self, text, node):
        """A pause and a closing cue, in style C only."""
        return self.pause(node) + [self.cue(text, node, "CUE_CLOSE")] if self.cues else []

    # dispatch
    def speak(self, node):
        return getattr(self, "speak_" + node.kind)(node)

    def speak_NUM(self, node):
        return [self.content(number_words(node.text), node, node.text)]

    def speak_IDENT(self, node):
        if node.text in GREEK_NAMES:
            name = GREEK_NAMES[node.text]
        elif node.text.isupper():
            name = "capital " + node.text.lower()
        else:
            name = node.text
        return [self.content(name, node, node.text)]

    def speak_FUNC(self, node):
        return [self.content(FUNCTION_NAMES[node.text], node, node.text)]

    def speak_OP(self, node):
        if node.text not in OPERATOR_WORDS:
            raise UnsupportedSpeech(f"no reading for operator {node.text!r}")
        return [self.content(OPERATOR_WORDS[node.text], node, node.text)]

    def speak_ROW(self, node):
        items, tokens, i = node.items, [], 0
        while i < len(items):
            item = items[i]
            before = items[i - 1] if i else None
            after = items[i + 1] if i + 1 < len(items) else None

            if item.kind == "OP":
                unary = item.text == "-" and (before is None or
                                              (before.kind == "OP" and before.text != "!"))
                tokens += [self.content("negative", item, "-")] if unary else self.speak_OP(item)
                i += 1
                continue

            # side by side with no operator: say "times" for two numbers, and for a
            # number, letter or bracket followed by a bracket (2(x+3), n(n+3), (a+b)(c-d))
            if before is not None and (
                    (before.kind == item.kind == "NUM") or
                    (item.kind == "GROUP" and before.kind in ("GROUP", "NUM", "IDENT"))):
                tokens.append(self.word("times", item))

            if self.is_slash_fraction(items, i):
                tokens += self.fraction(item, items[i + 2], items[i + 1], slash=True)
                i += 3
                continue

            applies = (_is_function_head(item) or
                       (item.kind == "IDENT" and item.text in self.functions
                        and after is not None and after.kind == "GROUP"))
            if applies and after is not None and after.kind != "OP":
                tokens += self.speak_function_head(item) + [self.word("of", item)]
                tokens += self.speak_argument(after)
                i += 2
                continue

            tokens += self.speak_function_head(item) if _is_function_head(item) else self.speak(item)
            i += 1
        return tokens

    def is_slash_fraction(self, items, i):
        """True for `a / b` standing alone between operators, e.g. the 1/2 in x^2 + 1/2.

        Heard as "one divided by two" it could not be told apart from (x^2+1)/2,
        so it is read as a fraction. Flag rules have already removed a/bc.
        """
        if i + 2 >= len(items) or items[i + 1].kind != "OP" or items[i + 1].text != "/":
            return False
        num, den = items[i], items[i + 2]
        ok_operand = lambda n: n.kind != "OP" and not _is_function_head(n) \
            and not (n.kind == "IDENT" and n.text in self.functions)
        alone_left = i == 0 or (items[i - 1].kind == "OP" and items[i - 1].text != "/")
        alone_right = i + 3 >= len(items) or (items[i + 3].kind == "OP"
                                              and items[i + 3].text not in "/!")
        return ok_operand(num) and ok_operand(den) and alone_left and alone_right

    def fraction(self, num, den, node, slash=False):
        leaf = ("/",) if slash else ()
        if not self.cues:
            return self.speak(num) + [self.content("over", node, *leaf)] + self.speak(den)
        return ([self.cue("the fraction with numerator", node, "CUE_OPEN", *leaf)]
                + self.speak(num) + self.pause(node)
                + [self.cue("and denominator", node)] + self.speak(den)
                + self.close("end fraction", node))

    def speak_function_head(self, node):
        if node.kind in ("FUNC", "IDENT"):
            return self.speak(node)
        name = self.speak_FUNC(node.slots["base"])
        if node.kind == "SUB":                                  # log base two
            return name + [self.word("base", node)] + self.speak(node.slots["sub"])
        if node.kind == "POW":                                  # sine squared
            return self.power(name, node.slots["exp"], node)
        raise UnsupportedSpeech("a function with both a subscript and a power")

    def speak_argument(self, node):
        """A function's argument. Brackets round a simple argument stay silent."""
        if node.kind == "GROUP" and _is_simple(node.slots["body"]):
            return self.speak(node.slots["body"])
        return self.speak(node)

    def speak_GROUP(self, node):
        body = self.speak(node.slots["body"])
        if not self.cues:
            return body
        name = BRACKET_NAMES[node.text]
        return ([self.cue("open " + name, node)] + body
                + [self.cue("close " + name, node, "CUE_CLOSE")])

    def speak_FRAC(self, node):
        num, den = node.slots["num"], node.slots["den"]
        if num.kind == den.kind == "NUM" and num.text.isdigit() and den.text.isdigit() \
                and 1 <= int(num.text) <= 9 and int(den.text) in ORDINALS \
                and int(num.text) < int(den.text):
            part = ORDINALS[int(den.text)]
            if int(num.text) > 1:
                part = "halves" if part == "half" else part + "s"
            return [self.content(f"{ONES[int(num.text)]} {part}", node, num.text, den.text)]
        # Style C always marks both ends: "x plus one over y" is the same words
        # for x + 1/y and (x+1)/y, so even a simple fraction needs its cues.
        return self.fraction(num, den, node)

    def power(self, base_tokens, exp, node):
        if exp.kind == "NUM" and exp.text in ("2", "3"):
            word = "squared" if exp.text == "2" else "cubed"
            return base_tokens + [self.content(word, exp, exp.text)]
        # Style C always closes the exponent, so "x to the power n plus one" cannot
        # be heard as both x^n + 1 and x^{n+1}.
        if not self.cues:
            return base_tokens + [self.word("to the power", node)] + self.speak(exp)
        return (base_tokens + [self.cue("raised to the power", node)] + self.speak(exp)
                + self.close("end exponent", node))

    def speak_POW(self, node):
        return self.power(self.speak(node.slots["base"]), node.slots["exp"], node)

    def subscript(self, node, always_close=False):
        sub = node.slots["sub"]
        tokens = self.speak(node.slots["base"]) + [self.word("sub", node)] + self.speak(sub)
        if not _is_simple(sub) or always_close:
            tokens += self.close("end sub", node)
        return tokens

    def speak_SUB(self, node):
        return self.subscript(node)

    def speak_SUBSUP(self, node):
        # "end sub" before the power, so it is clear the power is not in the subscript
        return self.power(self.subscript(node, always_close=True), node.slots["sup"], node)

    def root(self, opening, node, *leaf_texts):
        radicand = node.slots["radicand"]
        tokens = [self.cue(opening, node, "CUE_OPEN", *leaf_texts)] + self.speak(radicand)
        # Always closed in style C: "the square root of x plus one" must not be
        # the reading of both sqrt(x)+1 and sqrt(x+1).
        return tokens + self.close("end root", node)

    def speak_SQRT(self, node):
        return self.root("the square root of", node)

    def speak_ROOT(self, node):
        index = node.slots["index"]
        if index.kind == "NUM" and index.text in ROOT_NAMES:
            return self.root(f"the {ROOT_NAMES[index.text]} root of", node, index.text)
        return ([self.cue("the root with index", node)] + self.speak(index)
                + self.root("of", node))

    def speak_BIGOP(self, node):
        name = {"∑": "sum", "∫": "integral"}[node.text]
        slots = node.slots
        tokens = [self.cue("the " + name, node, "CUE_OPEN", node.text)]
        if "lower" in slots and "upper" in slots:
            tokens += ([self.word("from", node)] + self.speak(slots["lower"])
                       + [self.word("to", node)] + self.speak(slots["upper"]))
        elif "lower" in slots:
            tokens += [self.word("over", node)] + self.speak(slots["lower"])
        tokens += [self.word("of", node)] + self.pause(node) + self.speak(slots["body"])
        if "variable" in slots:
            tokens += [self.content("with respect to", node, "d")] + self.speak(slots["variable"])
        if not _is_simple(slots["body"]):
            tokens += self.close("end " + name, node)
        return tokens


def to_spoken(root, style, functions=()):
    """Spoken tokens for a tree, checked so that no symbol is dropped or added."""
    tokens = Speaker(style, functions).speak(root)
    check_coverage(root, tokens)
    # A closing cue with nothing after it tells the listener nothing, so drop it.
    while tokens and (tokens[-1].role == "PAUSE" or
                      (tokens[-1].role == "CUE_CLOSE" and tokens[-1].text.startswith("end "))):
        tokens.pop()
    return tokens


def check_coverage(root, tokens):
    """Every number, variable, function and operator in the tree is spoken once."""
    in_tree = Counter(leaves(root))
    in_speech = Counter(leaf for token in tokens for leaf in token.leaves)
    if in_tree != in_speech:
        missing = dict(in_tree - in_speech)
        extra = dict(in_speech - in_tree)
        raise CoverageError(f"not spoken: {missing}; spoken but not in source: {extra}")


def speech_text(tokens, breaks=True, break_s=0.3):
    """The text sent to Gradium. Pauses become <break> tags, the documented mechanism."""
    parts = []
    for token in tokens:
        if token.role == "PAUSE":
            if breaks:
                parts.append(f'<break time="{break_s}s" />')
        else:
            parts.append(token.text)
    return " ".join(parts)


def expected_words(tokens):
    """The words we expect to hear back, lowercase, without pauses."""
    return " ".join(t.text for t in tokens if t.role != "PAUSE").replace("-", " ").lower().split()
