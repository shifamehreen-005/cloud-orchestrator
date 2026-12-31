"""The one place that decides what a secret is, hides it, and keeps the real value.

- `is_secret_name` judges a setting's name, `clean` hides secrets in any data or text.
- `take` swaps the secrets in a typed message for placeholders such as {{secret_1}}.
  The real values stay in this process, per session, until `forget`. `fill` puts them
  back just before a command runs. They are never logged and never saved.
- `show` is the stricter form for a plan on screen: when it is not sure, it returns None.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
import unicodedata
from typing import Any, Iterable, Mapping
from urllib.parse import quote

HIDDEN = "***"
GOOGLE_KEY = "{{google_key}}"  # Stands where a Google key was. The key itself is not kept.
PLACEHOLDER = re.compile(r"\{\{\s*(secret_\d+)\s*\}\}")

# --- Names ------------------------------------------------------------------

_WORDS = {"pass", "pwd", "jwt", "bearer", "authorization", "cookie", "clave", "llave", "passwords", "credentials"}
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
    r"|(?<=hooks\.slack\.com/services/)[\w/]+",
    re.S,
)
_URL_LOGIN = re.compile(r"\b[a-z][a-z0-9+.-]{0,20}://(?P<user>[^\s/:@\"'`]*):(?P<v>[^\s\"'`<>]+)@(?=[\w\[{*-])", re.I)
_URL_USER = re.compile(r"\b[a-z][a-z0-9+.-]{0,20}://(?P<v>[^\s/:@\"'`]{12,})@(?=[\w\[])", re.I)
_URL_QUERY = re.compile(r"[?&](?P<id>[\w.-]+)=(?P<v>[^&\s#\"'`]+)")
_BEARER = re.compile(r"\bbearer\s+(?P<v>[^\s\"'`,;]+)", re.I)
_AUTH_HEADER = re.compile(r"\bauthorization\W{1,4}(?:basic|digest|token)\s+(?P<v>[^\s\"'`,;]+)", re.I)

_VALUE = r"""(?:"(?P<dq>(?:[^"\\]|\\.)*)"|'(?P<sq>[^'\n]*)'|`(?P<bq>[^`\n]*)`|“(?P<cq>[^”\n]*)”|(?P<raw>\S+))"""
_PASS = r"(?:pass[ -]?words?|pass[ -]?phrase|pass[ -]?code|passwd|pwd|contrase[ñn]as?)"
_NOUN = (
    rf"(?:{_PASS}|pass|pin|secreto?|token|credentials?|credencial(?:es)?|log[ -]?in|llave|(?<!palabra )clave(?! de orden| primaria)|"
    r"(?:api|access|secret|private|auth|client|signing|encryption|admin|account)[ -](?:key|secret|token|login)|"
    r"clave (?:de )?(?:api|acceso|privada))"
)
_WHOSE = r"(?:\s+(?:for|of|to|on|in|from|de|del|para|en)(?:\s+[\w.'-]+){1,5}?)?"
_IS = r"(?:is|es|are|son|was|will be|should be|must be|debe ser|sea|será|sera|equals)"
_IDENTIFIER = re.compile(
    rf"(?<![\w.-])-{{0,2}}(?P<id>[^\W\d](?:[\w.\-]|\\u00f1){{1,60}})\\?[\"'`]?[ \t]*(?P<sep>=>|:|=)[ \t]*\n?[ \t]*{_VALUE}"
)
_FLAG = re.compile(rf"(?<![\w.-])--?(?P<id>[a-z][\w-]+)[ \t]+{_VALUE}", re.I)
_CHANGED = re.compile(rf"\b(?:set|change|reset|make|cambia|pon)\b[^.\n]{{0,60}}?\b{_NOUN}{_WHOSE}\s+(?:to|a)\s+{_VALUE}", re.I)
_BARE_KEY = re.compile(rf"\bkey(?:\s+is|\s*[:=])\s*{_VALUE}", re.I)
_SAID = re.compile(
    rf"(?<![\w-]){_NOUN}(?![\w-])(?:\s+(?:value|valor|(?:i|we)\s+\w+(?:\s+to\s+\w+)?))?{_WHOSE}"
    rf"\s*(?:(?P<sep>[:=]+>?|->|→)|['’]s\b|\s(?P<verb>{_IS})(?:\s*[:=])?)\s*{_VALUE}", re.I
)
_NEXT_TO = re.compile(
    rf"(?<![\w-])(?P<noun>{_NOUN})(?![\w-])(?:\s+(?:to|of|as|with|a|con|value|valor)){{0,2}}[\s(–—-]+{_VALUE}", re.I
)
_BEFORE = re.compile(
    rf"(?<!\S)(?P<raw>\S+)\s+(?:is|as|es|como)(?:\s+(?:my|the|our|a|mi|la|el|tu))?(?:\s+\w+){{0,2}}?\s+{_NOUN}"
    r"(?=\W*(?:$|[.,;!?\n])|\s+(?:and|y|for|para|please|in|on|to|por|of|de)\b)",
    re.I,
)
_BLOCK = re.compile(
    r"(?m)^[ \t]*(?:- )?[\"']?(?P<id>[\w.-]+)[\"']?[ \t]*:[ \t]*(?:[|>][-+\d]*[ \t]*\n(?P<v>(?:[ \t]+\S.*(?:\n|\Z)|[ \t]*\n)+)"
    r"|\n(?P<items>(?:[ \t]*-[ \t]+.*(?:\n|\Z))+))"
)
_YAML_LINE = re.compile(r"(?m)^[ \t]*(?:- )?[\"']?(?P<id>[\w.-]+)[\"']?:[ \t]+(?P<v>[^\s#|>].*?)[ \t]*(?:[ \t]#.*)?$")

_SMALL = set(
    "a an the not no none null nil empty true false stored saved kept called named required needed necessary missing "
    "wrong right incorrect safe hidden secret private public secure secured in on at for from to of by with and or my "
    "your our his her their its it it's this that what which where who how when if so too very still also always never "
    "only just already important ready done set working broken slow weak strong enough long short here there below above "
    "same different lost gone expired optional unknown ignored being going about used exposed leaked visible encrypted "
    "managed generated created changed reset rotated something anything somewhere up down out i you we they he she one "
    "sent changed like as but than then because be been have has don't can can't will won't must should "
    "el la los las un una mi tu su es está esta en de del para por con que lo y o no guardada segura seguro necesaria "
    "correcta incorrecta oculta obligatoria opcional importante igual guardado mala buena débil fuerte larga corta".split()
)
_STOP = _SMALL | set(
    "please thanks thank create make build add put use store save keep give let delete remove show want need plus region "
    "project prefix name bucket database topic vm server site app website cloud crea haz guarda usa pon quiero necesito "
    "gracias favor proyecto región base datos yes yep yeah ok okay sure sí si cancel stop help skip random later why "
    "vale dale claro nope idea question photos files list".split()
)
_MIXED = re.compile(r"(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[^\s/.@:=]+")
_STRIP = "\"'`“”‘’([{<"


def _bare(raw: str) -> str:
    """A word without the punctuation of the sentence around it."""
    if held := re.match(r"\{\{ ?\w+ ?\}\}", raw):
        return held.group(0)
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
    return value in ("", HIDDEN, GOOGLE_KEY) or bool(PLACEHOLDER.fullmatch(value))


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


def holds_key(text: str, own: Iterable[str] = ()) -> bool:
    """True when the text has something shaped like a key in it, or one of `own`, also when a paste broke it up."""
    joined = "".join((text or "").split())
    mine = ("".join((value or "").split()) for value in own)
    return bool(_GOOGLE.search(text or "") or _SHAPES.search(text or "") or any(len(v) >= 8 and v in joined for v in mine))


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
    if PLACEHOLDER.match(raw):
        return None
    value = _bare(raw)
    begin = start + raw.find(value)
    return (begin, begin + len(value)) if value else None


def _phrase_end(text: str, start: int, end: int) -> int:
    """The end of a pass phrase such as `correct horse battery staple`, or `end`."""
    line = re.match(r"[^\n.,;!?]*", text[start:]).group(0)
    words = line.split()
    if len(words) > 1 and all(re.fullmatch(r"[a-zñáéíóú]+", w) and w not in _STOP for w in words):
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
        if name.lower() == "clave" and text[: m.start("id")].lower().endswith("palabra "):
            continue  # A keyword.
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
    """The reply to "What password should I store?" often has no label at all."""
    words = [(m.start(), m.group(0)) for m in re.finditer(r"\S+", text)]
    plain = [_bare(w) for _, w in words]
    if only and len(words) == 1 and plain[0].lower() not in _STOP:
        # The whole word: here a full stop at the end may be part of it.
        add(words[0][0], words[0][0] + len(words[0][1]))
        return
    if only and (m := re.fullmatch(r"\s*(?:it'?s|it is|es|use|usa)\s+(?P<raw>\S+)\s*", text, re.I)):
        if _bare(m["raw"]).lower() not in _STOP:
            add(m.start("raw"), m.start("raw") + len(m["raw"]))
        return
    if only and len(words) > 2 and all(re.fullmatch(r"[a-zñáéíóú]+", w) and w not in _STOP for w in plain):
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
    for start, end, google in reversed(list(spans)):
        text = text[:start] + new(text[start:end], google) + text[end:]
    return text


# --- Hiding -----------------------------------------------------------------


def _hide_known(text: str, known: Iterable[str]) -> str:
    for secret in sorted({k for k in known if k and not _is_masked(k)}, key=len, reverse=True):
        forms = {secret, json.dumps(secret)[1:-1], json.dumps(secret, ensure_ascii=False)[1:-1], quote(secret, safe="")}
        if len(secret) >= 6:
            forms.add(base64.b64encode(secret.encode()).decode())
        for form in sorted(forms, key=len, reverse=True):
            if len(form) < 6:  # A short one may also be a piece of an ordinary word.
                text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(form)}(?![A-Za-z0-9])", lambda _m: HIDDEN, text)
            else:
                text = text.replace(form, HIDDEN)
    return text


def clean(obj: Any, known: Iterable[str] = ()) -> Any:
    """A copy with every secret, and every string in `known`, replaced by ***. Placeholders stay."""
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
    """`clean`, with *** in place of placeholders too. For the chat, the page and the terminal."""
    if isinstance(obj, Mapping) or isinstance(obj, (list, tuple)) or isinstance(obj, str):
        return _no_placeholders(clean(obj, known))
    return clean(obj, known)


def _no_placeholders(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return {k: _no_placeholders(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(_no_placeholders(v) for v in obj)
    if isinstance(obj, str) and "{{" in obj:
        return PLACEHOLDER.sub(HIDDEN, obj.replace(GOOGLE_KEY, HIDDEN))
    return obj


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
            if secret and not PLACEHOLDER.search(value):
                found.append(value)
            for start, end, _google in _spans(value):
                if looks_secret(value[start:end]):
                    found.append(value[start:end])

    walk(obj, False)
    return tuple(sorted({v for v in found if not _is_masked(v)}, key=len, reverse=True))


_MENTION = re.compile(
    r"(?<![\w-])(?:pass(?:word|wd|phrase|code)s?|pwd|secreto?|token|credentials?|contraseñas?|clave|api[ _-]?key)(?![\w-])",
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


# --- Keeping the real values ------------------------------------------------

_IDLE_SECONDS = 3600


class Gone(Exception):
    """A placeholder has no value any more, so the user must type it again."""


class _Held:
    __slots__ = ("values", "last", "used")

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.last = 0  # Never goes back, so an old placeholder cannot get a new value.
        self.used = time.monotonic()

    def __repr__(self) -> str:
        return f"<{len(self.values)} secrets>"


_held: dict[str, _Held] = {}
_lock = threading.RLock()


def _of(session: str) -> _Held:
    now = time.monotonic()
    for held in _held.values():
        if now - held.used > _IDLE_SECONDS:
            held.values.clear()
    held = _held.setdefault(session, _Held())
    held.used = now
    return held


def asked_for(state: Any) -> str:
    """ "only" when the last question was about a secret, "also" when it was one of several, else ""."""
    if state is None or not state.get("needs_clarification"):
        return ""
    questions = [str(q) for q in state.get("clarification_questions") or []]
    about = [
        q for q in questions
        if (_MENTION.search(q) or re.search(r"\blog ?in\b", q, re.I))
        and not re.search(r"\b(?:named?|called|nombre|llam\w+)\b", q, re.I)
    ]
    return ("only" if len(questions) == 1 else "also") if about else ""


def take(session: str, text: str, *, asked: str = "", seen: str = "") -> str:
    """The message with a placeholder for each secret. A Google key is dropped, not kept.

    `seen` is older text of this session. Its placeholder numbers are not used again.
    """
    spans = _spans(text or "", asked, typed=True)
    if not spans:
        return text
    if any(google for *_, google in spans):
        return _swap(text, spans, lambda _value, google: GOOGLE_KEY if google else HIDDEN)
    with _lock:
        held = _of(session)
        held.last = max([held.last, *(int(p[7:]) for p in PLACEHOLDER.findall(seen))])
        names: dict[str, str] = {value: name for name, value in held.values.items()}
        for start, end, _google in spans:
            value = text[start:end]
            if value not in names:
                held.last += 1
                names[value] = f"secret_{held.last}"
                held.values[names[value]] = value
        return _swap(text, spans, lambda value, _google: "{{" + names[value] + "}}")


def placeholders(obj: Any) -> list[str]:
    """The names of the placeholders in nested data."""
    if isinstance(obj, Mapping):
        return [name for value in obj.values() for name in placeholders(value)]
    if isinstance(obj, (list, tuple)):
        return [name for value in obj for name in placeholders(value)]
    return PLACEHOLDER.findall(obj) if isinstance(obj, str) else []


def gone(session: str, obj: Any) -> list[str]:
    """The placeholders in `obj` that have no value."""
    with _lock:
        values = _of(session).values
        return [name for name in placeholders(obj) if name not in values]


def fill(session: str, obj: Any, key: str = "") -> Any:
    """A copy with the real values. Raises Gone when one is missing."""
    if isinstance(obj, Mapping):
        return {k: fill(session, v, str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(fill(session, v, key) for v in obj)
    if not isinstance(obj, str) or not PLACEHOLDER.search(obj):
        return obj
    if gone(session, obj):
        raise Gone("A password or secret is no longer kept. Type it again.")
    with _lock:
        values = dict(_of(session).values)
    if "yaml" in key.lower():
        # A value alone after its label is quoted, so its own signs do not change the YAML.
        alone = rf"(?m)(?<=: ){PLACEHOLDER.pattern}(?=[ \t]*$)"
        obj = re.sub(alone, lambda m: v if "\n" in (v := values[m[1]]) else json.dumps(v, ensure_ascii=False), obj)
    return PLACEHOLDER.sub(lambda m: values[m[1]], obj)


def put_back(session: str, obj: Any, key: str = "") -> Any:
    """A copy with placeholders where a kept value turns up. The model should never have seen one."""
    if isinstance(obj, Mapping):
        return {k: put_back(session, v, str(k)) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return type(obj)(put_back(session, v, key) for v in obj)
    if not isinstance(obj, str):
        return obj
    with _lock:
        values = dict(_of(session).values)
    for name, value in sorted(values.items(), key=lambda item: -len(item[1])):
        if looks_secret(value) or (obj == value and is_secret_name(key)):
            obj = obj.replace(value, "{{" + name + "}}")
    return obj


def kept(session: str) -> tuple[str, ...]:
    with _lock:
        return tuple(_of(session).values.values())


def forget(session: str, names: Iterable[str] | None = None) -> None:
    """Wipe these values of a session, or all of them."""
    with _lock:
        if session not in _held:
            return
        values = _held[session].values
        for name in list(values) if names is None else list(names):
            values.pop(name, None)


def forget_everything() -> None:
    with _lock:
        for held in _held.values():
            held.values.clear()
