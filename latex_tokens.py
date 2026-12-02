"""A small LaTeX tokeniser. It splits symbols; it does not parse.

Its one job is the conversion check: list the symbols a LaTeX string contains,
in reading order, so they can be compared with the leaves of the MathML that
latex2mathml produced. Anything it does not recognise is 'unsupported'.
"""
import re
from dataclasses import dataclass


class UnsupportedLatex(ValueError):
    pass


@dataclass
class Token:
    kind: str   # command, escaped, number, letter, struct, symbol
    text: str
    pos: int


TOKEN_RE = re.compile(r"""
      (?P<command>\\[A-Za-z]+)          # \sin, \alpha, \sum: one token each
    | (?P<escaped>\\.)                  # \, \; \{ ...
    | (?P<number>\d+(?:\.\d+)?)
    | (?P<letter>[A-Za-z])
    | (?P<struct>[{}^_])
    | (?P<symbol>[+\-=<>/()\[\]|,.!*])
    | (?P<space>\s+)
    | (?P<other>.)
""", re.VERBOSE)

# Commands that become one MathML leaf, and the text we expect in that leaf.
GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "iota": "ι",
    "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "ϕ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
FUNCTIONS = {name: name for name in
             ["sin", "cos", "tan", "sec", "csc", "cot", "log", "ln", "exp"]}
OPERATORS = {
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "mp": "∓",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "approx": "≈", "to": "→", "infty": "∞", "sum": "∑", "int": "∫",
}
LEAF_COMMANDS = {**GREEK, **FUNCTIONS, **OPERATORS}

# Commands that build structure or spacing and produce no leaf of their own.
STRUCTURAL_COMMANDS = {"frac", "dfrac", "tfrac", "sqrt", "left", "right",
                       "quad", "qquad"}
SPACING_ESCAPES = {"\\,", "\\;", "\\:", "\\!", "\\ "}


def tokenize(latex):
    tokens = []
    for match in TOKEN_RE.finditer(latex):
        kind = match.lastgroup
        if kind == "space":
            continue
        if kind == "other":
            raise UnsupportedLatex(
                f"unsupported character {match.group()!r} at position {match.start()}")
        tokens.append(Token(kind, match.group(), match.start()))
    return tokens


def _arg_end(tokens, i):
    """Index just past the argument starting at i: one token or a {...} group."""
    if i >= len(tokens):
        raise UnsupportedLatex("a ^ or _ has nothing after it")
    if tokens[i].text != "{":
        return i + 1
    depth = 0
    for j in range(i, len(tokens)):
        if tokens[j].text == "{":
            depth += 1
        elif tokens[j].text == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    raise UnsupportedLatex(f"unclosed '{{' at position {tokens[i].pos}")


def _subscript_first(tokens):
    """Rewrite x^a_b as x_b^a. MathML always stores the subscript first."""
    tokens = list(tokens)
    i = 0
    while i < len(tokens):
        if tokens[i].text == "^":
            sup_end = _arg_end(tokens, i + 1)
            if sup_end < len(tokens) and tokens[sup_end].text == "_":
                sub_end = _arg_end(tokens, sup_end + 1)
                tokens[i:sub_end] = tokens[sup_end:sub_end] + tokens[i:sup_end]
        i += 1
    return tokens


def _root_index_brackets(tokens):
    """Positions of the [ and ] in \\sqrt[n]{...}; they are structure, not symbols."""
    skip = set()
    for i, token in enumerate(tokens):
        if token.text == "\\sqrt" and i + 1 < len(tokens) and tokens[i + 1].text == "[":
            depth = 0
            for j in range(i + 1, len(tokens)):
                if tokens[j].text == "[":
                    depth += 1
                elif tokens[j].text == "]":
                    depth -= 1
                    if depth == 0:
                        skip.update({i + 1, j})
                        break
    return skip


def expected_leaves(tokens):
    """The symbols we expect as MathML leaves, in MathML reading order."""
    tokens = _subscript_first(tokens)
    skip = _root_index_brackets(tokens)
    leaves = []
    for i, token in enumerate(tokens):
        if i in skip or token.kind == "struct":
            continue
        if token.kind == "command":
            name = token.text[1:]
            if name in LEAF_COMMANDS:
                leaves.append(LEAF_COMMANDS[name])
            elif name not in STRUCTURAL_COMMANDS:
                raise UnsupportedLatex(
                    f"unsupported command {token.text} at position {token.pos}")
        elif token.kind == "escaped":
            if token.text not in SPACING_ESCAPES:
                raise UnsupportedLatex(
                    f"unsupported symbol {token.text} at position {token.pos}")
        else:
            leaves.append(token.text)
    return leaves


def structure_counts(tokens):
    """How many fractions, roots and scripts the source asks for."""
    texts = [t.text for t in tokens]
    return {
        "fractions": sum(texts.count(c) for c in ("\\frac", "\\dfrac", "\\tfrac")),
        "roots": texts.count("\\sqrt"),
        "scripts": texts.count("^") + texts.count("_"),
    }
