"""The part of a result's message the user must know, in English and in Spanish.

A sentence is shown unless it only repeats the status. So a new message from a
handler is seen without any change here. Without a Spanish text it stays in English.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from orchestrator_core.built import already_gone

_FAILED = {"failed", "not_supported", "needs_approval"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")

# Sentences that say no more than the status, or that are meant for the planner.
_REPEATS = re.compile(
    r"(?:(?:the|this|a|vm|topic|subscription|sink|snapshot|cloud run service|service account|ttl policy|dataflow job|dataproc batch)\b"
    r"[^,;]*|it) already (?:exists|enabled|running)\b[^,;]*"
    r"|(?:created|deleted) logging sink|cloud run service (?:created|updated|deleted)|created in \S+|database deleted"
    r"|vm '[^']*' (?:created in zone .*|deleted|\w+ requested in zone .*)|snapshot '[^']*' created from disk .*"
    r"|granted \S+ to \S+|environment variables updated|ttl policy enabled|documents written|export finished|message published"
    r"|.* (?:launched|submitted|cancel requested)|dry run: .*"
    r"|this sink writes to a log bucket in the same project.*|offer an iam step .*|this action does not grant iam",
    re.I,
)

# What a check compares, from services/*.py.
_CHECKED = {
    "its address range": "su rango de direcciones", "its allowed address list": "su lista de direcciones permitidas",
    "its chart": "su paquete", "its column list": "sus columnas", "its comparison": "su comparación",
    "its container": "su contenedor", "its count of conditions": "su número de condiciones",
    "its database version": "su versión de base de datos", "its dependency bucket": "su depósito de dependencias",
    "its destination": "su destino", "its direction": "su dirección", "its disk": "su disco", "its disk image": "su imagen de disco", "its machine tag list": "sus etiquetas de máquina",
    "its list of other sources": "su lista de otros orígenes", "its files": "sus archivos",
    "its filter": "su filtro", "its highest machine count": "su máximo de máquinas", "its kind": "su tipo",
    "its location": "su ubicación", "its lowest machine count": "su mínimo de máquinas",
    "its machine size": "su tamaño de máquina", "its machine tag": "su etiqueta de máquina", "its mode": "su modo",
    "its module": "su módulo", "its network": "su red", "its number": "su número", "its open port list": "sus puertos abiertos",
    "its package list": "sus paquetes", "its public address": "su dirección pública", "its script": "su script",
    "its serving image": "su imagen", "its settings": "sus ajustes", "its sign-in type": "su forma de entrar",
    "its size": "su tamaño", "its state": "su estado", "its subnet mode": "su tipo de red", "its topic": "su tema",
    "its update channel": "su canal de actualizaciones", "its version": "su versión", "its wait": "su espera",
    "how messages leave": "cómo salen los mensajes", "the wait before it deletes": "la espera antes de borrar",
    "what it does": "lo que hace", "what it watches": "lo que vigila",
}
_VALUES = {
    "on": "activado", "off": "desactivado", "nothing": "nada", "no wait": "sin espera", "every machine": "todas las máquinas",
    "not Autopilot, so you manage its machines": "sin Autopilot, así que tú manejas sus máquinas",
    "your app pulls them": "tu app los recoge", "allows": "permite", "blocks": "bloquea",
}


def _names(text: str) -> str:
    return ", ".join(_CHECKED.get(name, name) for name in text.split(", "))


def _value(text: str) -> str:
    return _VALUES.get(text, text.replace("anyone on the internet", "cualquiera en internet").replace("any address", "cualquier dirección")
                       .replace("a range of internet addresses", "un rango de direcciones de internet"))


def _different(match: re.Match) -> str:
    return "Ya existe, pero es distinto: " + "; ".join(map(_spanish, match["what"].split("; "))) + "."


def _checked(match: re.Match) -> str:
    return f"{_CHECKED[match['name']]} es {_value(match['now'])}, el plan dice {_value(match['plan'])}"


_Say = str | Callable[[re.Match], str]
_SPANISH: list[tuple[re.Pattern, _Say]] = [
    (re.compile(pattern, re.S), said)
    for pattern, said in (
        (r"[Aa]lready there, but different: (?P<what>.*?)\.?", _different),
        (rf"(?P<name>{'|'.join(map(re.escape, _CHECKED))}) is (?P<now>.*), the plan says (?P<plan>.*)", _checked),
        (r"I could not check: (.*)\.", lambda m: f"No pude comprobar: {_names(m[1])}."),
        # Inside "already there, but different".
        (r"(.*) can reach this server", lambda m: f"{_value(m[1])} puede llegar a este servidor"),
        (r"the server lets in (.*), the plan says only (.*)", lambda m: f"el servidor deja entrar a {_value(m[1])}, el plan dice solo {m[2]}"),
        (r"this user can sign in from (.*), the plan says (.*)", lambda m: f"este usuario puede entrar desde {_value(m[1])}, el plan dice {_value(m[2])}"),
        (r"(.*) can open it, the plan says only people you allow", lambda m: f"{_value(m[1])} puede abrirlo, el plan dice solo quien tú permitas"),
        (r"the file in the bucket is not the same as yours", "el archivo del depósito no es igual al tuyo"),
        (r"it has other rules that this would remove: (.*)", lambda m: f"tiene otras reglas que esto quitaría: {m[1]}"),
        (r"a batch with this name ended as (.*)", lambda m: f"un trabajo con este nombre terminó como {m[1]}"),
        (r"its settings are not the ones in the plan", "sus ajustes no son los del plan"),
        (r"this (?:account|sink|alert) is turned off", "está desactivado"),
        (r"it does not show: (.*)", lambda m: f"no muestra: {m[1]}"),
        (r"it is cut off from its topic", "está separada de su tema"),
        (r"it already serves (.*)", lambda m: f"ya sirve {m[1]}"),
        (r"it runs (.*), the plan says (.*)", lambda m: f"ahí está {m[1]}, el plan dice {m[2]}"),
        # What to do about it.
        (r"To replace it, ask me to replace that image on this service\.", "Para cambiarla, pídeme cambiar esa imagen en este servicio."),
        (r"Or use another name\.", "O usa otro nombre."),
        (r"This service is already there, and I could not read what runs on it\.", "Este servicio ya está ahí, y no pude leer qué imagen tiene."),
        (r"Check it in Cloud Run, or use another name\.", "Revísalo en Cloud Run, o usa otro nombre."),
        (r"Nothing was changed\.", "No se cambió nada."),
        (r"Use another name, or ask for it as it is now\.", "Usa otro nombre, o pídelo como está ahora."),
        (r"Use another user name, or ask for it as it is now\.", "Usa otro nombre de usuario, o pídelo como está ahora."),
        (r"Use a new name for this run\.", "Usa un nombre nuevo para esta vez."),
        (r"Use a new name to run it again\.", "Usa un nombre nuevo para ejecutarlo otra vez."),
        (r"Use another (?:model|endpoint) name\.", "Usa otro nombre."),
        (r"Use another release name, or remove the old release first\.", "Usa otro nombre, o quita antes la instalación vieja."),
        (r"Use a new tag to build again\.", "Usa una etiqueta nueva para crearla otra vez."),
        (r"Upload it under another name, or delete the old one first\.", "Súbelo con otro nombre, o borra antes el viejo."),
        (r"Remove that on its Connections page in Cloud SQL, or use another name\.", "Quítalo en su página Conexiones de Cloud SQL, o usa otro nombre."),
        (r"Remove the others on its Connections page in Cloud SQL, then ask me again\.", "Quita las otras en su página Conexiones de Cloud SQL y pídemelo otra vez."),
        (r"Remove them on the bucket's Lifecycle page and ask again, or use another bucket\.", "Quítalas en la página Ciclo de vida del depósito y pídelo otra vez, o usa otro depósito."),
        (r"Close it on its Security page in Cloud Run and ask again, use another name, or ask for a public one\.", "Ciérralo en su página Seguridad de Cloud Run y pídelo otra vez, usa otro nombre, o pide uno público."),
        (r"Turn it on in (.*), or use another name\.", lambda m: f"Actívalo en {m[1]}, o usa otro nombre."),
        (r"Turn it off on the database's Time-to-live page first, or ask for no wait\.", "Desactívala antes en la página Tiempo de vida de la base, o pide que no haya espera."),
        (r"The server was made, but its password was not set\.", "El servidor se creó, pero su contraseña no se guardó."),
        (r"Remove it and try again, or set the password in Google Cloud\.", "Quítalo y prueba otra vez, o pon la contraseña en Google Cloud."),
        (r"The server was not made\.", "El servidor no se creó."),
        (r"Setting the password needs a Google login that isn't working here\.", "Para poner la contraseña hace falta un inicio de sesión de Google que aquí no funciona."),
        (r"Run `gcloud auth application-default login`, then try again\.", "Ejecuta `gcloud auth application-default login` y prueba otra vez."),
        # What the user must know about a piece that is fine.
        (r"I could not check if it matches the plan\.", "No pude comprobar si coincide con el plan."),
        (r"I could not check if it is the same as yours\.", "No pude comprobar si es igual al tuyo."),
        (r"I could not check if it was made from your files\.", "No pude comprobar si se hizo con tus archivos."),
        (r"I could not check if it uses the same (?:template and settings|model and files)\.", "No pude comprobar si usa lo mismo."),
        (r"I could not check if it is still the live one\.", "No pude comprobar si sigue siendo la activa."),
        (r"An image with this tag already exists, so nothing was built\.", "Ya existe una imagen con esta etiqueta, así que no se creó nada."),
        (r"A batch prediction job with this name already exists, so nothing new was started\.", "Ya existe un trabajo con este nombre, así que no se empezó nada nuevo."),
        (r"No new job was started\.", "No se empezó ningún trabajo nuevo."),
        (r"It was not run again\.", "No se ejecutó otra vez."),
        (r"No new copy was made\.", "No se hizo una copia nueva."),
        (r"Snapshot '(.*)' already exists, taken (.*)\.", lambda m: f"La copia '{m[1]}' existe desde {m[2]}."),
        (r"It is the same file\.", "Es el mismo archivo."),
        (r"Upload skipped\.", "No se subió nada."),
        (r"Public access is not blocked on it\.", "No tiene bloqueado el acceso público."),
        (r"Your new password was not saved\.", "Tu contraseña nueva no se guardó."),
        (r"This secret was already there, and it keeps its old value\.", "Este secreto ya estaba ahí y conserva su valor anterior."),
        (r"The old one still works\.", "La anterior sigue sirviendo."),
        (r"Ask me to add a new version to change it\.", "Pídeme agregar una versión nueva para cambiarlo."),
        (r"It has a public address\.", "Tiene una dirección pública."),
        (r"It has a public address\. Connect with: (.*)", lambda m: f"Tiene una dirección pública. Conéctate con: {m[1]}"),
        (r"It has no public address\.", "No tiene dirección pública."),
        (r"Connect with: (.*)", lambda m: f"Conéctate con: {m[1]}"),
        (r"That needs port 22 open to (\S+), which the default network already allows\.", lambda m: f"Eso necesita el puerto 22 abierto a {m[1]}, y la red predeterminada ya lo permite."),
        (r"It can't reach the internet by itself\.", "No puede salir a internet por sí sola."),
        (r"It is turned off\.", "Está apagada."),
        (r"It keeps any access it already had\.", "Conserva el acceso que ya tenía."),
        (r"It keeps settings it already had: (.*)\.", lambda m: f"Conserva ajustes que ya tenía: {m[1]}."),
        (r"This user can sign in from (.*?)(, as long as it can reach the server)?\.", lambda m: f"Este usuario puede entrar desde {_value(m[1])}{', si llega al servidor' if m[2] else ''}."),
        (r"Only (.*) can (?:already )?reach this server(?: from the internet)?\.", lambda m: f"Solo {m[1]} puede llegar a este servidor desde internet."),
        (r"Asked Google to delete (?:the database|Dataproc cluster '.*')\.", "Se pidió a Google que lo borre."),
        (r"This is not finished yet( and can take a few minutes)?\.", lambda m: f"Todavía no ha terminado{' y puede tardar unos minutos' if m[1] else ''}."),
        (r"The sink writer identity (.*) needs access to write to (.*)\.", lambda m: f"La cuenta {m[1]} necesita permiso para escribir en {m[2]}."),
        (r"Logs will not export until that grant exists\.", "Los registros no se envían hasta que tenga ese permiso."),
        (r"[Bb]ucket objects are already publicly readable", "Cualquiera en internet ya puede leer sus archivos."),
        (r"(?:documents written; )?[Rr]eplaced what was in: (.*)", lambda m: f"Se reemplazó lo que había en: {m[1]}"),
        (r"Replaced the old rule: (.*)", lambda m: f"Se reemplazó la regla anterior: {m[1]}"),
        (r"[Ll]ifecycle rules already match", "Sus reglas ya eran estas."),
        (r"[Dd]ocuments already present", "Esos registros ya estaban."),
        # Asking where a database user signs in from.
        (r"Where should this user sign in from\?", "¿Desde dónde debe entrar este usuario?"),
        (r"This is a MySQL server, and it needs to know\.", "Es un servidor MySQL y necesita saberlo."),
        (r"I could not check if this server needs to know\.", "No pude comprobar si este servidor necesita saberlo."),
        (r'Tell me one address, or say "any address"\.', "Dime una dirección, o di «cualquier dirección»."),
        (r"This server has no public address, so an address on the internet can't reach it\.", "Este servidor no tiene dirección pública, así que no se puede llegar a él desde internet."),
        (r"I can't turn a public address on\.", "No puedo activar una dirección pública."),
        (r"Do that on its Connections page in Cloud SQL, then ask me again\.", "Hazlo en su página Conexiones de Cloud SQL y pídemelo otra vez."),
        (r"The gcloud tool here is too old to set a wait before records are deleted\.", "La herramienta gcloud de aquí es muy antigua para fijar una espera antes de borrar."),
        (r"Update it with: (.*)\.", lambda m: f"Actualízala con: {m[1]}."),
        (r"Or ask for no wait\.", "O pide que no haya espera."),
        (r"The password box was empty, so this was not run\.", "No se escribió nada en la casilla, así que esto no se ejecutó."),
        (r"Open the local page to type the password\.", "Abre la página local para escribir la contraseña."),
        (r"This was not run\.", "Esto no se ejecutó."),
        (r"blocked by dependency .*", "No se empezó, porque falló una pieza que necesita."),
    )
]


def _spanish(sentence: str) -> str:
    for pattern, said in _SPANISH:
        if match := pattern.fullmatch(sentence):
            return said if isinstance(said, str) else said(match)
    return sentence


def in_words(message: str, language: str = "en") -> str:
    """The whole message, in the user's language when we have the words."""
    text = " ".join(str(message or "").split())
    if language == "es":
        text = " ".join(_spanish(s) for s in _SENTENCE.split(text))
    return text[:1].upper() + text[1:]


def note(item: Mapping[str, Any], language: str = "en") -> str:
    """What to show next to this result, or "" when its status says it all."""
    message = " ".join(str(item.get("message") or "").split())
    if not message or already_gone(item):
        return ""
    if str(item.get("status") or "") not in _FAILED:
        message = " ".join(s for s in _SENTENCE.split(message) if not _REPEATS.fullmatch(s.rstrip(".")))
    return in_words(message, language)
