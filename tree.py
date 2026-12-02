"""Tidy the MathML into the tree every later step uses, and flag ambiguity.

Presentation MathML is flat where we need structure, so `build_tree` adds it:
  - brackets are paired into GROUP nodes (including `(a+b)^2`, where the
    converter attaches the power to the closing bracket alone),
  - sums and integrals get their limits and body attached (BIGOP nodes).

`find_flags` then lists notation whose meaning cannot be decided from the
symbols. Flagged notation is never given a guessed reading.
"""
from dataclasses import dataclass, field

from latex_tokens import FUNCTIONS

OPEN_TO_CLOSE = {"(": ")", "[": "]"}
CLOSERS = set(OPEN_TO_CLOSE.values())
BIG_OPERATORS = {"∑": "sum", "∫": "integral"}
RELATIONS = {"=", "<", ">", "≤", "≥", "≠", "≈", ","}
INVISIBLE = {chr(c) for c in range(0x2061, 0x2065)}
SCRIPT_KINDS = {"POW", "SUB", "SUBSUP"}
LEAF_KINDS = {"NUM", "IDENT", "FUNC", "OP"}
# The converter is not consistent about <mi> versus <mo> (it emits the plus-or-minus
# sign as an identifier and infinity as an operator), so we classify by symbol.
OPERATOR_SYMBOLS = set("+-=<>≤≥≠≈·×*÷/±∓→!,|") | set(OPEN_TO_CLOSE) | CLOSERS | set(BIG_OPERATORS)


class UnsupportedStructure(ValueError):
    pass


@dataclass
class Node:
    kind: str                 # NUM IDENT FUNC OP | ROW | FRAC POW SUB SUBSUP SQRT ROOT GROUP BIGOP
    text: str = ""            # leaves only; for GROUP the opening bracket; for BIGOP the operator
    slots: dict = field(default_factory=dict)   # named children, e.g. num/den, base/exp
    items: list = field(default_factory=list)   # ROW only: children in order
    id: str = ""
    flags: list = field(default_factory=list)   # rule names set while tidying

    def children(self):
        return self.items if self.kind == "ROW" else list(self.slots.values())


@dataclass
class Flag:
    rule: str
    node_id: str
    message: str


# -- MathML -> Node ------------------------------------------------------

def _leaf_text(element):
    text = "".join(ch for ch in (element.text or "").strip() if ch not in INVISIBLE)
    return text.replace("−", "-")


def _row(nodes):
    """A ROW of tidied nodes, unwrapped when it holds exactly one."""
    nodes = _attach_big_operators(_pair_brackets([n for n in nodes if n is not None]))
    return nodes[0] if len(nodes) == 1 else Node("ROW", items=nodes)


def _from_mathml(element):
    tag = element.tag
    kids = list(element)
    if tag == "mn":
        return Node("NUM", _leaf_text(element))
    if tag in ("mo", "mi"):
        text = _leaf_text(element)
        if not text:
            return None
        if text in FUNCTIONS:
            return Node("FUNC", text)
        if text in OPERATOR_SYMBOLS:
            return Node("OP", text)
        if len(text) != 1:
            raise UnsupportedStructure(f"unsupported symbol {text!r}")
        return Node("IDENT", text)
    if tag == "mspace":
        return None
    if tag in ("math", "mrow", "msqrt"):
        row = _row([_from_mathml(kid) for kid in kids])
        return Node("SQRT", slots={"radicand": row}) if tag == "msqrt" else row
    slot_names = {"mfrac": ("FRAC", ("num", "den")), "msup": ("POW", ("base", "exp")),
                  "msub": ("SUB", ("base", "sub")), "msubsup": ("SUBSUP", ("base", "sub", "sup")),
                  "mroot": ("ROOT", ("radicand", "index"))}
    if tag in slot_names:
        kind, names = slot_names[tag]
        if len(kids) != len(names):
            raise UnsupportedStructure(f"<{tag}> has {len(kids)} children, expected {len(names)}")
        return Node(kind, slots={name: _from_mathml(kid) for name, kid in zip(names, kids)})
    raise UnsupportedStructure(f"unsupported MathML element <{tag}>")


# -- bracket pairing -----------------------------------------------------

def _closer_of(node):
    """(bracket, script) if the node closes a bracket, bare or under a script."""
    if node.kind == "OP" and node.text in CLOSERS:
        return node.text, None
    if node.kind in SCRIPT_KINDS:
        base = node.slots["base"]
        if base.kind == "OP" and base.text in CLOSERS:
            return base.text, node
    return None, None


def _pair_brackets(nodes):
    stack = [[]]        # stack[-1] collects the items of the innermost open bracket
    opened = []         # the opening brackets still waiting for a match
    for node in nodes:
        if node.kind == "OP" and node.text in OPEN_TO_CLOSE:
            opened.append(node.text)
            stack.append([])
            continue
        closer, script = _closer_of(node)
        if closer is None:
            stack[-1].append(node)
            continue
        if not opened or OPEN_TO_CLOSE[opened[-1]] != closer:
            raise UnsupportedStructure(f"bracket {closer!r} has no matching opening bracket")
        body = stack.pop()
        if not body:
            raise UnsupportedStructure("empty brackets")
        group = Node("GROUP", opened.pop(), slots={"body": _row(body)})
        if script is not None:          # (a+b)^2: the power belongs to the whole group
            script.slots["base"] = group
            group = script
        stack[-1].append(group)
    if opened:
        raise UnsupportedStructure(f"bracket {opened[-1]!r} is never closed")
    return stack[0]


# -- sums and integrals --------------------------------------------------

def _big_operator_head(node):
    """(operator, lower, upper) if the node is a sum or integral sign, else None."""
    if node.kind == "OP" and node.text in BIG_OPERATORS:
        return node.text, None, None
    if node.kind in ("SUB", "SUBSUP") and node.slots["base"].kind == "OP" \
            and node.slots["base"].text in BIG_OPERATORS:
        return node.slots["base"].text, node.slots["sub"], node.slots.get("sup")
    return None


def _attach_big_operators(nodes):
    nodes = list(nodes)
    for i in range(len(nodes) - 1, -1, -1):     # right to left, so nested sums work
        head = _big_operator_head(nodes[i])
        if head is None:
            continue
        operator, lower, upper = head
        flags, variable, end = [], None, len(nodes)
        if operator == "∫":
            for k in range(i + 1, len(nodes) - 1):
                if nodes[k].kind == "IDENT" and nodes[k].text == "d" \
                        and nodes[k + 1].kind == "IDENT":
                    body, variable, end = nodes[i + 1:k], nodes[k + 1], k + 2
                    break
            else:
                body = nodes[i + 1:]
                flags.append("integral_without_differential")
        else:
            stop = len(nodes)
            for k in range(i + 2, len(nodes)):
                if nodes[k].kind == "OP" and (nodes[k].text in RELATIONS or nodes[k].text in "+-"):
                    stop = k
                    if nodes[k].text in "+-":
                        flags.append("sum_body_extent")
                    break
            body, end = nodes[i + 1:stop], stop
        if not body:
            raise UnsupportedStructure(f"the {BIG_OPERATORS[operator]} has nothing after it")
        slots = {"body": body[0] if len(body) == 1 else Node("ROW", items=body)}
        if lower is not None:
            slots["lower"] = lower
        if upper is not None:
            slots["upper"] = upper
        if variable is not None:
            slots["variable"] = variable
        nodes[i:end] = [Node("BIGOP", operator, slots=slots, flags=flags)]
    return nodes


# -- public --------------------------------------------------------------

def walk(node):
    yield node
    for child in node.children():
        yield from walk(child)


def build_tree(mathml_root):
    """Tidied tree for a checked conversion (`Conversion.root`)."""
    root = _from_mathml(mathml_root)
    for number, node in enumerate(walk(root)):
        node.id = f"n{number}"
    return root


def leaves(node):
    """Source symbols in the tree, brackets excluded (they are GROUP nodes).

    A sum or integral contributes its sign, and an integral its 'd'.
    """
    found = []
    for n in walk(node):
        if n.kind in LEAF_KINDS:
            found.append(n.text)
        elif n.kind == "BIGOP":
            found.append(n.text)
            if "variable" in n.slots:
                found.append("d")
    return found


def show(node):
    """One-line view, e.g. FRAC(num=ROW(x + 1), den=2)."""
    if node.kind in LEAF_KINDS:
        return node.text
    if node.kind == "ROW":
        return "ROW(" + " ".join(show(item) for item in node.items) + ")"
    inner = ", ".join(f"{name}={show(child)}" for name, child in node.slots.items())
    label = node.kind + (node.text if node.kind in ("GROUP", "BIGOP") else "")
    return f"{label}({inner})"


# -- flags ---------------------------------------------------------------

def _is_function_head(node):
    return node.kind == "FUNC" or (node.kind in SCRIPT_KINDS and node.slots["base"].kind == "FUNC")


def _is_minus_one(node):
    return (node.kind == "ROW" and len(node.items) == 2
            and node.items[0].kind == "OP" and node.items[0].text == "-"
            and node.items[1].kind == "NUM" and node.items[1].text == "1")


def _operands_from(items, start):
    """How many items in a row sit side by side, with no operator between, from `start`."""
    count = 0
    while start + count < len(items) and items[start + count].kind != "OP":
        count += 1
    return count


def find_flags(root, functions=(), variables=()):
    """Ambiguous notation in the tree.

    `functions` and `variables` are letters the caller declares, so that f(x+1)
    is read as a function call (or a product) instead of being flagged.
    """
    found = []

    def flag(rule, node, message):
        found.append(Flag(rule, node.id, message))

    for node in walk(root):
        for rule in node.flags:
            message = {"sum_body_extent": "it is unclear whether the terms after the sum belong to it",
                       "integral_without_differential": "the integral has no 'd x' to end it"}[rule]
            flag(rule, node, message)

        if node.kind == "POW" and _is_minus_one(node.slots["exp"]) \
                and node.slots["base"].kind == "FUNC":
            flag("inverse_or_reciprocal", node, "power -1 on a function: inverse or reciprocal")

        if node.kind != "ROW":
            continue
        items = node.items
        for i, item in enumerate(items):
            after = items[i + 1] if i + 1 < len(items) else None

            if _is_function_head(item) and after is not None and after.kind != "GROUP":
                if after.kind in ("POW", "SUBSUP") and after.slots["base"].kind in ("IDENT", "NUM"):
                    flag("function_power_scope", item,
                         "the power could apply to the argument or to the whole function")
                if _operands_from(items, i + 1) >= 2:
                    flag("function_argument_extent", item,
                         "it is unclear how much of what follows is the function's argument")

            if item.kind == "POW" and _is_minus_one(item.slots["exp"]) \
                    and item.slots["base"].kind == "IDENT" \
                    and (item.slots["base"].text in functions
                         or (after is not None and after.kind == "GROUP"
                             and item.slots["base"].text not in variables)):
                flag("inverse_or_reciprocal", item, "power -1 on a function: inverse or reciprocal")

            if item.kind == "OP" and item.text == "/" and _operands_from(items, i + 1) >= 2:
                flag("slash_juxtaposition", item,
                     "it is unclear how much of what follows the slash is divided")

            if item.kind == "IDENT" and after is not None and after.kind == "GROUP" \
                    and after.text == "(" \
                    and item.text not in functions and item.text not in variables:
                flag("undeclared_application", item,
                     f"'{item.text}(...)' could be a function call or a product")

            if item.kind == "NUM" and after is not None and after.kind == "FRAC" \
                    and after.slots["num"].kind == "NUM" and after.slots["den"].kind == "NUM":
                flag("mixed_number", item, "a number before a fraction: mixed number or product")
    return found
