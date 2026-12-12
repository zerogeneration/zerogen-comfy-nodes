"""Generates zerogen_comfy_nodes/credential_rules.py, the provider key rules the pack removes from
what it saves, from the rules file of a pinned Betterleaks release. Only that TOML file is
fetched, as data, and it must match the pinned SHA-256.

A port of the ZeroGen platform's generator (apps/web/scripts/generate-credential-rules.ts):
the same release, exclusions and caps, with Go RE2 patterns converted to Python `re` and the
same backtracking work bound screening each one, since Python's engine backtracks too.

Run it with Python 3.11 or later, from the repository root:

    python scripts/generate_credential_rules.py [--source betterleaks.toml]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.request
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from re import _constants as sre
from re import _parser
from typing import Any

import tomllib

BETTERLEAKS = {
    "tag": "v1.9.0",
    "sha256": "a8f553eb634ac3c5c1ca3f0dc95e2b8abdea7d14b622604c5af07f30ce7926ef",
}
SOURCE_URL = (
    "https://raw.githubusercontent.com/betterleaks/betterleaks/{tag}/config/betterleaks.toml"
)

# Betterleaks' LICENSE at the pinned tag. Its rules are copied into the generated module, which
# therefore carries this notice.
LICENSE = """MIT License

Copyright (c) 2026 Zachary Rice

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""

CAPS = {"secret": 1024, "context": 64}
"""Caps for unbounded quantifiers, so one match attempt reads bounded text: a secret can be
long, the separators before it cannot."""
MAX_ATTEMPT_WORK = 20_000
"""The most character tests one match attempt of any kept pattern may make."""
EXCLUDED = {
    "generic-api-key": "generic: removes ordinary values without its upstream filter",
}
"""Rules left out on purpose. Upstream, generic-api-key leans on a token-efficiency model this
port doesn't carry; the platform measured its entropy floor alone redacting ordinary names."""
SUBSTRING_ALLOWLISTS = {
    "stripe-access-token ^sk_live_a2V5Xz": "a prefix: WorkOS live keys share Stripe's shape",
    "proof-full-access-api-key ^prf_(?:cli_)?test_": "a prefix: Proof's test keys",
    "workos-production-api-key.1 (?i)example": "a key containing the word is a placeholder",
}
"""Allowlist patterns that mean a substring; every other must match the whole candidate."""

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "zerogen_comfy_nodes" / "credential_rules.py"
WORST_CASES = ROOT / "tests" / "credential_worst_cases.json"


class ConversionError(Exception):
    pass


class UnsupportedFilter(Exception):
    pass


# ------------------------------------------------------------------------------ CEL filters
# The subset of Betterleaks' CEL `filter` expressions this port understands: a disjunction of
# simple tests, where true discards a finding. Leaving a term out only discards less.

TOKEN = re.compile(
    r"""(?P<space>\s+|//[^\n]*)|`(?P<raw>[^`]*)`|"(?P<str>(?:[^"\\]|\\["\\])*)"|"""
    r"""(?P<num>\d+(?:\.\d+)?)|(?P<ident>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)|"""
    r"""(?P<punct>\|\||&&|<=|>=|==|!=|[()\[\],!<>?:;=])"""
)


def _tokens(text: str) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    index = 0
    while index < len(text):
        match = TOKEN.match(text, index)
        if not match:
            raise UnsupportedFilter(f"unexpected {text[index]!r}")
        index = match.end()
        kind = match.lastgroup
        if kind == "space":
            continue
        if kind == "raw":
            out.append(("str", match["raw"]))
        elif kind == "str":
            out.append(("str", re.sub(r"\\(.)", r"\1", match["str"])))
        elif kind == "num":
            out.append(("num", float(match["num"])))
        else:
            out.append((kind, match[kind]))
    return out


class _FilterParser:
    def __init__(self, tokens: list[tuple[str, Any]]) -> None:
        self.tokens, self.index = tokens, 0

    def peek(self) -> Any:
        return self.tokens[self.index][1] if self.index < len(self.tokens) else None

    def take(self, value: str | None = None) -> tuple[str, Any]:
        if self.index >= len(self.tokens):
            raise UnsupportedFilter(f"expected {value or 'a token'}")
        token = self.tokens[self.index]
        self.index += 1
        if value is not None and token[1] != value:
            raise UnsupportedFilter(f"expected {value}")
        return token

    def disjunction(self) -> list[dict[str, Any]]:
        terms = self.term()
        while self.peek() == "||":
            self.index += 1
            terms += self.term()
        return terms

    def term(self) -> list[dict[str, Any]]:
        if self.peek() == "(":
            self.index += 1
            inner = self.disjunction()
            self.take(")")
            return inner
        negated = self.peek() == "!"
        if negated:
            self.index += 1
        kind, name = self.take()
        if kind != "ident":
            raise UnsupportedFilter(f"unexpected {name}")
        self.take("(")
        args = []
        while self.peek() != ")":
            args.append(self.argument())
            if self.peek() == ",":
                self.index += 1
        self.take(")")
        if self.peek() in ("<", "<=", ">", ">="):
            if negated:
                raise UnsupportedFilter("negated comparison")
            _, op = self.take()
            kind, value = self.take()
            if kind != "num":
                raise UnsupportedFilter("non-numeric comparison")
            return [{"compare": op, "name": name, "args": args, "value": value}]
        return [{"negated": negated, "name": name, "args": args}]

    def argument(self) -> Any:
        kind, value = self.take()
        if kind == "ident" and value in ("finding", "attributes"):
            self.take("[")
            key_kind, key = self.take()
            if key_kind != "str":
                raise UnsupportedFilter("computed field")
            self.take("]")
            return ("field", f"{value}.{key}")
        if value == "[":
            items = []
            while self.peek() != "]":
                item_kind, item = self.take()
                if item_kind != "str":
                    raise UnsupportedFilter("non-string list item")
                items.append(item)
                if self.peek() == ",":
                    self.index += 1
            self.take("]")
            return ("list", items)
        raise UnsupportedFilter(f"unsupported argument {value}")


def port_filter(expression: str | None) -> dict[str, Any]:
    """What a filter discards: an entropy floor, allow and require patterns, stopwords."""
    ported: dict[str, Any] = {"allow": [], "require": [], "stopwords": [], "omitted": []}
    if not expression or not expression.strip():
        return ported
    parser = _FilterParser(_tokens(expression))
    terms = parser.disjunction()
    if parser.index < len(parser.tokens):
        raise UnsupportedFilter(f"unsupported {parser.peek()}")
    for term in terms:
        name = term["name"].removeprefix("filter.")
        args = term["args"]
        subject = args[0][1] if args and args[0][0] == "field" else None
        values = args[1][1] if len(args) > 1 and args[1][0] == "list" else None
        if "compare" in term:
            if name == "entropy" and subject == "finding.secret" and term["compare"][0] == "<":
                ported["entropy"] = (term["value"], term["compare"] == "<=")
            elif name == "tokenRatio":
                ported["omitted"].append("token efficiency")
            else:
                raise UnsupportedFilter(f"{term['name']} comparison")
            continue
        if name == "failsTokenEfficiency":
            ported["omitted"].append("token efficiency")
            continue
        if subject == "attributes.path":
            ported["omitted"].append("path allowlist")
            continue
        target = {"finding.secret": "secret", "finding.match": "match"}.get(subject or "")
        if not target or values is None:
            raise UnsupportedFilter(f"{term['name']} on {subject or 'a value'}")
        if name == "matchesAny":
            ported["require" if term["negated"] else "allow"].append((target, values))
        elif name == "containsAny" and not term["negated"] and target == "secret":
            ported["stopwords"] += [value.lower() for value in values]
        else:
            raise UnsupportedFilter(f"{'!' if term['negated'] else ''}{term['name']}")
    return ported


# ------------------------------------------------------------------------------ RE2 to Python
# The pattern is rewritten where RE2 and Python's syntax differ, parsed with Python's own
# parser, rewritten again (adjacent repeats merged, unbounded ones capped) and emitted.

OTHER = 128
"""Every non-ASCII character: patterns compile with re.ASCII, as RE2's classes are ASCII."""
ALL = (1 << 129) - 1


def _bit(code: int) -> int:
    return 1 << (code if code < 128 else OTHER)


def _span(start: int, end: int) -> int:
    return sum(1 << code for code in range(start, end + 1))


DIGIT = _span(48, 57)
WORD = DIGIT | _span(65, 90) | _span(97, 122) | _bit(95)
SPACE = _span(9, 13) | _bit(32)
CATEGORIES = {
    sre.CATEGORY_DIGIT: (DIGIT, r"\d"),
    sre.CATEGORY_NOT_DIGIT: (ALL & ~DIGIT, r"\D"),
    sre.CATEGORY_WORD: (WORD, r"\w"),
    sre.CATEGORY_NOT_WORD: (ALL & ~WORD, r"\W"),
    sre.CATEGORY_SPACE: (SPACE, r"\s"),
    sre.CATEGORY_NOT_SPACE: (ALL & ~SPACE, r"\S"),
}
POSIX = {
    "alnum": "0-9A-Za-z",
    "alpha": "A-Za-z",
    "ascii": r"\x00-\x7f",
    "blank": r"\t ",
    "cntrl": r"\x00-\x1f\x7f",
    "digit": "0-9",
    "graph": "!-~",
    "lower": "a-z",
    "print": " -~",
    "punct": r"!-/:-@\[-`{-~",
    "space": r"\t\n\v\f\r ",
    "upper": "A-Z",
    "word": "0-9A-Za-z_",
    "xdigit": "0-9A-Fa-f",
}
ASSERTS = {
    sre.AT_BEGINNING: "^",
    sre.AT_BEGINNING_STRING: r"\A",
    sre.AT_END: "$",
    sre.AT_END_STRING: r"\Z",
    sre.AT_BOUNDARY: r"\b",
    sre.AT_NON_BOUNDARY: r"\B",
}
INF = float("inf")


def _fold(chars: int) -> int:
    out = chars
    for code in range(65, 91):
        if chars >> code & 1:
            out |= 1 << (code + 32)
        if chars >> (code + 32) & 1:
            out |= 1 << code
    return out


@dataclass
class Node:
    kind: str  # chars, assert, seq, alt, group, repeat
    source: str = ""
    chars: int = 0
    items: list[Node] = field(default_factory=list)
    capture: bool = False
    name: str | None = None
    flags: str = ""
    min: int = 0
    max: float = 0
    lazy: bool = False


def _class_end(pattern: str, start: int) -> int:
    index = start + 1
    if pattern[index : index + 1] == "^":
        index += 1
    if pattern[index : index + 1] == "]":
        index += 1
    while index < len(pattern):
        if pattern[index] == "\\":
            index += 2
            continue
        if pattern.startswith("[:", index) and (close := pattern.find(":]", index + 2)) > 0:
            index = close + 2
            continue
        if pattern[index] == "]":
            return index + 1
        index += 1
    raise ConversionError("unterminated character class")


def _posix(text: str) -> str:
    def expand(match: re.Match[str]) -> str:
        if match[1] or match[2] not in POSIX:
            raise ConversionError(f"POSIX class {match[0]}")
        return POSIX[match[2]]

    return re.sub(r"\[:(\^?)(\w+):\]", expand, text)


def _flag_text(on: set[str], off: set[str]) -> str:
    return "".join(sorted(on)) + ("-" + "".join(sorted(off)) if off else "")


def rewrite(pattern: str) -> tuple[str, str]:
    """RE2 source in Python syntax, and the leading global flags. RE2 lets `(?i)` appear
    mid-pattern, applying to the rest of its group across `|`; each such span becomes a scoped
    `(?i:...)`."""
    leading = ""
    while match := re.match(r"\(\?([imsU]+)\)", pattern):
        leading += match[1]
        pattern = pattern[match.end() :]
    if "U" in leading:
        raise ConversionError("ungreedy flag")
    out: list[str] = []
    # Per open group: the flags set inside it so far, and whether a scoped group is open.
    stack: list[list[Any]] = [[set(), set(), False]]
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            escape = pattern[index + 1 : index + 2]
            if escape == "z":
                out.append(r"\Z")
            elif escape in ("Q", "E", "p", "P", "C", "x") and not re.match(
                r"\\x[0-9A-Fa-f]{2}", pattern[index:]
            ):
                raise ConversionError(f"escape \\{escape}")
            else:
                out.append(pattern[index : index + 2])
            index += 2
            continue
        if char == "[":
            end = _class_end(pattern, index)
            out.append(_posix(pattern[index:end]))
            index = end
            continue
        top = stack[-1]
        if char == "(":
            flags = re.match(r"\(\?([imsU]*)(?:-([imsU]+))?\)", pattern[index:])
            if flags:
                on, off = set(flags[1]), set(flags[2] or "")
                if "U" in on | off:
                    raise ConversionError("ungreedy flag")
                if top[2]:
                    out.append(")")
                top[0], top[1] = (top[0] - off) | on, (top[1] - on) | off
                out.append(f"(?{_flag_text(top[0], top[1])}:")
                top[2] = True
                index += flags.end()
                continue
            opening = re.match(r"\(\?P?<\w+>|\(\?[imsU-]*:|\(", pattern[index:])
            assert opening is not None
            if "U" in opening[0]:
                raise ConversionError("ungreedy flag")
            out.append(opening[0].replace("(?<", "(?P<"))
            stack.append([set(), set(), False])
            index += opening.end()
            continue
        if char == "|":
            if top[2]:
                out.append(")")
            out.append("|")
            if top[0] or top[1]:
                out.append(f"(?{_flag_text(top[0], top[1])}:")
            index += 1
            continue
        if char == ")":
            if len(stack) == 1:
                raise ConversionError("unbalanced )")
            if stack.pop()[2]:
                out.append(")")
            out.append(")")
            index += 1
            continue
        out.append(char)
        index += 1
    if len(stack) != 1:
        raise ConversionError("unbalanced (")
    if stack[0][2]:
        out.append(")")
    return "".join(out), leading


def _literal(code: int) -> str:
    controls = {9: r"\t", 10: r"\n", 11: r"\v", 12: r"\f", 13: r"\r"}
    if code in controls:
        return controls[code]
    if code < 32 or code == 127:
        return f"\\x{code:02x}"
    if code > 127:
        return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"
    char = chr(code)
    return char if char.isalnum() or char in "_ " else re.escape(char)


def _class(items: list[Any], fold: bool) -> tuple[int, str]:
    negate, chars, parts = False, 0, []
    for op, value in items:
        if op is sre.NEGATE:
            negate = True
        elif op is sre.LITERAL:
            chars |= _bit(value)
            parts.append(_literal(value))
        elif op is sre.RANGE:
            low, high = value
            chars |= _span(low, min(high, 127)) | (_bit(OTHER) if high > 127 else 0)
            parts.append(f"{_literal(low)}-{_literal(high)}")
        elif op is sre.CATEGORY:
            mask, text = CATEGORIES[value]
            chars |= mask
            parts.append(text)
        else:
            raise ConversionError(f"class item {op}")
    if fold:
        chars = _fold(chars)
    if negate:
        chars = ALL & ~chars
    return chars, "[" + ("^" if negate else "") + "".join(parts) + "]"


def _convert(data: Any, flags: set[str], names: dict[int, str]) -> Node:
    items: list[Node] = []
    fold = "i" in flags
    for op, value in data:
        if op is sre.LITERAL:
            chars = _fold(_bit(value)) if fold else _bit(value)
            items.append(Node("chars", _literal(value), chars))
        elif op is sre.NOT_LITERAL:
            chars = _fold(_bit(value)) if fold else _bit(value)
            items.append(Node("chars", f"[^{_literal(value)}]", ALL & ~chars))
        elif op is sre.ANY:
            items.append(Node("chars", ".", ALL if "s" in flags else ALL & ~_bit(10)))
        elif op is sre.IN:
            chars, source = _class(value, fold)
            items.append(Node("chars", source, chars))
        elif op is sre.AT:
            items.append(Node("assert", ASSERTS[value]))
        elif op is sre.BRANCH:
            options = [_convert(option, flags, names) for option in value[1]]
            items.append(Node("alt", items=options))
        elif op is sre.SUBPATTERN:
            group, on, off, body = value
            on_flags = {f for f, bit in (("i", 2), ("m", 8), ("s", 16)) if on & bit}
            off_flags = {f for f, bit in (("i", 2), ("m", 8), ("s", 16)) if off & bit}
            inner = (flags | on_flags) - off_flags
            items.append(
                Node(
                    "group",
                    items=[_convert(body, inner, names)],
                    capture=group is not None,
                    name=names.get(group) if group is not None else None,
                    flags=_flag_text(on_flags, off_flags) if on_flags or off_flags else "",
                )
            )
        elif op in (sre.MAX_REPEAT, sre.MIN_REPEAT):
            low, high, body = value
            items.append(
                Node(
                    "repeat",
                    items=[_convert(body, flags, names)],
                    min=low,
                    max=INF if high == sre.MAXREPEAT else high,
                    lazy=op is sre.MIN_REPEAT,
                )
            )
        else:
            raise ConversionError(f"unsupported construct {op}")
    return items[0] if len(items) == 1 else Node("seq", items=items)


def _body(node: Node) -> Node:
    return node.items[0]


def emit(node: Node, top: bool = True) -> str:
    """Python source for a node."""
    if node.kind in ("chars", "assert"):
        return node.source
    if node.kind == "seq":
        return "".join(emit(item, False) for item in node.items)
    if node.kind == "alt":
        text = "|".join(emit(option, True) for option in node.items)
        return text if top else f"(?:{text})"
    if node.kind == "group":
        if node.capture:
            opening = f"(?P<{node.name}>" if node.name else "("
        else:
            opening = f"(?{node.flags}:" if node.flags else "(?:"
        return opening + emit(_body(node), True) + ")"
    body = _body(node)
    atom = emit(body, False)
    if body.kind not in ("chars", "group"):
        atom = f"(?:{atom})"
    if (node.min, node.max) == (0, 1):
        quantifier = "?"
    elif node.max == INF:
        quantifier = {0: "*", 1: "+"}.get(node.min, f"{{{node.min},}}")
    elif node.min == node.max:
        quantifier = f"{{{node.min}}}"
    else:
        quantifier = f"{{{node.min},{int(node.max)}}}"
    return atom + quantifier + ("?" if node.lazy else "")


def _walk(node: Node):
    yield node
    for item in node.items:
        yield from _walk(item)


def is_unbounded(node: Node) -> bool:
    return any(item.kind == "repeat" and item.max == INF for item in _walk(node))


def first_capture_is_conditional(node: Node) -> bool:
    """Whether the first capture may not hold the secret: inside a repeat it holds one
    iteration, or nothing when optional; inside an alternation, one choice."""

    def visit(item: Node, conditional: bool) -> bool | None:
        if item.kind == "group":
            return conditional if item.capture else visit(_body(item), conditional)
        if item.kind == "repeat":
            return visit(_body(item), conditional or item.min != 1 or item.max != 1)
        for child in item.items:
            found = visit(child, conditional or item.kind == "alt")
            if found is not None:
                return found
        return None

    return bool(visit(node, False))


def max_length(node: Node) -> float:
    if node.kind == "chars":
        return 1
    if node.kind == "assert":
        return 0
    if node.kind == "seq":
        return sum(max_length(item) for item in node.items)
    if node.kind == "alt":
        return max(max_length(item) for item in node.items)
    if node.kind == "group":
        return max_length(_body(node))
    return 0 if node.max == 0 else node.max * max_length(_body(node))


def merge_adjacent_repeats(node: Node) -> Node:
    """Adjacent greedy repeats of one character set merge, so `[x]{20,1000}[x]{0,24}` can't
    split one run 24,000 ways when the text after it fails. The language and the leftmost-first
    match are unchanged."""
    items = [merge_adjacent_repeats(item) for item in node.items]
    if node.kind != "seq":
        node.items = items
        return node
    merged: list[Node] = []
    for item in items:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.kind == item.kind == "repeat"
            and not previous.lazy
            and not item.lazy
            and _body(previous).kind == _body(item).kind == "chars"
            and _body(previous).chars == _body(item).chars
            and _body(previous).source == _body(item).source
        ):
            previous.min += item.min
            previous.max += item.max
            continue
        merged.append(item)
    node.items = merged
    return node


def cap_repeats(node: Node, in_secret: bool) -> Node:
    """Caps every unbounded quantifier, so one match attempt reads bounded text."""
    inner = in_secret or (node.kind == "group" and node.capture)
    node.items = [cap_repeats(item, inner) for item in node.items]
    if node.kind == "repeat" and node.max == INF:
        node.max = max(node.min, CAPS["secret" if in_secret else "context"])
    return node


@dataclass
class Converted:
    source: str
    flags: str
    groups: int
    node: Node


def convert(pattern: str, caps: bool = False) -> Converted:
    """An RE2 pattern converted to Python `re` source and flags, compiled with re.ASCII."""
    source, leading = rewrite(pattern)
    flags = {f for f in leading if f in "ims"}
    parse_flags = sum({"i": re.I, "m": re.M, "s": re.S}[f] for f in flags) | re.ASCII
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            parsed = _parser.parse(source, parse_flags)
    except (re.error, FutureWarning, DeprecationWarning) as error:
        raise ConversionError(f"Python rejected the pattern: {error}") from error
    groups = parsed.state.groups - 1
    names = {number: name for name, number in parsed.state.groupdict.items()}
    node = merge_adjacent_repeats(_convert(parsed.data, flags, names))
    if caps:
        node = cap_repeats(node, groups == 0)
    emitted = emit(node)
    flag_text = "".join(sorted(flags))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            compiled = re.compile(emitted, parse_flags)
    except (re.error, FutureWarning, DeprecationWarning) as error:
        raise ConversionError(f"Python rejected the conversion: {error}") from error
    if compiled.groups != groups:
        raise ConversionError("capture groups changed")
    return Converted(emitted, flag_text, groups, node)


# ------------------------------------------------------------------------------ work bound
# A backtracking matcher's work from one start position is the number of partial paths through
# the pattern it extends, one character test each. The bound is the most such tests any input
# can cause from one start: an exhaustive search over the pattern's automaton, one character
# class at a time, keeping for each set of live paths the worst sum it can be reached with.
# Assertions always pass and a match never ends the attempt, which can only raise the bound.


class _Unbounded(Exception):
    pass


def _automaton(node: Node, limit: int) -> list[tuple[Any, ...]] | None:
    states: list[tuple[Any, ...]] = []

    def add(state: tuple[Any, ...]) -> int:
        states.append(state)
        if len(states) > limit:
            raise _Unbounded
        return len(states) - 1

    def build(item: Node, after: int) -> int:
        if item.kind == "chars":
            return add(("chars", item.chars, after))
        if item.kind == "assert":
            return after
        if item.kind == "seq":
            for child in reversed(item.items):
                after = build(child, after)
            return after
        if item.kind == "alt":
            return add(("split", [build(option, after) for option in item.items]))
        if item.kind == "group":
            return build(_body(item), after)
        start = after
        if item.max == INF:
            loop = add(("split", []))
            states[loop] = ("split", [build(_body(item), loop), after])
            start = loop
        else:
            for _ in range(item.min, int(item.max)):
                start = add(("split", [build(_body(item), start), after]))
        for _ in range(item.min):
            start = build(_body(item), start)
        return start

    try:
        accept = add(("accept",))
        start = build(node, accept)
        states.append(("split", [start]))
        return states
    except _Unbounded:
        return None


def _representative(symbol: int) -> str:
    return "é" if symbol == OTHER else chr(symbol)


def work_bound(
    node: Node,
    max_input: float = INF,
    max_states: int = 50_000,
    max_vectors: int = 500_000,
    max_effort: int = 20_000_000,
) -> tuple[float, str]:
    """The most character tests one match attempt can make, and an input reaching it; infinity
    when the search exceeds its own limits, so a pattern that can't be analysed is unsafe."""
    loops = is_unbounded(node)
    if max_input == INF and loops:
        return INF, ""
    states = _automaton(node, max_states)
    if states is None:
        return INF, ""
    sets = list({state[1] for state in states if state[0] == "chars"})
    classes: dict[tuple[int, ...], int] = {}
    for symbol in range(129):
        signature = tuple(chars >> symbol & 1 for chars in sets)
        known = classes.get(signature)
        if known is None or (33 <= symbol <= 126 and not 33 <= known <= 126):
            classes[signature] = symbol
    symbols = list(classes.values())
    accepts = [
        [bool(state[1] >> symbol & 1) for symbol in symbols] if state[0] == "chars" else []
        for state in states
    ]
    memo: dict[int, dict[int, int]] = {}
    open_states: set[int] = set()

    def closure_of(index: int) -> dict[int, int]:
        known = memo.get(index)
        if known is not None:
            return known
        state = states[index]
        out: dict[int, int] = {}
        if state[0] == "chars":
            out[index] = 1
        elif state[0] == "split":
            if index in open_states:
                raise _Unbounded  # a loop that consumes nothing
            open_states.add(index)
            for target in state[1]:
                for found, count in closure_of(target).items():
                    out[found] = out.get(found, 0) + count
            open_states.discard(index)
        memo[index] = out
        return out

    def close(seeds: dict[int, int]) -> dict[int, int]:
        out: dict[int, int] = {}
        for seed, weight in seeds.items():
            for found, count in closure_of(seed).items():
                out[found] = out.get(found, 0) + weight * count
        return out

    effort = 0

    def step(paths: dict[int, int], symbol_index: int) -> dict[int, int]:
        nonlocal effort
        effort += len(paths)
        if effort > max_effort:
            raise _Unbounded
        seeds: dict[int, int] = {}
        for index, count in paths.items():
            if accepts[index][symbol_index]:
                after = states[index][2]
                seeds[after] = seeds.get(after, 0) + count
        return close(seeds) if seeds else seeds

    def key_of(paths: dict[int, int]) -> tuple[tuple[int, int], ...]:
        return tuple(sorted(paths.items()))

    def longest_path(first: dict[int, int]) -> tuple[float, str]:
        best_of: dict[Any, tuple[int, int, Any]] = {}
        # Frames: key, paths, next symbol index, best future, its symbol, its child key.
        stack: list[list[Any]] = [[key_of(first), first, 0, 0, -1, None]]
        while stack:
            top = stack[-1]
            if top[2] < len(symbols):
                symbol_index = top[2]
                top[2] += 1
                child = step(top[1], symbol_index)
                if not child:
                    continue
                key = key_of(child)
                known = best_of.get(key)
                if known is None:
                    top[2] -= 1  # revisit once the child is known
                    stack.append([key, child, 0, 0, -1, None])
                elif known[0] > top[3]:
                    top[3], top[4], top[5] = known[0], symbols[symbol_index], key
                continue
            future = sum(top[1].values()) + top[3]
            best_of[top[0]] = (future, top[4], top[5])
            if len(best_of) > max_vectors:
                raise _Unbounded
            stack.pop()
        root = best_of[key_of(first)]
        witness, entry = "", root
        while entry[2] is not None:
            witness += _representative(entry[1])
            entry = best_of[entry[2]]
        return root[0], witness

    def bounded_depth(first: dict[int, int], limit: float) -> tuple[float, str]:
        frontier = {(): (first, sum(first.values()), "")}
        best = frontier[()]
        depth = 0
        while frontier and depth < limit:
            following: dict[Any, tuple[dict[int, int], int, str]] = {}
            for paths, total, witness in frontier.values():
                for symbol_index, symbol in enumerate(symbols):
                    child = step(paths, symbol_index)
                    if not child:
                        continue
                    reached = total + sum(child.values())
                    key = key_of(child)
                    known = following.get(key)
                    if known is None or known[1] < reached:
                        following[key] = (child, reached, witness + _representative(symbol))
            if len(following) > max_vectors:
                raise _Unbounded
            frontier = following
            for entry in frontier.values():
                if entry[1] > best[1]:
                    best = entry
            depth += 1
        return best[1], best[2]

    try:
        first = close({len(states) - 1: 1})
        return bounded_depth(first, max_input) if loops else longest_path(first)
    except _Unbounded:
        return INF, ""


# ------------------------------------------------------------------------------ the module


def _allowlist(
    patterns: list[str], max_input: float, notes: list[str], owner: str | None = None
) -> list[tuple[str, str]]:
    """Allowlist patterns converted under the work limit; a failing one is left out, which only
    removes more. With `owner`, each must match the whole candidate unless listed in
    SUBSTRING_ALLOWLISTS."""
    out = []
    for source in patterns:
        whole = owner is not None and f"{owner} {source}" not in SUBSTRING_ALLOWLISTS
        try:
            converted = convert(f"^(?:{source})$" if whole else source)
        except ConversionError as error:
            notes.append(f"allowlist pattern left out ({error}): {source}")
            continue
        steps, _ = work_bound(converted.node, max_input=max_input)
        if steps > MAX_ATTEMPT_WORK:
            notes.append(f"allowlist pattern left out (ReDoS): {source}")
        else:
            out.append((converted.source, converted.flags))
    return out


def build(toml: str) -> dict[str, Any]:
    config = tomllib.loads(toml)
    module: dict[str, Any] = {
        "rules": [],
        "skipped": {},
        "dropped": {},
        "notes": {},
        "worst": {},
    }
    longest = 0.0
    for source in config["rules"]:
        rule_id = source["id"]
        notes: list[str] = []
        skip = module["skipped"]
        if rule_id in EXCLUDED:
            skip[rule_id] = EXCLUDED[rule_id]
            continue
        if not source.get("regex"):
            skip[rule_id] = "matches file paths only"
            continue
        if source.get("path"):
            skip[rule_id] = f"applies only to files matching {source['path']}"
            continue
        if source.get("skipReport"):
            skip[rule_id] = "a component Betterleaks reports only with the rule it completes"
            continue
        keywords = list(dict.fromkeys(k.lower() for k in source.get("keywords") or []))
        if not keywords or any(not re.fullmatch(r"[\x20-\x7e]+", k) for k in keywords):
            skip[rule_id] = "needs printable ASCII keywords to prefilter on"
            continue
        try:
            converted = convert(source["regex"], caps=True)
        except ConversionError as error:
            skip[rule_id] = f"regex: {error}"
            continue
        try:
            ported = port_filter(source.get("filter"))
        except UnsupportedFilter as error:
            skip[rule_id] = f"its filter needs more than entropy, allowlist and stopwords ({error})"
            continue
        if is_unbounded(convert(source["regex"]).node):
            notes.append(f"unbounded repeats capped at {CAPS['secret']} and {CAPS['context']}")
        steps, witness = work_bound(converted.node)
        if steps > MAX_ATTEMPT_WORK:
            module["dropped"][rule_id] = (
                f"one match attempt can make {steps} character tests (limit {MAX_ATTEMPT_WORK})"
                if steps != INF
                else "its backtracking work could not be bounded"
            )
            continue
        group = source.get("secretGroup")
        if group is None:
            conditional = first_capture_is_conditional(converted.node)
            group = 1 if converted.groups > 0 and not conditional else 0
        rule: dict[str, Any] = {
            "id": rule_id,
            "keywords": keywords,
            "pattern": (converted.source, converted.flags),
            "group": group,
        }
        length = max_length(converted.node)
        longest = max(longest, length)
        if "entropy" in ported:
            rule["entropy"] = ported["entropy"]
        for omitted in dict.fromkeys(ported["omitted"]):
            notes.append(f"filter term omitted: {omitted}")
        allow = [p for target, ps in ported["allow"] if target == "secret" for p in ps]
        allow_match = [p for target, ps in ported["allow"] if target == "match" for p in ps]
        if converted_allow := _allowlist(allow, length, notes, rule_id):
            rule["allow"] = converted_allow
        if converted_match := _allowlist(allow_match, length, notes, rule_id):
            rule["allow_match"] = converted_match
        required = []
        for target, patterns in ported["require"]:
            converted_required = _allowlist(patterns, length, notes) if target == "secret" else []
            if len(converted_required) == len(patterns):
                required.append(converted_required)
            else:
                notes.append("filter term omitted: a requirement that could not be ported whole")
        if required:
            rule["require"] = required
        if ported["stopwords"]:
            rule["stopwords"] = ported["stopwords"]
        module["rules"].append(rule)
        module["worst"][rule_id] = [steps, witness]
        if notes:
            module["notes"][rule_id] = notes
    global_filter = port_filter(config.get("filter"))
    global_notes: list[str] = []
    module["global_allow"] = _allowlist(
        [p for target, ps in global_filter["allow"] if target == "secret" for p in ps],
        longest,
        global_notes,
        "(global filter)",
    )
    module["global_stopwords"] = global_filter["stopwords"]
    if global_notes:
        module["notes"]["(global filter)"] = global_notes
    stale = [
        entry
        for entry in SUBSTRING_ALLOWLISTS
        if not any(
            rule["id"] == entry.split(" ")[0]
            and entry.split(" ", 1)[1] in (rule.get("filter") or "")
            for rule in config["rules"]
        )
    ]
    if stale:
        module["notes"]["(substring allowlists)"] = [f"not upstream: {e}" for e in stale]
    return module


def render(module: dict[str, Any]) -> str:
    license_text = "\n".join(f"# {line}".rstrip() for line in LICENSE.split("\n"))
    skipped = {**module["skipped"]}
    skipped.update({k: f"ReDoS: {v}" for k, v in module["dropped"].items()})
    lines = [
        "# Generated by scripts/generate_credential_rules.py from Betterleaks",
        f"# {BETTERLEAKS['tag']} (https://github.com/betterleaks/betterleaks), "
        "config/betterleaks.toml,",
        f"# SHA-256 {BETTERLEAKS['sha256']}.",
        "# Do not edit; regenerate with `python scripts/generate_credential_rules.py`.",
        "#",
        "# The rules below are converted from Betterleaks' Go RE2 patterns and filters.",
        "# Betterleaks is distributed under this license:",
        "#",
        license_text,
        '"""Provider key rules, each a dict: `id`; lowercase `keywords`, one of which text must',
        "hold for the rule to run; `pattern`, Python source and flags, compiled with re.ASCII;",
        "`group`, the capture holding the secret (0: the whole match); and what makes a match",
        "not a secret: `entropy` (threshold, inclusive), `allow` and `allow_match` patterns on",
        "the secret and the whole match, `require` (each group must have a pattern that",
        'matches), and `stopwords`."""',
        "",
        f"BETTERLEAKS_RELEASE = {BETTERLEAKS!r}",
        "",
        f"MAX_ATTEMPT_WORK = {MAX_ATTEMPT_WORK}",
        '"""The most character tests one match attempt of any pattern below can make."""',
        "",
        "RULES = [",
        *(f"    {rule!r}," for rule in module["rules"]),
        "]",
        "",
        "GLOBAL_ALLOW = [",
        *(f"    {pattern!r}," for pattern in module["global_allow"]),
        "]",
        '"""Betterleaks\' global filter: never a secret."""',
        "",
        f"GLOBAL_STOPWORDS = {module['global_stopwords']!r}",
        "",
        "SKIPPED_RULES = {",
        *(f"    {rule_id!r}: {reason!r}," for rule_id, reason in skipped.items()),
        "}",
        '"""Upstream rules not converted, with the reason."""',
        "",
    ]
    return "\n".join(lines)


def report(module: dict[str, Any]) -> str:
    worst = max(steps for steps, _ in module["worst"].values())
    lines = [
        f"Betterleaks {BETTERLEAKS['tag']}: {len(module['rules'])} rules converted, "
        f"{len(module['skipped'])} skipped, {len(module['dropped'])} dropped for ReDoS.",
        f"Worst kept match attempt: {worst} character tests (limit {MAX_ATTEMPT_WORK}).",
        "",
        "Skipped:",
        *(f"  {k}: {v}" for k, v in module["skipped"].items()),
        "",
        "Dropped for ReDoS:",
        *(f"  {k}: {v}" for k, v in module["dropped"].items()),
        "",
        "Notes:",
        *(f"  {k}: {note}" for k, notes in module["notes"].items() for note in notes),
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", type=Path, help="a local copy of the pinned rules file")
    args = parser.parse_args()
    if args.source:
        data = args.source.read_bytes()
    else:
        with urllib.request.urlopen(SOURCE_URL.format(tag=BETTERLEAKS["tag"])) as response:
            data = response.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != BETTERLEAKS["sha256"]:
        sys.exit(f"Betterleaks rules checksum is {actual}, expected {BETTERLEAKS['sha256']}.")
    module = build(data.decode("utf-8"))
    OUTPUT.write_bytes(render(module).encode("utf-8"))
    WORST_CASES.write_bytes(
        (json.dumps(module["worst"], indent=0, ensure_ascii=True) + "\n").encode("utf-8")
    )
    print(report(module))


if __name__ == "__main__":
    main()
