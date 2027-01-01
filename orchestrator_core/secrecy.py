"""The one place that decides what a secret is, and hides it. It never keeps one.

- `is_secret_name` judges a setting's name, `clean` hides secrets in any data or text.
- `hide_typed` throws away the secrets in a chat message. Nothing can bring them back.
  A real password enters through a box on the plan instead: see secret_box.py.
- `show` is the stricter form for a plan on screen: when it is not sure, it returns None.
"""

from __future__ import annotations

import base64
import html
import json
import re
import sys
import unicodedata
from bisect import bisect_right
from itertools import groupby
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote

from orchestrator_core import google_code, naming
from orchestrator_core.ordinary_words import WORDS
from orchestrator_core.registry import get, secret_fields

HIDDEN = "***"
GOOGLE_KEY = "{{google_key}}"  # Stands where a Google key was. The key itself is not kept.

# --- Names ------------------------------------------------------------------

_WORDS = {"pass", "pwd", "jwt", "bearer", "authorization", "cookie", "clave", "passwords", "credentials"}
_ENDINGS = (
    "password", "passwd", "passphrase", "passcode", "secret", "token", "credential", "contrasena", "contrasenas",
    "apikey", "secretkey", "accesskey", "privatekey", "pwd", "dbpass", "userpass", "adminpass", "rootpass",
)
# "ordering_key" and the like point at data. Any other "..._key" is taken for a secret.
_DATA_KEYS = {
    "ordering", "partition", "primary", "foreign", "sort", "public", "cluster", "clustering", "object", "row", "kms",
    "shift", "cache", "index", "dedup", "idempotency", "group", "unique", "composite", "lookup", "event", "message",
    "label", "tag", "field", "column", "map", "routing", "shard", "crypto", "attribute", "env",
}
_KEY_OWNERS = {"api", "access", "secret", "private", "auth", "encryption", "signing", "client"}
# "secret_id" and "password_policy" describe a secret without holding it.
_ABOUT = {
    "id", "ids", "name", "names", "file", "path", "length", "policy", "count", "type", "url", "uri", "version",
    "ttl", "expiry", "field", "column", "label", "ref", "required", "enabled", "manager", "status", "limit",
}
_HOLDS = {"value", "data", "text", "string", "plain", "hash", "base", "b", "old", "new", "current", "prod", "dev", "test"}
_VERBS = {"create", "delete", "add", "list", "rotate"}


def _name_words(name: str) -> list[str]:
    name = str(name).replace("\\u00f1", "n")
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    plain = "".join(c for c in unicodedata.normalize("NFKD", spaced) if not unicodedata.combining(c))
    return re.findall(r"[a-z]+", plain.lower())


def is_secret_name(name: Any, *, sure: bool = False) -> bool:
    """True when a setting with this name holds a secret. `sure` leaves out names that only mention one."""
    if str(name) == "value":
        return True
    words = _name_words(name)
    if not words or words[-1] in _ABOUT or words[0] in _VERBS or "secret_manager." in str(name):
        return False
    if words[-1] in {"key", "keys"} and len(words) > 1:
        owner = words[-2]
        return owner in _KEY_OWNERS or (words[-1] == "key" and owner not in _DATA_KEYS)
    found = [i for i, w in enumerate(words) if w in _WORDS or w.endswith(_ENDINGS)]
    if not found:
        return False
    return not sure or found[-1] == len(words) - 1 or words[-1] in _HOLDS


# --- Text -------------------------------------------------------------------

_GOOGLE = re.compile(
    r"(?<![A-Za-z0-9])(?:AIza[\w-]{16,}|AQ\.[\w-]{10,}|ya29\.[\w.-]{6,}|4/0A[\w-]{10,}|1//0[\w-]{10,})"
)
_SHAPES = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\Z)"
    r"|(?<![A-Za-z0-9])(?:"
    r"gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{8,}|xapp-[\w-]{8,}|"
    r"(?:AKIA|ASIA)[0-9A-Z]{12,}|(?:sk|rk|pk)_(?:live|test)_\w{8,}|sk-[\w-]{16,}|SG\.[\w-]{8,}\.[\w-]{8,}|"
    r"npm_\w{20,}|GOCSPX-[\w-]{8,}|eyJ[\w-]{5,}\.[\w-]{5,}(?:\.[\w-]*)?)"
    r"|(?<=hooks\.slack\.com/services/)[\w/]+"
    r"|(?<![\w/+=.-])(?=[A-Za-z0-9/+]*[a-z])(?=[A-Za-z0-9/+]*[A-Z])(?=[A-Za-z0-9/+]*[0-9])[A-Za-z0-9/+]{40}(?![\w/+=.-])",
    re.S,
)
# Looked for in the text without its spaces, in case a paste broke the key up or stuck it to a word.
_GLUED = re.compile(r"AIza[A-Za-z0-9_-]{31,}|ya29\.[A-Za-z0-9_-]{30,}")
_WHOLE_KEY = 35  # A Google key is not shorter than this.
_URL_LOGIN = re.compile(r"\b[a-z][a-z0-9+.-]{0,20}://(?P<user>[^\s/:@\"'`]*):(?P<v>[^\s\"'`<>]+)@(?=[\w\[{*-])", re.I)
_URL_USER = re.compile(r"\b[a-z][a-z0-9+.-]{0,20}://(?P<v>[^\s/:@\"'`]{12,})@(?=[\w\[])", re.I)
_URL_QUERY = re.compile(r"[?&](?P<id>[\w.-]+)=(?P<v>[^&\s#\"'`]+)")
_BEARER = re.compile(r"\bbearer\s+(?P<v>[^\s\"'`,;]+)", re.I)
_AUTH_HEADER = re.compile(r"\bauthorization\W{1,4}(?:basic|digest|token)\s+(?P<v>[^\s\"'`,;]+)", re.I)

_MYSQL = re.compile(r"\b(?:mysql|mariadb)\w*\b[^\n]{0,200}?\s-p(?P<v>\S+)", re.I)

_LOGIN_PAIR = re.compile(r"(?<![\w.+'-])[\w.+'-]+@[\w-]+(?:\.[\w-]+)+[:|](?P<v>[^\s/]\S*)")  # sam@example.com:value

_VALUE = r"""(?:"(?P<dq>(?:[^"\\]|\\.)*)"|'(?P<sq>[^'\n]*)'|`(?P<bq>[^`\n]*)`|“(?P<cq>[^”\n]*)”|(?P<raw>\S+))"""
_PASS = r"(?:pass[ -]?words?|pass[ -]?phrase|pass[ -]?code|passwd|pwd|contrase[ñn]as?)"
_NOUN = (
    rf"(?:{_PASS}|pass|pin|secret|token|credentials?|log[ -]?in|clave|"
    r"(?:api|access|secret|private|auth|client|signing|encryption|admin|account)[ -](?:key|secret|token|login))"
)
_WHOSE = r"(?:\s+(?:for|of|to|on|in|from)(?:\s+[\w.'-]+){1,5}?)?"
_IS = r"(?:is|es|are|was|will be|should be|must be|equals)"
_IDENTIFIER = re.compile(
    rf"(?<![\w.-])-{{0,2}}(?P<id>[^\W\d](?:[\w.\-]|\\u00f1){{1,60}})\\?[\"'`]?[ \t]*(?P<sep>=>|:|=)[ \t]*\n?[ \t]*{_VALUE}"
)
_FLAG = re.compile(rf"(?<![\w.-])--?(?P<id>[a-z][\w-]+)[ \t]+{_VALUE}", re.I)
_CHANGED = re.compile(rf"\b(?:set|change|reset|make)\b[^.\n]{{0,60}}?\b{_NOUN}{_WHOSE}\s+to\s+{_VALUE}", re.I)
_BARE_KEY = re.compile(rf"\bkey(?:\s+is|\s*[:=])\s*{_VALUE}", re.I)
_SAID = re.compile(
    rf"(?<![\w-]){_NOUN}(?![\w-])(?:\s+(?:value|(?:i|we)\s+\w+(?:\s+to\s+\w+)?))?{_WHOSE}"
    rf"\s*(?:(?P<sep>[:=]+>?|->|→)|['’]s\b|\s(?P<verb>{_IS})(?:\s*[:=])?)\s*{_VALUE}", re.I
)
_NEXT_TO = re.compile(
    rf"(?<![\w-])(?P<noun>{_NOUN})(?![\w-])(?:\s+(?:to|of|as|with|value)){{0,2}}[\s(–—-]+{_VALUE}", re.I
)
_BEFORE = re.compile(
    rf"(?<!\S)(?P<raw>\S+)\s+(?:is|as)(?:\s+(?:my|the|our|a))?(?:\s+\w+){{0,2}}?\s+{_NOUN}"
    r"(?=\W*(?:$|[.,;!?\n])|\s+(?:and|for|please|in|on|to|of)\b)",
    re.I,
)
_BLOCK = re.compile(
    r"(?m)^[ \t]*(?:- )?[\"']?(?P<id>[\w.-]+)[\"']?[ \t]*:[ \t]*(?:[|>][-+\d]*[ \t]*\n(?P<v>(?:[ \t]+\S.*(?:\n|\Z)|[ \t]*\n)+)"
    r"|\n(?P<items>(?:[ \t]*-[ \t]+.*(?:\n|\Z))+))"
)
# A password that is an ordinary word: "photos is my password", "password: my photos 22".
_WHOLE = r"(?=\s*(?:$|[.,;!\n]))"
_ORDINARY_VALUE = tuple(re.compile(p, re.I) for p in (
    rf"(?:^|[.!?;\n][^\S\n]*)(?P<v>\w[\w-]*)\s+is\s+(?:my|the|our)\s+{_PASS}{_WHOLE}",
    rf"\b(?:make|use)\s+(?P<v>[\w-]+)\s+(?:the|my|as the|as my)\s+{_PASS}{_WHOLE}",
    rf"\b{_PASS}\s*[:=—–-]+\s*(?P<v>\w+(?:[ \t]+\w+){{0,3}}[ \t]+\d\w*){_WHOLE}",
    rf"\b{_PASS}\s+[—–-]+\s*(?P<v>\w+)(?=\s*$)",
    rf"\b{_PASS}\s+[“\"'‘](?P<v>[^”\"'’\n]+)[”\"'’]",
))
_YAML_LINE = re.compile(r"(?m)^[ \t]*(?:- )?[\"']?(?P<id>[\w.-]+)[\"']?:[ \t]+(?P<v>[^\s#|>].*?)[ \t]*(?:[ \t]#.*)?$")

_SMALL = set(
    "a an the not no none null nil empty true false stored saved kept called named required needed necessary missing "
    "wrong right incorrect safe hidden secret private public secure secured in on at for from to of by with and or my "
    "your our his her their its it it's this that what which where who how when if so too very still also always never "
    "only just already important ready done set working broken slow weak strong enough long short here there below above "
    "same different lost gone expired optional unknown ignored being going about used exposed leaked visible encrypted "
    "managed generated created changed reset rotated something anything somewhere up down out i you we they he she one "
    "sent changed like as but than then because be been have has don't can can't will won't must should".split()
)
_STOP = _SMALL | set(
    "please thanks thank create make build add put use store save keep give let delete remove show want need plus region "
    "project prefix name bucket database topic vm server site app website cloud "
    "yes yep yeah ok okay sure cancel stop help skip random later why nope idea question photos files list".split()
)
_MIXED = re.compile(r"(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[^\s/.@:=]+")
_STRIP = "\"'`“”‘’([{<"


def _bare(raw: str) -> str:
    """A word without the punctuation of the sentence around it."""
    if raw.startswith(GOOGLE_KEY):
        return GOOGLE_KEY
    text = raw.lstrip(_STRIP)
    while text:
        last = text[-1]
        pair = {")": "(", "]": "[", "}": "{", ">": "<", '"': '"', "'": "'", "`": "`", "”": "“", "’": "‘"}.get(last)
        if last in ".,;:?" or (pair is not None and pair not in text[:-1]):
            text = text[:-1]
        else:
            break
    return text


def _is_masked(value: str) -> bool:
    return value in ("", HIDDEN, GOOGLE_KEY)


def looks_secret(value: str) -> bool:
    """A word that is not an ordinary word, a name, a place, an address or a small number."""
    if len(value) < 4 or _is_masked(value) or "://" in value:
        return False
    if re.fullmatch(r"\d+", value):
        return True
    ordinary = (
        r"[^\W\d_]+(?:[-_./'’][^\W\d_]+)*|[\d.,:%x]+\w{0,2}|[a-z]+-[a-z]+\d{1,2}(?:-[a-z])?|"
        r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+"
    )
    if not re.fullmatch(ordinary, value):
        return True
    return bool(re.fullmatch(r"[^\W\d_]*[a-z][A-Z][^\W\d_]*", value))  # DummyPass


def _joined(text: str) -> str:
    """Without spaces, line breaks and characters that can't be seen."""
    return "".join(c for c in text or "" if not c.isspace() and unicodedata.category(c) != "Cf")


def holds_key(text: str, own: Iterable[str] = ()) -> bool:
    """True when the text has something shaped like a key in it, or one of `own`, also when a paste broke it up."""
    joined = _joined(text)
    mine = ("".join((value or "").split()) for value in own)
    return bool(_GOOGLE.search(text or "") or _SHAPES.search(text or "") or _GLUED.search(joined) or any(len(v) >= 8 and v in joined for v in mine))


def _is_name(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+", value)) or "/" in value


def _raw_span(match: re.Match, whole: str) -> tuple[int, int] | None:
    """Where the value is, for the part of _VALUE that matched."""
    for group in ("dq", "sq", "bq", "cq"):
        if match.groupdict().get(group) is not None:
            return match.span(group)
    raw, start = match.group("raw"), match.start("raw")
    if whole.lstrip()[:1] in {"{", "["}:
        raw = re.split(r"\\[nrt\"]", raw)[0] or raw  # JSON with text inside text.
    if cut := re.match(r"([^,;]+)[,;][\w\"']+[=:]", raw):
        raw = cut.group(1)
    if raw.endswith(":") and "://" not in raw:
        return None  # The next label, not a value.
    value = _bare(raw)
    begin = start + raw.find(value)
    return (begin, begin + len(value)) if value else None


def _phrase_end(text: str, start: int, end: int) -> int:
    """The end of a pass phrase such as `correct horse battery staple`, or `end`."""
    line = re.match(r"[^\n.,;!?]*", text[start:]).group(0)
    words = line.split()
    if len(words) > 1 and all(re.fullmatch(r"[a-z]+", w) and w not in _STOP for w in words):
        return start + len(line.rstrip())
    return end


def _spans(text: str, asked: str = "", typed: bool = False) -> list[tuple[int, int, bool]]:
    """(start, end, is a Google key) of every secret, in order and without overlap."""
    if len(text) < 3:
        return []
    found: list[tuple[int, int, bool]] = [(*m.span(), True) for m in _GOOGLE.finditer(text)]

    def add(start: int, end: int) -> None:
        if start < end and not _is_masked(text[start:end]):
            found.append((start, end, False))

    for m in _SHAPES.finditer(text):
        add(*m.span())
    exact: list[tuple[int, int]] = []
    for m in _URL_LOGIN.finditer(text):
        value = m["v"]
        if not re.match(r"\d{1,5}/", value):  # host:8080/path@x
            exact.append(m.span())
            add(*m.span("v"))
    for m in _URL_USER.finditer(text):
        if looks_secret(m["v"]):
            add(*m.span("v"))
    for m in _URL_QUERY.finditer(text):
        exact.append(m.span())
        if is_secret_name(m["id"]) or m["id"].lower() in {"key", "sig", "signature"}:
            add(*m.span("v"))
    for m in _BEARER.finditer(text):
        value = _bare(m["v"])
        if value.lower() not in _SMALL | {"token", "tokens", "auth", "authentication", "authorization", "header", "scheme"}:
            add(m.start("v"), m.start("v") + len(value))
    for m in _AUTH_HEADER.finditer(text):
        add(*m.span("v"))
    for m in _BLOCK.finditer(text):
        if is_secret_name(m["id"], sure=True) and m["id"].lower() != "value":
            start, end = m.span("v" if m["v"] else "items")
            block = text[start:end]
            add(start + len(block) - len(block.lstrip()), start + len(block.rstrip()))
    if len(re.findall(r"(?m)^[ \t]*(?:- )?[\w.\"'-]+:(?:[ \t]|$)", text)) > 1:
        for m in _YAML_LINE.finditer(text):
            if is_secret_name(m["id"], sure=True) and m["id"].lower() != "value" and m["v"][0] not in "\"'{[":
                add(*m.span("v"))

    def in_url(at: int) -> bool:
        return any(start <= at < end for start, end in exact)

    for m in _IDENTIFIER.finditer(text):
        name = m["id"]
        if name.lower() == "value" or in_url(m.start("id")) or not is_secret_name(name, sure=m["sep"] == ":"):
            continue
        if span := _raw_span(m, text):
            _add_said(text, span, m, add, colon=True)
    for m in _FLAG.finditer(text):
        if is_secret_name(m["id"]) and not (m["raw"] or "").startswith("-") and (span := _raw_span(m, text)):
            add(*span)
    for m in _CHANGED.finditer(text):
        if (span := _raw_span(m, text)) and text[slice(*span)].lower() not in _STOP:
            _add_said(text, span, m, add, colon=False)
    for m in _BARE_KEY.finditer(text):
        if (span := _raw_span(m, text)) and looks_secret(value := text[slice(*span)]) and not _is_name(value):
            add(*span)
    for m in _SAID.finditer(text):
        if not in_url(m.start()) and (span := _raw_span(m, text)):
            _add_said(text, span, m, add, colon=bool(m["sep"]))
    for m in _NEXT_TO.finditer(text):
        if in_url(m.start()) or not (span := _raw_span(m, text)):
            continue
        value, noun = text[slice(*span)], m["noun"].lower()
        password = bool(re.fullmatch(_PASS, noun))
        strong = looks_secret(value) and (password or not (_is_name(value) or value.isdigit() or len(value) < 6))
        if strong or (password and m["raw"] is None and value.lower() not in _STOP and " " not in value.strip()):
            add(*span)
    for m in _BEFORE.finditer(text):
        if (span := _raw_span(m, text)) and looks_secret(value := text[slice(*span)]) and not _is_name(value):
            add(*span)
    if typed:
        for m in (m for pattern in _ORDINARY_VALUE for m in pattern.finditer(text)):
            if m["v"].lower() not in _SMALL:
                add(*m.span("v"))
        for m in (*_MYSQL.finditer(text), *_LOGIN_PAIR.finditer(text)):
            add(*m.span("v"))
    if typed and re.search(rf"\b{_NOUN}\b", text, re.I):
        for m in re.finditer(r"\S+", text):
            value = _bare(m.group(0))
            if len(value) >= 8 and _MIXED.fullmatch(value):  # "login: sam / DummyPass-1"
                add(m.start() + m.group(0).find(value), m.start() + m.group(0).find(value) + len(value))
    if asked:
        _add_answer(text, add, only=asked == "only")
    return _merge(found)


def _add_said(text: str, span: tuple[int, int], m: re.Match, add: Any, *, colon: bool) -> None:
    start, end = span
    if m["raw"] is None:
        add(start, end)
        return
    word = text[start:end].lower()
    if word in _SMALL:
        # "password: not shown here" is a sentence. "password: secret" is a password.
        alone = not re.match(r"[ \t]*[^\s.,;!?)}\]\"'`|]", text[end:])
        if colon and alone:
            add(start, end)
        return
    if not colon and re.fullmatch(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+", word):
        return  # "the admin login is sam@example.com"
    add(start, _phrase_end(text, start, end))


def _add_answer(text: str, add: Any, *, only: bool) -> None:
    """The reply to a question about a password often has no label at all."""
    words = [(m.start(), m.group(0)) for m in re.finditer(r"\S+", text)]
    plain = [_bare(w) for _, w in words]
    if only and len(words) == 1 and plain[0].lower() not in _STOP:
        # The whole word: here a full stop at the end may be part of it.
        add(words[0][0], words[0][0] + len(words[0][1]))
        return
    if only and (m := re.fullmatch(r"\s*(?:it'?s|it is|use)\s+(?P<raw>\S+)\s*", text, re.I)):
        if _bare(m["raw"]).lower() not in _STOP:
            add(m.start("raw"), m.start("raw") + len(m["raw"]))
        return
    if only and len(words) > 2 and all(re.fullmatch(r"[a-z]+", w) and w not in _STOP for w in plain):
        add(words[0][0], len(text.rstrip()))
        return
    for (start, word), value in zip(words, plain):
        if looks_secret(value) and not _is_name(value):
            begin = start + word.find(value)
            add(begin, begin + len(value))


def _merge(found: list[tuple[int, int, bool]]) -> list[tuple[int, int, bool]]:
    out: list[tuple[int, int, bool]] = []
    for start, end, google in sorted(found):
        if out and start < out[-1][1]:
            out[-1] = (out[-1][0], max(end, out[-1][1]), google or out[-1][2])
        else:
            out.append((start, end, google))
    return out


def _swap(text: str, spans: Iterable[tuple[int, int, bool]], new: Any) -> str:
    out, at = [], 0
    for start, end, google in spans:
        out += [text[at:start], new(text[start:end], google)]
        at = end
    return "".join([*out, text[at:]])


# --- Hiding -----------------------------------------------------------------


# One letter as it can be written: escaped, for a URL, HTML, JSON, Python, or plain. Each start fits one branch only,
# so reading a text takes time that grows with its length and with nothing else.
_SLASH = r"(?:\\|%(?:25)*5c)"
_WRITTEN = re.compile(
    rf"{_SLASH}+(?:x(?P<byte>[0-9a-f]{{2}})|u(?P<unicode>[0-9a-f]{{4}})|)|%(?:25)*(?P<url>[0-9a-f]{{2}})"
    r"|&(?:amp;)*(?:\#(?:x0*(?P<hex>[0-9a-f]{1,6})|0*(?P<number>\d{1,7}))|(?P<name>quot|apos|amp|lt|gt));|(?P<plain>.)",
    re.I | re.S,
)
_HTML = {"quot": '"', "apos": "'", "amp": "&", "lt": "<", "gt": ">"}
_SIGNS = {"\\": "", "'": "", '"': "", "+": " ", "\n": "n", "\r": "r", "\t": "t"}  # A new line can be written as \n.
_SMALL_LETTERS = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_ONE_BASE64 = str.maketrans("-_", "+/")


def _fold(letter: str) -> str:
    return _SIGNS[letter] if letter in _SIGNS else letter.upper().lower()


def _read_letters(text: str) -> list[tuple[str, int, int]]:
    """(letter, start, end) of each letter, however it is written. Slashes and quotes are "", because every
    way of writing adds or drops some."""
    found: list[tuple[str, int, int]] = []
    coded: list[tuple[int, int, int]] = []  # Bytes in a row. Together they can be one letter.

    def decode() -> None:
        at = 0
        for letter in bytes(byte for byte, _, _ in coded).decode("utf-8", "surrogateescape"):
            size = len(letter.encode("utf-8", "surrogateescape"))
            found.append((_fold(letter), coded[at][1], coded[at + size - 1][2]))
            at += size
        coded.clear()

    for m in _WRITTEN.finditer(text):
        if byte := m["byte"] or m["url"]:
            coded.append((int(byte, 16), *m.span()))
            continue
        if coded:
            decode()
        number = int(m["unicode"] or m["hex"] or "0", 16) or int(m["number"] or 0)
        letter = m["plain"] or _HTML.get((m["name"] or "").lower()) or (chr(number) if 0 < number <= sys.maxunicode else "")
        found.append((_fold(letter) if letter else "", *m.span()))
    decode()
    return found


def _places(text: str, part: str) -> Iterable[int]:
    at = text.find(part) if part else -1
    while at >= 0:
        yield at
        at = text.find(part, at + 1)


def _forms(secret: str) -> set[str]:
    """The whole secret in the usual ways of writing, and those written once more as JSON or for a URL."""
    raw = secret.encode("utf-8", "surrogatepass")
    once = {
        secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1], repr(secret)[1:-1], repr(raw)[2:-1],
        quote(raw, safe=""), quote(raw, safe="!'()*"), quote(raw), html.escape(secret), raw.hex(),
        secret.replace("'", "'\"'\"'"),
    }
    return once | {json.dumps(form)[1:-1] for form in once} | {quote(form, safe="", errors="surrogatepass") for form in once}


def _written(letters: list[tuple[str, int, int]], secret: str, mine: list[str]) -> Iterable[tuple[int, int]]:
    """Where the secret, with the letters `mine`, stands in a text that was read with _read_letters.
    No way of writing is shorter than the secret itself."""
    wanted = "".join(mine)
    if not wanted:  # Only slashes and quotes, so any run of them that is long enough.
        for is_sign, run in groupby(letters, key=lambda read: not read[0]):
            run = list(run)
            if is_sign and run[-1][2] - run[0][1] >= len(secret):
                yield run[0][1], run[-1][2]
        return
    owner = [i for i, (letter, _, _) in enumerate(letters) for _ in letter]
    for at in _places("".join(letter for letter, _, _ in letters), wanted):
        first, last = owner[at], owner[at + len(wanted) - 1]
        while not mine[0] and first and not letters[first - 1][0]:
            first -= 1  # It starts with a slash or a quote.
        while not mine[-1] and last + 1 < len(letters) and not letters[last + 1][0]:
            last += 1
        start, end = letters[first][1], letters[last][2]
        if end - start >= len(secret):
            yield start, end


def _in_base64(text: str, secret: str) -> Iterable[tuple[int, int]]:
    """The whole run of base64 that the secret is in, also when it is a part of what was encoded."""
    raw = secret.encode("utf-8", "surrogatepass")
    runs = [m.span() for m in re.finditer(r"[A-Za-z0-9+/]+={0,2}", text)]
    for before in range(3):
        coded = base64.b64encode(bytes(before) + raw).decode()
        sure = coded[(0, 2, 3)[before]: (before + len(raw)) * 8 // 6]  # The ends depend on what is next to it.
        for at in _places(text, sure):
            yield runs[bisect_right(runs, (at, len(text))) - 1]


def _hide_known(text: str, known: Iterable[str]) -> str:
    """Plain string work, so its time grows with the text. One clever pattern could be made to run for ever."""
    secrets = sorted({k for k in known if k and not _is_masked(k)}, key=len, reverse=True)
    if long := [s for s in secrets if 6 <= len(s) <= len(text)]:
        small, base64_text, letters = text.translate(_SMALL_LETTERS), text.translate(_ONE_BASE64), _read_letters(text)
        spans: set[tuple[int, int]] = set()
        for secret in long:
            for form in _forms(secret):
                spans.update((at, at + len(form)) for at in _places(small, form.translate(_SMALL_LETTERS)))
            spans.update(_in_base64(base64_text, secret))
            # A password such as "a%41" can be read as it stands, or as "aA".
            for mine in ([_fold(letter) for letter in secret], [letter for letter, _, _ in _read_letters(secret)]):
                spans.update(_written(letters, secret, mine))
        text = _swap(text, _merge([(*span, False) for span in spans]), lambda _value, _google: HIDDEN)
    for secret in (s for s in secrets if len(s) < 6):  # A short one may also be a piece of an ordinary word.
        for form in {secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1], repr(secret)[1:-1], quote(secret, safe="", errors="surrogatepass")}:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(form)}(?![A-Za-z0-9])", lambda _m: HIDDEN, text)
    return text


def clean(obj: Any, known: Iterable[str] = ()) -> Any:
    """A copy with every secret, and every string in `known`, replaced by ***."""
    known = tuple(known)
    if isinstance(obj, Mapping):
        about_secret = any(is_secret_name(obj.get(k) or "", sure=True) for k in ("name", "key") if isinstance(obj.get(k), str))
        out = {}
        for key, value in obj.items():
            secret = is_secret_name(key) or (about_secret and str(key) in {"val", "content", "default", "stringValue"})
            keep = value is None or isinstance(value, bool) or value in ("", [], {})
            if secret and not keep and not (isinstance(value, str) and _is_masked(value)):
                out[key] = HIDDEN
            else:
                out[key] = value if keep else clean(value, known)
        return out
    if isinstance(obj, (list, tuple)):
        items, hide_next = [], False
        for item in obj:
            items.append(HIDDEN if hide_next and isinstance(item, str) else clean(item, known))
            # ["--password", "x"]
            hide_next = isinstance(item, str) and bool(re.fullmatch(r"--?[\w-]+", item)) and is_secret_name(item)
        return type(obj)(items)
    if isinstance(obj, str):
        text = _swap(obj, _spans(obj), lambda _value, _google: HIDDEN)
        text = _hide_known(text, known)
        return obj if text == obj else text
    if hasattr(obj, "get_secret_value"):
        return HIDDEN
    return obj


def for_people(obj: Any, known: Iterable[str] = ()) -> Any:
    """`clean`, with *** where a Google key was too. For the chat, the page and the terminal."""
    return _no_marks(clean(obj, known))


def _no_marks(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {k: _no_marks(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_no_marks(v) for v in obj)
    return obj.replace(GOOGLE_KEY, HIDDEN) if isinstance(obj, str) else obj


def collect(obj: Any) -> tuple[str, ...]:
    """The secrets inside nested data, longest first, to hide them elsewhere."""
    found: list[str] = []

    def walk(value: Any, secret: bool) -> None:
        if hasattr(value, "get_secret_value"):
            value, secret = value.get_secret_value(), True
        if isinstance(value, Mapping):
            for key, inner in value.items():
                walk(inner, secret or is_secret_name(key))
        elif isinstance(value, (list, tuple)):
            for inner in value:
                walk(inner, secret)
        elif isinstance(value, str):
            if secret:
                found.append(value)
            for start, end, _google in _spans(value):
                if looks_secret(value[start:end]):
                    found.append(value[start:end])

    walk(obj, False)
    return tuple(sorted({v for v in found if not _is_masked(v)}, key=len, reverse=True))


_MENTION = re.compile(
    r"(?<![\w-])(?:pass(?:word|wd|phrase|code)s?|pwd|secret|token|credentials?|contraseñas?|clave|api[ _-]?key)(?![\w-])",
    re.I,
)
_BLOB = re.compile(r"(?<![\w-])(?=[\w+-]*[a-z])(?=[\w+-]*[A-Z])(?=[\w+-]*\d)[\w+-]{24,}")


def show(value: Any) -> Any:
    """What may be shown of a setting's value, or None when that is not sure."""
    if isinstance(value, Mapping):
        out = {}
        for key, inner in for_people(value).items():
            seen = show(inner)
            out[key] = HIDDEN if seen is None else seen
        return out
    if isinstance(value, (list, tuple)):
        return [HIDDEN if (seen := show(v)) is None else seen for v in for_people(value)]
    if not isinstance(value, str):
        return clean(value)
    text = for_people(value)
    if _BLOB.search(text):
        return None
    if ("\n" in value and ":" in value) or value.lstrip()[:1] in {"{", "["}:
        return text if _structure_is_clean(value, text) else None
    if re.search(r"\s", value.strip()) and _MENTION.search(value) and HIDDEN not in text:
        return None
    return text


def _structure_is_clean(value: str, text: str) -> bool:
    """YAML or JSON: read it, and check that no secret in it is left in `text`."""
    import yaml

    try:
        data = yaml.safe_load(value)
    except (yaml.YAMLError, ValueError):
        data = None
    if not isinstance(data, (dict, list)):
        return not _MENTION.search(value)
    if any(_MENTION.search(line.partition("#")[2]) for line in value.splitlines()):
        return False

    left: list[str] = []

    def walk(item: Any, secret: bool) -> None:
        if isinstance(item, Mapping):
            for key, inner in item.items():
                walk(inner, secret or is_secret_name(key))
        elif isinstance(item, list):
            for inner in item:
                walk(inner, secret)
        elif secret and item is not None and not isinstance(item, bool):
            left.extend(w for w in str(item).split() if not _is_masked(w))

    walk(data, False)
    return not any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text) for word in left)


# --- What people type -------------------------------------------------------

# A message that mentions a password is read word by word: only ordinary words and names stay.
_PASSWORD = re.compile(
    r"(?<![\w-])(?:pass[ _-]?(?:words?|phrases?|codes?|wds?|keys?)|pass\s+w\w{1,4}|passw|psswd|paswd|pwords?|pas(?=\s*[:=])|"
    r"p/?wd?s?|p\.\s?w\.?|pswd|psw|pins?|p a s s ?w o r d|(?:access|security|secret|door|entry) codes?|"
    r"creds?|credentials?|contrasenas?|claves?)(?![\w-])"
    # "Pass" is also a verb.
    r"|(?<!boarding )(?<!hall )(?<!bus )(?<!to )(?<!can )(?<!will )(?<!and )(?<![\w-])pass(?![\w-])"
    r"(?!\s+(?:the|an?|it|this|that|these|them|on|along|me|my|your|our|all|each|every|any|data|messages?|values?|through|by|to|over|back|between|from|in|into)\b)"
    r"(?!\s+\w+['’]s\b)"
)
# These are also the names of pages and pieces. Only a word that stands where a value stands is hidden.
_LOGIN_OR_KEY = re.compile(
    r"(?<![\w-])(?:(?:log|sign)(?:s|ged|ging|ed|ing)?[ -]?(?:in|on)(?:s|to)?|user ?names?|(?:api[ _-]?)?keys?|secrets?|tokens?)(?![\w-])"
)
_NEAR = ("password", "passphrase", "passcode")
_NOT_NEAR = re.compile(r"passports?|postcodes?|paraphrases?d?|passages?|passengers?|passable")
_CALLED = re.compile(r"(?:called|named)")
_ITSELF = re.compile(r"(?:pass\w*|p/?wd?|pword|pin|contrasenas?|claves?)(?:'s)?")  # "My password is called ..." is not a name.
_EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
_REGION = re.compile(
    r"(?:us|europe|asia|australia|northamerica|southamerica|me|africa)-"
    r"(?:north|south|central|east|west|northeast|northwest|southeast|southwest)\d{1,2}(?:-[a-f])?"
)
_PLAIN_VALUE = re.compile(r"s?\d{1,2}|\d{1,3}(?:gb|mb|tb)|(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?|[\W_]*")
_DOMAIN = re.compile(r"@(?:[a-z0-9-]+\.)+[a-z]{2,}")  # "their @uni.edu email"
_EDGES = _STRIP + "\"'`”’»)]}>.,;:!?…*«"


def _folded(text: str) -> str:
    """Lower case, without accents, wide letters or characters that can't be seen."""
    plain = unicodedata.normalize("NFKD", text)
    return "".join(c for c in plain if not unicodedata.combining(c) and unicodedata.category(c) != "Cf").lower()


def _apart(word: str, target: str, most: int = 2) -> bool:
    """True when at most `most` letters are wrong, missing, extra or swapped with their neighbour."""
    if abs(len(word) - len(target)) > most or len(set(target) - set(word)) > most:
        return False
    older: list[int] = []
    last = list(range(len(target) + 1))
    for i, letter in enumerate(word, 1):
        row = [i]
        for j, wanted in enumerate(target, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (letter != wanted))
            if i > 1 and j > 1 and letter == target[j - 2] and word[i - 2] == wanted:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        older, last = last, row
    return last[-1] <= most


def _is_near(word: str) -> bool:
    """A misspelled "password"."""
    if not 6 <= len(word) <= 13 or word in WORDS:
        return False
    word = word.translate(str.maketrans("@4$50", "aasso"))  # p@ssw0rd
    if _NOT_NEAR.fullmatch(word):
        return False
    return any(_apart(word, target) for target in _NEAR)


def _mentions_password(text: str) -> bool:
    folded = _folded(text)
    if _PASSWORD.search(folded) or any(map(_is_near, set(re.findall(r"[\w@$]+", folded)))):
        return True
    return any(is_secret_name(name, sure=True) and _folded(name) not in _LONE for name in set(re.findall(r"[^\W\d]\w{2,60}", text)))


_LONE = {"secret", "token", "tokens", "secrets", "pass", "clave", "value"}  # Judged by the patterns above.


def talks_of_a_password(text: str) -> bool:
    """True when a message mentions a password, PIN, login or key, also misspelled."""
    return bool(_LOGIN_OR_KEY.search(_folded(text))) or _mentions_password(text)


def known_names(state: Mapping[str, Any]) -> set[str]:
    """Names this chat already shows: the project, its pieces and who gets access."""
    plans = [plan for key in ("planned_plan", "current_plan") if isinstance(plan := state.get(key), Mapping)]
    names = [google_code.default_project(), naming.env_prefix(), *(plan.get("project") for plan in plans)]
    for step in (step for plan in plans for step in plan.get("steps") or []):
        params = step.get("params") or {}
        names += [v for k, v in params.items() if naming.is_name_param(str(step.get("action")), k)]
        names.append(str(params.get("member") or "").partition(":")[2])
    names += [piece.get("resource") for piece in state.get("created_resources") or [] if isinstance(piece, Mapping)]
    return {name.lower() for name in names if isinstance(name, str) and name}


def _is_ordinary(word: str, names: Iterable[str]) -> bool:
    folded = re.sub(r"['’]s?$", "", _folded(word)).replace("’", "'")
    return bool(
        _is_masked(word) or folded in WORDS or folded in {"passwd", "pwd", "pword"} or word.lower() in names or _EMAIL.fullmatch(word)
        or _REGION.fullmatch(folded) or _PLAIN_VALUE.fullmatch(folded) or get(word)
        or _DOMAIN.fullmatch(folded)
    )


def _hide_chunk(chunk: str, hide: Callable[[str], bool]) -> str:
    """One word with the signs around it. A label such as `password:` stays."""
    core = chunk.strip(_EDGES)
    if not core or GOOGLE_KEY in chunk or not hide(core):
        return chunk
    if label := re.match(r"\W*([^:=]+)(?:=>|[:=])+(?=.)", chunk):
        name = label[1]
        if talks_of_a_password(name) or _EMAIL.fullmatch(name):
            return label[0] + HIDDEN
    if len(parts := re.split(r"[,;/()]+", core)) > 1 and not any(part and hide(part) for part in parts):
        return chunk
    return HIDDEN + chunk[len(chunk.rstrip(".,;:?")):]


# "Delete the secret demo-login": the word after it is a name.
_DROPS = set("delete deleting remove drop destroy".split())
_HANDLES = _DROPS | set("create use open read rotate".split())
_NAMED_KIND = set("secret secrets key keys login logins user users".split())
_KEY_VALUE = {"api", "access", "private", "auth"}  # "Use the API key ...": that is the key itself.
_BETWEEN = set("the a an my our this that new old primary".split())
# A value stands after one of these. "for", "in" and the like start something else.
_LINKS = set("is are be was with using as use make set equals to a".split())
_PUTS = set("make use uses put store save keep".split())
_AFTER_IT = set("is are as should for".split())
_ENDS_IT = set("for in on at from that so because when".split())


class _Word:
    def __init__(self, match: re.Match) -> None:
        self.raw, self.start = match[0], match.start()
        self.core = self.raw.strip(_EDGES)
        self.plain = _folded(self.core).replace("’", "'")
        self.ends = self.raw[-1] in ".!?;" and self.raw not in {"...", "…"}  # The sentence stops here.
        self.sign = self.raw[-1] in ":=" or self.raw in {"->", "→", "=>", "-", "–", "—"}


def _words(text: str) -> list[_Word]:
    return [_Word(m) for m in re.finditer(r"\S+", text)]


def _names_in(words: list[_Word]) -> set[int]:
    """Which words are names: after "called", "the name is", or a verb with a secret, a key, a login or a user."""
    names: set[int] = set()
    begin = 0  # Where this sentence starts.
    for i, word in enumerate(words):
        before = [w.plain for w in words[max(begin, i - 6):i]]
        if word.ends:
            begin = i + 1
        if not before or not word.core or words[i - 1].sign:
            continue
        itself = any(map(_ITSELF.fullmatch, before[-5:]))
        last = before[-1]
        if _CALLED.fullmatch(last):
            named = not any(map(_ITSELF.fullmatch, before[-4:-1]))
        elif last == "is" and before[-2:-1] == ["name"]:
            named = not itself
        elif before[-2:] == ["name", "it"] or ("call" in before[-3:-1] and (last == "it" or before[-2] in _BETWEEN)):
            named = not itself and last in WORDS  # "call the bucket demo-receipts"
        elif last in _NAMED_KIND and not set(before[-2:-1]) & _KEY_VALUE:
            rest = before[:-1]
            while rest and rest[-1] in _BETWEEN:
                rest.pop()
            verb = rest[-1] if rest else ""
            named = verb in _DROPS or _is_name(word.core) or (verb in _HANDLES and (last[:3] == "use" or not looks_secret(word.core)))
        else:
            named = i - 1 in names and word.core[:1].isupper() and word.core.isalpha() and words[i - 1].core[:1].isupper()  # Sweet Crumbs
        if named:
            names.add(i)
    return names


def _where_a_value_stands(words: list[_Word]) -> set[int]:
    """Which words stand where someone writes a password, a login or a key: "the login is ...", "use ... as the key"."""
    joined, starts = "", []
    for word in words:
        starts.append(len(joined))
        joined += word.plain + " "
    about: set[int] = set()
    for pattern in (_PASSWORD, _LOGIN_OR_KEY):
        for m in pattern.finditer(joined):
            about |= set(range(bisect_right(starts, m.start()) - 1, bisect_right(starts, max(m.start(), m.end() - 1))))
    about |= {i for i, w in enumerate(words) if _is_near(w.plain) or (is_secret_name(w.core, sure=True) and w.plain not in _LONE)}
    found: set[int] = set()
    said = is_open = False  # Something was mentioned in this sentence, and a value may follow.
    for i, word in enumerate(words):
        nearby = range(i + 1, min(i + 6, len(words)))
        after = words[i + 1].plain if i + 1 < len(words) and not word.ends else ""
        label = re.match(r"\W*([^:=]+)(?:=>|[:=])+(?=.)", word.raw)
        if label and talks_of_a_password(label[1]):
            found.add(i)
        elif i in about:
            said = is_open = True
        elif word.plain in _LINKS or word.sign:
            is_open = said and (word.plain not in {"to", "a"} or any(w.plain in {"set", "change"} for w in words[max(0, i - 6):i]))
        elif (not word.core and HIDDEN not in word.raw) or word.plain == "and":
            pass
        elif word.plain in _ENDS_IT:
            is_open = False
        else:
            if is_open or (after in _AFTER_IT and any(j in about for j in nearby)):
                found.add(i)
            elif i and words[i - 1].plain in _PUTS and about & set(nearby[:3]):
                found.add(i)  # "make ... the password", "store ... in secret manager"
            elif said and i and words[i - 1].plain in _PUTS and after in {"in", "inside"}:
                found.add(i)  # "make a secret and put ... in it"
            if is_open and (word.plain in WORDS and word.plain not in _STAYS_OPEN):
                is_open = False
        if word.ends:
            is_open = False
            said = said and word.raw[-1] == "?"  # "Can you keep my password? It's ..."
    return found


_STAYS_OPEN = set("needs need going gonna will would should can must shall value my the i we picked".split())


def _hide_words(text: str, hide: Callable[[str], bool], names: set[int]) -> str:
    out, at = [], 0
    for i, word in enumerate(_words(text)):
        out += [text[at:word.start], word.raw if i in names else _hide_chunk(word.raw, hide)]
        at = word.start + len(word.raw)
    return re.sub(r"\*\*\*(?:[ \t]+\*\*\*(?!\w))+", HIDDEN, "".join([*out, text[at:]]))


def asked_for(state: Any) -> str:
    """ "only" when the last question was about a secret, "also" when it was one of several, else ""."""
    if not state or not state.get("needs_clarification"):
        return ""
    questions = [str(q) for q in state.get("clarification_questions") or []]
    about = [
        q for q in questions
        if (_MENTION.search(q) or re.search(r"\blog ?in\b", q, re.I))
        and not re.search(r"\b(?:named?|called)\b", q, re.I)
    ]
    return ("only" if len(questions) == 1 else "also") if about else ""


def _waits_for_a_box(state: Mapping[str, Any]) -> bool:
    plan = state.get("planned_plan") if state.get("waiting_plan") else None
    return isinstance(plan, Mapping) and any(secret_fields(str(step.get("action"))) for step in plan.get("steps") or [])


def hide_typed(text: str, state: Any = None) -> str:
    """The message as everything else may see it. What is hidden here is gone.

    When it mentions a password, only ordinary words, names, addresses and regions stay. When it mentions
    a login, a secret or a key, a word is hidden only where a value stands, or when it looks like one.
    """
    text, state = text or "", state or {}
    asked = asked_for(state)
    words = _words(text)
    names = _names_in(words) if len(words) > 1 else set()
    spans = _spans(text, asked, typed=True)
    if _GLUED.search(_joined(_GOOGLE.sub(lambda m: "," if len(m[0]) >= _WHOLE_KEY else m[0], text))):
        return GOOGLE_KEY  # Broken up by the paste, so nobody can say where it ends.
    plain_names = [
        (words[i].start, words[i].start + len(words[i].raw)) for i in names
        if not (_SHAPES.search(words[i].raw) or _GOOGLE.search(words[i].raw) or "://" in words[i].raw)
    ]
    spans = [s for s in spans if not any(start <= s[0] and s[1] <= end for start, end in plain_names)]
    text = _swap(text, spans, lambda _value, google: GOOGLE_KEY if google else HIDDEN)
    known = known_names(state)
    words = _words(text)
    names = _names_in(words) if len(words) > 1 else set()

    def unusual(word: str) -> bool:
        return not _is_ordinary(word, known)

    if asked == "only" or _mentions_password(text):
        return _hide_words(text, unusual, names)
    if talks_of_a_password(text):
        value = _where_a_value_stands(words)
        keep = names | {
            i for i, w in enumerate(words)
            if (i not in value and (_is_name(w.core) or not any(map(looks_secret, re.split(r"[,;/()]+", w.core)))))
            or (i and words[i - 1].plain == "as" and _is_name(w.core))
        }
        text = _hide_words(text, unusual, keep)
    if _waits_for_a_box(state):
        alone = len(text.split()) == 1
        return _hide_words(text, lambda word: unusual(word) and (alone or looks_secret(word)), names)
    return text


def why_hidden(hidden: str, state: Any = None) -> str:
    """Of a message `hide_typed` has read: "given" when what is hidden was given as a password or a key,
    "word" when it was hidden only to be safe, "" when nothing is."""
    if HIDDEN not in (hidden or ""):
        return ""
    if asked_for(state) == "only":
        return "given"
    words = _words(hidden)
    gone = {i for i, word in enumerate(words) if HIDDEN in word.raw}
    if gone & _where_a_value_stands(words):
        return "given"
    for i in gone:
        before = words[i - 1] if i else None
        if re.search(r"[:=]", words[i].raw) or (before and before.sign) or (before and before.plain == "is" and i - 2 in gone):
            return "given"  # "here: ***", "my *** is ***" with a misspelled word
    if talks_of_a_password(hidden) or _waits_for_a_box(state or {}):
        return "word"
    return "given"  # Hidden without a word about it, so it has the shape of a key.
