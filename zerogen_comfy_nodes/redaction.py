"""Removes credentials from text the pack saves or shows: the workflow and prompt Save to Library
declares, and error lines. A port of the ZeroGen platform's redactor
(apps/web/src/lib/observability/credential-redaction.ts and credential-rules.ts): its
hand-written shapes, for ZeroGen's keys, PEM blocks, JWTs, Bearer tokens, credentials in URLs
and assignments; then the provider key rules generated from Betterleaks
(`credential_rules.py`); and its test for credential-named fields.

Every pattern is bounded: the generator drops any Betterleaks rule whose single match attempt
can make more than `MAX_ATTEMPT_WORK` character tests, so hostile text can't stall a save.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any
from urllib.parse import unquote

from .credential_rules import GLOBAL_ALLOW, GLOBAL_STOPWORDS, RULES

REMOVED = "[removed by ZeroGen]"
MAX_SCAN_LENGTH = 512 * 1024
"""Text longer than this is removed whole rather than scanned."""

# ---------------------------------------------------------------------- hand-written shapes
_I = re.IGNORECASE | re.ASCII
URL = re.compile(r"\bhttps?://[^\s<>\"'`]+", _I)
AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", re.ASCII)
BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", _I)
COOKIE_HEADER = re.compile(r"\b(?:cookie|set-cookie)\b[\"']?\s*[:=]\s*[^\r\n]*", _I)
AUTHORIZATION_HEADER = re.compile(
    r"\b(?:authorization|proxy-authorization)\b[\"']?\s*[:=]\s*[^\r\n]*", _I
)
X_AMZ_ASSIGNMENT = re.compile(
    r"\bX-Amz-[A-Za-z0-9-]+\b[\"']?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;&}]+)", _I
)
SECRET_ASSIGNMENT = re.compile(
    r"\b(?:api[-_]?key|client[-_]?secret|secret(?:[-_]?key)?|private[-_]?key|token|"
    r"access[-_]?token|refresh[-_]?token|session[-_]?token|access[-_]?key[-_]?id|"
    r"secret[-_]?access[-_]?key|password|signature|credential|aws_access_key_id|"
    r"aws_secret_access_key)\b[\"']?\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;&}]+)",
    _I,
)
SECRET_QUERY_KEYS = {
    "authorization",
    "credential",
    "signature",
    "sig",
    "token",
    "access_token",
    "refresh_token",
    "session_token",
    "api_key",
    "apikey",
    "key-pair-id",
    "policy",
}
PEM_BEGIN = re.compile(r"-----BEGIN ([A-Z0-9][A-Z0-9 -]{0,80}?)-----", _I)
DOTTED_RUN = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
JWT_START = re.compile(r"(?:^|-)eyJ")
# ZeroGen's own keys: public API keys `zg_` and test keys `zg_test_`, and the WorkOS keys behind
# them, `sk_` with the same body, or base64 that begins `a2V5Xz` ("key_"). The base64 rule runs
# first, as base64 may hold `+`, `/` and `=`.
ZEROGEN_KEYS = (
    re.compile(r"\bzg_(?:test_)?[A-Za-z0-9][A-Za-z0-9_]{19,}", re.ASCII),
    re.compile(r"\bsk_(?:(?:test|live)_)?a2V5Xz[A-Za-z0-9+/]{20,}={0,2}", re.ASCII),
    re.compile(r"\bsk_[A-Za-z0-9][A-Za-z0-9_]{39,}", re.ASCII),
)
SECRET_PATTERNS = (
    re.compile(r"postgres(?:ql)?://[^\s\"'<>]+", _I),  # connection strings carry a password
    re.compile(r"\bBearer\s+[\w.~+/-]{20,}={0,2}", _I),
    # OpenAI (sk-, sk-proj-), Anthropic (sk-ant-) and Stripe (sk_live_, rk_live_) secret keys.
    re.compile(r"\b[sr]k[-_][A-Za-z0-9][A-Za-z0-9_-]{18,}", re.ASCII),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b", re.ASCII),  # Google API keys
    re.compile(r"\bwsec_[A-Za-z0-9]{16,}\b", re.ASCII),  # WorkOS webhook secrets
    # fal keys, an ID and a secret; Betterleaks finds them only beside a FAL_KEY name.
    re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}:[0-9a-f]{32}\b", _I),
    re.compile(r"[?&](?:key|api[-_]?key)=[^\s&#\"'<>]+", _I),  # `?key=` query credentials
    re.compile(r"\"(?:key|api[-_]?key)\"\s*:\s*\"[^\"]*\"", _I),  # and their JSON form
)


def _is_secret_query_key(key: str) -> bool:
    lower = key.lower()
    return lower.startswith(("x-amz-", "x-goog-")) or lower in SECRET_QUERY_KEYS


def _strip_url(match: re.Match[str]) -> str:
    """A URL without its user info and credential query parameters."""
    url = match[0]
    trailing = ""
    while url and url[-1] in "),.;!?":
        url, trailing = url[:-1], url[-1] + trailing
    scheme, _, rest = url.partition("://")
    authority_end = min((i for i in (rest.find(c) for c in "/?#") if i >= 0), default=len(rest))
    authority, path = rest[:authority_end], rest[authority_end:]
    if "@" in authority:
        authority = authority.rsplit("@", 1)[1]
    head, hash_sign, fragment = path.partition("#")
    base, question, query = head.partition("?")
    if question:
        pairs = query.split("&")
        kept = [p for p in pairs if not _is_secret_query_key(unquote(p.split("=", 1)[0]))]
        query = "&".join(kept)
        question = "?" if kept else ""
    return f"{scheme}://{authority}{base}{question}{query}{hash_sign}{fragment}{trailing}"


def _redact_pem_blocks(text: str) -> str:
    """Each PEM block, BEGIN through the next END with the same label; with no END, everything
    to the end of the text. Scanned forward once."""
    if "-----begin " not in text.lower():
        return text
    out, cursor = [], 0
    found = PEM_BEGIN.search(text)
    while found:
        end = re.compile(f"-----END {re.escape(found[1])}-----", _I).search(text, found.end())
        out.append(text[cursor : found.start()] + REMOVED)
        if not end:
            return "".join(out)
        cursor = end.end()
        found = PEM_BEGIN.search(text, cursor)
    return "".join(out) + text[cursor:]


def _redact_jwts_in_run(match: re.Match[str]) -> str:
    """A JWT is `eyJ` plus 8 characters, a payload and a signature of 8 or more, at a word
    boundary. Scanned segment by segment, so the cost is linear."""
    segments = match[0].split(".")
    out: list[str] = []
    index = 0
    while index < len(segments):
        header = segments[index]
        start = JWT_START.search(header) if index + 2 < len(segments) else None
        if start:
            begin = start.start() + (1 if header[start.start()] == "-" else 0)
            signature = segments[index + 2]
            end = len(signature.rstrip("-"))
            if len(header) - begin >= 11 and len(segments[index + 1]) >= 8 and end >= 8:
                out.append(header[:begin] + REMOVED + signature[end:])
                index += 3
                continue
        out.append(header)
        index += 1
    return ".".join(out)


def _redact_shapes(text: str) -> str:
    out = _redact_pem_blocks(URL.sub(_strip_url, text))
    out = COOKIE_HEADER.sub(REMOVED, out)
    out = AUTHORIZATION_HEADER.sub(REMOVED, out)
    out = BEARER.sub(f"Bearer {REMOVED}", out)
    out = X_AMZ_ASSIGNMENT.sub(REMOVED, out)
    out = SECRET_ASSIGNMENT.sub(REMOVED, out)
    out = AWS_ACCESS_KEY.sub(REMOVED, out)
    if "eyJ" in out:
        out = DOTTED_RUN.sub(_redact_jwts_in_run, out)
    for pattern in (*ZEROGEN_KEYS, *SECRET_PATTERNS):
        out = pattern.sub(REMOVED, out)
    return out


# ---------------------------------------------------------------------- generated rules
def shannon_entropy(text: str) -> float:
    """Bits per character, as Betterleaks computes it."""
    if not text:
        return 0.0
    return -sum(n / len(text) * math.log2(n / len(text)) for n in Counter(text).values())


def _compile(pattern: tuple[str, str]) -> re.Pattern[str]:
    flags = re.ASCII
    for letter in pattern[1]:
        flags |= {"i": re.I, "m": re.M, "s": re.S}[letter]
    return re.compile(pattern[0], flags)


def _trie(words: list[str]) -> str:
    """A regex matching any of `words`, longest first, branching one character at a time."""
    trie: dict[str, Any] = {}
    for word in words:
        node = trie
        for char in word:
            node = node.setdefault(char, {})
        node[""] = {}

    def emit(node: dict[str, Any]) -> str:
        branches = [re.escape(char) + emit(child) for char, child in sorted(node.items()) if char]
        if not branches:
            return ""
        text = branches[0] if len(branches) == 1 else f"(?:{'|'.join(branches)})"
        if "" not in node:
            return text
        return f"(?:{text})?" if len(branches) == 1 and len(branches[0]) > 1 else f"{text}?"

    return emit(trie)


class _Rule:
    def __init__(self, rule: dict[str, Any]) -> None:
        self.id: str = rule["id"]
        self.keywords: list[str] = rule["keywords"]
        self.regex = _compile(rule["pattern"])
        self.group: int = rule["group"]
        self.entropy: tuple[float, bool] | None = rule.get("entropy")
        self.allow = [_compile(p) for p in rule.get("allow", ())]
        self.allow_match = [_compile(p) for p in rule.get("allow_match", ())]
        self.require = [[_compile(p) for p in group] for group in rule.get("require", ())]
        self.stopwords: list[str] = rule.get("stopwords", [])


class Scanner:
    """The generated rules, each run only on text holding one of its keywords."""

    def __init__(self, rules: list[dict[str, Any]], allow: list[tuple[str, str]], stop: list[str]):
        self.rules = [_Rule(rule) for rule in rules]
        self.by_keyword: dict[str, list[int]] = {}
        for index, rule in enumerate(self.rules):
            for keyword in rule.keywords:
                self.by_keyword.setdefault(keyword, []).append(index)
        self.global_allow = [_compile(p) for p in allow]
        self.global_stopwords = stop
        # One pass finds every keyword: at each position, the longest one starting there, which
        # stands for every keyword inside it.
        self.keywords = re.compile(f"(?=({_trie(list(self.by_keyword))}))")
        self.inside = {k: [w for w in self.by_keyword if w in k] for k in self.by_keyword}

    def _rules_in(self, text: str) -> list[_Rule]:
        found = {
            index
            for keyword in set(self.keywords.findall(text.lower()))
            for inner in self.inside[keyword]
            for index in self.by_keyword[inner]
        }
        return [self.rules[i] for i in sorted(found)]

    def _allowed(self, rule: _Rule, secret: str, match: str) -> bool:
        if rule.entropy is not None:
            threshold, inclusive = rule.entropy
            entropy = shannon_entropy(secret)
            if entropy <= threshold if inclusive else entropy < threshold:
                return True
        if not all(any(p.search(secret) for p in group) for group in rule.require):
            return True
        lower = secret.lower()
        return (
            any(p.search(secret) for p in rule.allow)
            or any(p.search(match) for p in rule.allow_match)
            or any(word in lower for word in rule.stopwords)
            or any(p.search(secret) for p in self.global_allow)
            or any(word in lower for word in self.global_stopwords)
        )

    def find(self, text: str) -> list[tuple[str, int, int]]:
        """Each secret the rules find: rule ID, start and end."""
        findings = []
        for rule in self._rules_in(text):
            position = 0
            while position <= len(text) and (match := rule.regex.search(text, position)):
                group = rule.group if rule.group and match.start(rule.group) >= 0 else 0
                start, end = match.span(group)
                # Resume after the secret rather than the match, so a key that starts in this
                # match's trailing delimiter is still found; starts only move forward.
                position = max(match.start() + 1, end)
                if match[0] and end > start and not self._allowed(rule, text[start:end], match[0]):
                    findings.append((rule.id, start, end))
        return findings

    def redact(self, text: str, key: str | None = None) -> str:
        """The text with each secret replaced. Many rules need the name a value sits under, so a
        value is scanned as `"key":"value"` when its key holds a keyword."""
        lower_key = key.lower() if key else ""
        contextual = bool(lower_key) and self.keywords.search(lower_key) is not None
        prefix = f'"{key}":"' if contextual else ""
        scanned = f'{prefix}{text}"' if contextual else text
        spans = sorted(
            (max(start - len(prefix), 0), min(end - len(prefix), len(text)))
            for _, start, end in self.find(scanned)
        )
        out, cursor = [], 0
        for start, end in spans:
            if end <= start:
                continue
            if start >= cursor:
                out.append(text[cursor:start] + REMOVED)
            cursor = max(cursor, end)
        return "".join(out) + text[cursor:] if out else text


@lru_cache(maxsize=1)
def scanner() -> Scanner:
    """The generated rules, compiled on first use."""
    return Scanner(RULES, GLOBAL_ALLOW, GLOBAL_STOPWORDS)


# ---------------------------------------------------------------------- the redactor
def redact_text(text: str, key: str | None = None) -> str:
    """`text` with every credential the shapes and rules find replaced by `REMOVED`, given the
    name it sits under, if any. Text too long to scan is removed whole."""
    if len(text) > MAX_SCAN_LENGTH:
        return REMOVED
    return scanner().redact(_redact_shapes(text), key)


def redact_value(value: Any, key: str | None = None) -> Any:
    """Every string in a JSON value redacted, keys included, each under the key it sits under;
    a credential-named field's string is blanked."""
    if isinstance(value, str):
        return redact_text(value, key)
    if isinstance(value, list):
        return [redact_value(item, key) for item in value]
    if isinstance(value, dict):
        return {
            (redact_text(name) if isinstance(name, str) else name): (
                ""
                if is_secret_field_name(str(name)) and isinstance(item, str)
                # An array's items sit under the member that holds it.
                else redact_value(item, str(name))
            )
            for name, item in value.items()
        }
    return value


def redact_error(error: object) -> str:
    """An exception's text, redacted, for a node's status line or a log."""
    return redact_text(str(error))


# ---------------------------------------------------------------------- field names
# Field names whose values are credentials whatever they look like, judged by the name's last
# segment (split on separators and camelCase): a credential noun, a qualified key, or a joined
# form. `X-API-Key`, `x_auth_token` and `session_cookie` count; `cookie_count`, `max_tokens` and
# `secret_name` don't.
CREDENTIAL_NOUNS = {
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "signature",
    "cookie",
    "credential",
    "credentials",
    "authorization",
}
KEY_QUALIFIERS = {"api", "access", "private", "secret", "signing"}
JOINED_CREDENTIALS = {
    "apikey",
    "accesskey",
    "privatekey",
    "secretkey",
    "signingkey",
    "accesstoken",
    "authtoken",
    "sessiontoken",
    "refreshtoken",
    "idtoken",
}


def is_secret_field_name(name: str) -> bool:
    """Whether a field's value is a credential by its name alone."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    segments = [s for s in re.split(r"[^a-z0-9]+", spaced.lower()) if s]
    last = segments[-1] if segments else ""
    previous = segments[-2] if len(segments) > 1 else ""
    return (
        last in CREDENTIAL_NOUNS
        or last in JOINED_CREDENTIALS
        or (last == "key" and previous in KEY_QUALIFIERS)
        or (last in ("hash", "digest") and previous in ("password", "passwd"))
    )
