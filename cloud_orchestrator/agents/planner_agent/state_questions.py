"""Spot a question about what is there now, or about who can get in.

Only worker results can answer the first kind, and nothing here can answer the
second. So the planner answers both with fixed lines, never with model text.
"""

from __future__ import annotations

import re

STATE, ACCESS = "state", "access"

# How, why and when things happen is a general question.
_GENERAL = re.compile(
    r"\b(?:how|why|when|c[oó]mo|por qu[eé]|cu[aá]ndo|what does|what is an?|qu[eé] es una?|free tier|free trial|google cloud|"
    r"capa gratis|plan gratis)\b",
    re.I,
)
_CLAUSE = re.compile(r"(?:[^.?!;,\n]|[.?!;](?!\s|$))+[.?!;,\n]?")

_SUBJECT = (
    r"(?:it|that|this|(?:there\s+)?anything|everything|all|they|these|those|we|you|things|(?:my|our|your|the)(?:\s+[\w-]+){1,4}?|[\w]+(?:-[\w]+)+)"
)
_SOON = r"(?:\s+(?:all|now|already|still|yet|really|actually|fully|just|even|being|been|get|got|gotten|set))*"
_IS_NOW = (
    r"(?:ready|done|finished|complete|completed|live|online|up|running|working|deployed|built|created|made|there|deleted|removed|"
    r"gone|active|successful|saved|launched|published|in place|set|(?:on|off)(?=\s*$))(?!\s+(?:up\s+)?(?:with|for)\b)"
)
_DID = (
    r"(?:exists?|work|worked|finish|finished|complete|completed|succeed|succeeded|fail|failed|build|built|make|made|create|"
    r"created|deploy|deployed|delete|deleted|remove|removed|launch|launched|start|started|run|set up|go through)(?!\s+(?:with|for)\b)"
)
_STATE_EN = (
    rf"(?:is|are|was|were|isn't|aren't|wasn't)\s+{_SUBJECT}{_SOON}\s+{_IS_NOW}\b",
    rf"(?:if|whether)\s+{_SUBJECT}(?:'s|'re|\s+(?:is|are|was|were)){_SOON}\s+{_IS_NOW}\b",
    rf"(?:does|do|did|didn't|doesn't|has|have|haven't|hasn't)\s+{_SUBJECT}{_SOON}\s+{_DID}\b",
    rf"(?:if|whether)\s+{_SUBJECT}{_SOON}\s+{_DID}\b",
    rf"what(?:'ve|\s+(?:did|have|has))\s+(?:you|we|i){_SOON}\s+{_DID}\b",
    rf"what\s+(?:you|we|i)(?:'ve|\s+have)?{_SOON}\s+(?:built|made|created|deployed|deleted|removed)\b",
    r"what\s+do\s+(?:i|we)\s+have(?:\s+(?:now|so far|already|running|there))*\s*$",
    rf"what(?:'s|\s+is|\s+was|\s+has been|\s+got){_SOON}\s+(?:running|live|built|created|made|there|deployed|deleted|removed|done)\b",
    r"(?:do|did)\s+(?:i|we)\s+(?:still\s+|already\s+)?have\s+(?:an?|any|the|my)\b(?!.*\bto\b)",
    r"what\s+[\w ]{2,30}\s+do\s+(?:i|we)\s+have\s*$",
    r"where(?:'s|\s+is|\s+are)\s+(?:it|my|the)\b",
    r"(?:what's\s+|what is\s+)?(?:the\s+)?(?:current\s+)?status\b",
    r"any (?:progress|updates?|news)\s*$",
    r"(?:list|show)\s+(?:all\s+)?(?:my|the)\s+(?:resources|pieces)\b",
)
_HECHO = (
    r"(?:list[oa]s?|hech[oa]s?|cread[oa]s?|terminad[oa]s?|construid[oa]s?|funcionando|corriendo|activ[oa]s?|en l[ií]nea|ah[ií]|"
    r"all[ií]|arriba|publicad[oa]s?|borrad[oa]s?|eliminad[oa]s?|disponibles?)"
)
_HIZO = (
    r"(?:cre[oó]|construy[oó]|hizo|termin[oó]|borr[oó]|elimin[oó]|public[oó]|cre(?:ó|aron)|construyeron|hicieron|terminaron|"
    r"borraron|(?:ha|han)\s+(?:creado|construido|hecho|terminado|borrado|eliminado|publicado))"
)
_HICISTE = r"(?:creaste|construiste|hiciste|terminaste|borraste|eliminaste|publicaste|(?:has|hemos|han)\s+(?:creado|construido|hecho|terminado|borrado|eliminado))"
_STATE_ES = (
    r"(?:ya\s+(?:est[aá]n?|qued[oó]|termin[oó]|funciona)|funcion[oó]|est[aá]\s+ya)(?!\w)\W*$",
    rf"(?:(?:ya|lo|la|los|las|se)\s+)*{_HICISTE}(?!\w)",
    rf"qu[eé]\s+(?:me\s+)?{_HICISTE}(?!\w)",
    r"qu[eé]\s+(?:tengo|tenemos|hay)(?:\s+(?:ahora|ya|cread[oa]|hech[oa]|construid[oa]|funcionando|hasta ahora))*\s*$",
    r"d[oó]nde\s+est[aá]n?(?!\w)",
    r"(?:el\s+)?estado\s*$",
)
# A statement in Spanish has the same words, so these count only in a question.
_ASKED_STATE_ES = (
    rf"\b(?:est[aá]n?|estaban?|sigue[n]?|qued[oó])\b(?:\s+[\w-]+){{0,4}}?\s+{_HECHO}(?!\w)",
    r"\bexisten?(?:\s+(?:ya|todav[ií]a|a[uú]n))?\s*(?:$|(?:mi|mis|el|la|los|las|eso|ese|esa|[\w]+(?:-[\w]+)+)(?!\w))",
    r"\b(?:tengo|tenemos)\s+(?:ya\s+)?(?:alg[uú]n|alguna|una?)\b",
    rf"\bse\s+(?:me\s+)?{_HIZO}(?!\w)",
)
_GET_IN = r"(?:see|open|read|view|access|use|edit|change|delete|reach|get (?:in|into|to)|look at|download)"
_PEOPLE = r"(?:any(?:one|body)|every(?:one|body)|some(?:one|body)|people|others|other people|strangers|the public|only i|just me|\S+@\S+|my\s+\w+)"
_ENTRAR = r"(?:ver(?:lo|la|los|las)?|abrir(?:lo|la)?|leer(?:lo|la)?|entrar|usar(?:lo|la)?|acceder|borrar(?:lo|la)?|editar(?:lo|la)?|cambiar(?:lo|la)?)"
_GENTE = r"(?:cualquiera|alguien|todos|todo el mundo|la gente|otros|otras personas|\S+@\S+)"
_ACCESS_EN = (
    r"who(?:'s|\s+(?:all\s+)?(?:has|have|had|got|gets|is|are))\b.*\b(?:access|allowed|permissions?)\b",
    rf"who(?:\s+else)?\s+(?:can|could|is able to|may)\s+{_GET_IN}\b",
    rf"(?:is|are)\s+{_SUBJECT}{_SOON}\s+(?:public|private|shared|visible|exposed|open to|secure|locked)\b",
    rf"(?:can|could)\s+{_PEOPLE}\s+{_GET_IN}\b",
    r"(?:does|do|did)\b(?!.*\bneed\b).*\bhave\s+(?:any\s+)?access\b",
)
_ACCESS_ES = (
    rf"(?:a\s+)?qui[eé]n(?:es)?\s+(?:m[aá]s\s+)?(?:tienen?\s+(?:acceso|permisos?)|pueden?\s+{_ENTRAR})(?!\w)",
)
_ASKED_ACCESS_ES = (
    r"\b(?:es|son|est[aá]n?)\s+(?:p[uú]blic[oa]s?|privad[oa]s?|compartid[oa]s?|visibles?)(?!\w)",
    rf"\bpueden?\s+{_GENTE}\s+{_ENTRAR}(?!\w)|\b{_GENTE}\s+pueden?\s+{_ENTRAR}(?!\w)",
    r"\btienen?\b.*\bacceso\b",
)
# The question has to start the sentence. "Give me a page to see if it is working" asks for a page.
_LEAD = (
    r"^\W*(?:(?:so|and|ok|okay|hey|hi|also|but|then|now|please|can you|could you|do you know|tell me|show me|check|"
    r"y|pero|oye|entonces|dime|sabes|puedes decirme)\s+)*"
)


def _any(patterns: tuple[str, ...], lead: str = _LEAD) -> re.Pattern:
    return re.compile(rf"{lead}(?:{'|'.join(patterns)})", re.I)


_READ = (  # What it asks about, is it Spanish, must it be a question, the words.
    (ACCESS, False, False, _any(_ACCESS_EN)),
    (ACCESS, True, False, _any(_ACCESS_ES)),
    (ACCESS, True, True, _any(_ASKED_ACCESS_ES, "")),
    (STATE, False, False, _any(_STATE_EN)),
    (STATE, True, False, _any(_STATE_ES)),
    (STATE, True, True, _any(_ASKED_STATE_ES, "")),
)
_ASKING = re.compile(r"¿|\?|\b(?:dime|sabes|puedes decirme) si\b", re.I)


def asked_about(text: str) -> tuple[str, bool]:
    """STATE, ACCESS or "", and True when it was asked in Spanish. Each part of the message is read by itself."""
    found = ("", False)
    for clause in _CLAUSE.findall((text or "").replace("’", "'")):
        if _GENERAL.search(clause):
            continue
        asking, words = bool(_ASKING.search(clause)), clause.rstrip("?!.,; \n")
        for about, spanish, must_ask, pattern in _READ:
            if (asking or not must_ask) and pattern.search(words):
                if about == ACCESS:
                    return about, spanish
                found = found if found[0] else (about, spanish)
                break
    return found
