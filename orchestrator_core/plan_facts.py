"""What a step really does, in plain words. The chat and the website both show this.

Every parameter is shown unless it is the step's own name, a place, or on the
HARMLESS list. A new action or parameter is therefore shown without any change here.
"""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any, Iterable, Mapping

from orchestrator_core import naming, secrecy
from orchestrator_core.registry import get, secret_fields

PLACES = frozenset({"location", "region", "location_id", "cloud_run_region", "dest_location"})
HARMLESS = frozenset({"description", "use_partitioned_tables"})
# The step's own name can also be under these keys. It is in the plan's Name column.
_OWN_NAME = frozenset({"display_name", "pipeline", "endpoint"})
# Their values can hold passwords, so only the setting names are shown.
_SETTINGS = frozenset({"env"})
_MAX_VALUE = 300

# Words for a parameter in Spanish. One that is missing is shown with its English name.
_SPANISH = {
    "allow": "Puertos abiertos", "artifact_uri": "Archivos del modelo", "attributes": "Atributos",
    "auto_ack": "Quita los mensajes al leerlos", "batch": "Trabajo", "bucket": "Depósito", "chart": "Paquete",
    "cloud_run_service": "Servicio web", "cluster": "Clúster", "collection": "Colección",
    "collection_ids": "Colecciones", "comparison": "Comparación", "connector": "Conector",
    "container_image_uri": "Imagen", "dashboard_id": "Id de la página", "database": "Base de datos",
    "database_version": "Versión de la base", "dataset": "Conjunto de datos", "deployed_model": "Modelo en línea", "deployment": "App",
    "deps_bucket": "Depósito de dependencias", "dest_id": "Destino", "dest_project": "Proyecto de destino",
    "dest_type": "Tipo de destino", "destination": "Destino", "direction": "Dirección",
    "display_name": "Nombre visible", "documents": "Registros", "duration_seconds": "Duración en segundos",
    "endpoint": "Punto de acceso", "env": "Ajustes que lee tu app", "executor_image_uri": "Imagen ejecutora",
    "expiration_offset": "Espera", "export_format": "Formato", "field": "Campo", "file": "Archivo",
    "firestore_database": "Base de datos", "gcs_uri": "Archivo", "host": "Puede entrar desde", "image": "Imagen", "replaces": "Imagen que cambia",
    "input_uri": "Entrada", "instance": "Máquina o servidor", "job_id": "Id del trabajo", "job_name": "Trabajo",
    "limit": "Límite", "log_filter": "Registros elegidos", "machine_type": "Tamaño de la máquina",
    "main_python_file": "Script", "max_instances": "Máximo de máquinas", "max_workers": "Máximo de máquinas",
    "member": "Quién", "message": "Mensaje", "min_instances": "Mínimo de máquinas", "model": "Modelo",
    "model_display_name": "Modelo", "name": "Nombre", "namespace": "Espacio", "network": "Red",
    "ordering_key": "Clave de orden", "output_uri": "Salida", "parameters": "Parámetros",
    "password": "Contraseña", "pipeline": "Canal", "policy": "Alerta", "prefix": "Carpeta", "python_module": "Módulo",
    "python_package_uris": "Paquetes", "range": "Direcciones", "release": "Versión",
    "release_channel": "Canal de actualizaciones", "replicas": "Copias", "repo_url": "Origen del paquete",
    "repository": "Almacén", "resource": "Recurso", "resource_type": "Tipo de recurso", "role": "Rol",
    "root_password": "Contraseña principal", "rows": "Filas", "schema": "Columnas", "service": "Servicio",
    "serving_container_image_uri": "Imagen que responde", "snapshot": "Copia", "source": "Origen",
    "source_ranges": "Direcciones permitidas", "status": "Estado", "subnet": "Sección", "subscription": "Suscripción", "subnet_mode": "Tipo de red",
    "tag": "Etiqueta", "target": "Etapa", "target_tags": "Máquinas con la etiqueta", "temp_location": "Carpeta temporal",
    "template": "Plantilla", "threshold_value": "Avisa desde", "to_target": "Etapa", "topic": "Tema", "type": "Tipo", "uri": "Archivo",
    "username": "Usuario", "value": "Valor", "values_yaml": "Ajustes", "version": "Versión", "zone": "Zona",
}
_ENGLISH = {
    "allow": "Open ports", "auto_ack": "Removes messages once read", "env": "Settings your app reads",
    "host": "Can sign in from", "machine_type": "Machine size", "range": "Addresses",
    "source_ranges": "Allowed addresses", "threshold_value": "Alert above",
}
_PRIVATE = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "169.254.0.0/16", "fc00::/7", "fe80::/10")
]
_EVERYONE = {"allusers", "allauthenticatedusers"}
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def _t(language: str, english: str, spanish: str) -> str:
    return spanish if language == "es" else english


def facts(action: str, params: Mapping[str, Any] | None, language: str = "en", shown: str = "") -> list[str]:
    """One plain sentence for each thing this step does. `shown` is the name already on screen."""
    return [text for text, _risky in _sentences(action, params, language, shown)]


def risks(action: str, params: Mapping[str, Any] | None, language: str = "en") -> list[str]:
    """The sentences that need their own approval: project roles, access for many, auto-delete, open addresses."""
    return [text for text, risky in _sentences(action, params, language, "") if risky]


def _real_params(action: str, params: Mapping[str, Any] | None) -> dict[str, Any]:
    """The values the worker will use, with the defaults the plan did not mention."""
    given = dict(params or {})
    registered = get(action)
    if registered is None:
        return given
    missing = [name for name in secret_fields(action) if name not in given]
    try:
        real = registered.params.model_validate({**given, **dict.fromkeys(missing, "not typed yet")}).model_dump(by_alias=True)
        return {key: value for key, value in real.items() if key not in missing}
    except ValueError:
        return given


_SECRET_LABELS = {
    "value": ("Password or secret", "Contraseña o secreto"),
    "root_password": ("Main password, at least 8 characters", "Contraseña principal, de al menos 8 caracteres"),
    "password": ("Password, at least 8 characters", "Contraseña, de al menos 8 caracteres"),
}


def secret_label(field: str, language: str = "en") -> str:
    """The name of a password box."""
    known = _SECRET_LABELS.get(field)
    return known[language == "es"] if known else _label(field, language)


def _sentences(action: str, params: Any, language: str, shown: str) -> list[tuple[str, bool]]:
    left = _real_params(action, params)
    out: list[tuple[str, bool]] = [
        (_t(language, "You type its password in a box when you say yes, never in the chat.",
            "Su contraseña se escribe en una casilla al decir que sí, nunca en el chat."), False)
        for _name in secret_fields(action)
    ]

    if action == "storage.set_public_read":
        out.append((_t(language, "Anyone on the internet can open every file in it.",
                       "Cualquiera en internet puede abrir todos sus archivos."), True))
    if action == "compute.create_vm" and not left.get("public"):
        out.append((_t(language, "It has no public address, so it can't download packages from the internet without extra setup (Cloud NAT).",
                       "No tiene dirección pública, así que no puede descargar paquetes de internet sin una configuración extra (Cloud NAT)."), False))
    if action == "cloud_sql.create_user" and left.get("host") == "%":
        left.pop("host")
        out.append((_t(language, "This user can sign in from any address that can reach the server.",
                       "Este usuario puede entrar desde cualquier dirección que llegue al servidor."), False))
    if action == "cloud_sql.create_instance":
        # Fixed in the action, so it is not a parameter.
        out.append((_t(language, "Machine size: `db-f1-micro`, the smallest.",
                       "Tamaño de la máquina: `db-f1-micro`, el más pequeño."), False))

    if "public" in left:
        if left.pop("public"):
            out.append((_t(language, "Anyone on the internet can open this.",
                           "Cualquiera en internet puede abrir esto."), True))
        else:
            out.append((_t(language, "Only people you allow can open it.",
                           "Solo puede abrirlo quien tú permitas."), False))

    if left.get("replaces"):
        old, new = _clean(str(left.pop("replaces"))), _clean(str(left.pop("image", "")))
        out.append((_t(language, f"Replaces the image that runs there now, `{old}`, with `{new}`.",
                       f"Cambia la imagen que está ahí ahora, `{old}`, por `{new}`."), True))

    if left.get("member") and left.get("role"):
        out.append(_grant(action, left, language))

    days = left.pop("expire_after_days", None)
    if days:
        many = days != 1
        out.append((_t(language, f"Deletes every file {days} day{'s' if many else ''} after it was added, on its own.",
                       f"Borra cada archivo {days} día{'s' if many else ''} después de agregarlo, sin preguntar."), True))
    versions = left.pop("num_newer_versions", None)
    if versions:
        out.append((_t(language, f"Deletes an old version of a file on its own once there are {versions} newer.",
                       f"Borra una versión vieja de un archivo, sin preguntar, cuando hay {versions} más nuevas."), True))
    if action == "firestore.set_ttl":
        out.append(_ttl(left, language))

    if left.get("source_ranges") and left.get("allow"):
        ranges, ports = _as_list(left.pop("source_ranges")), _as_list(left.pop("allow"))
        is_open = any(map(_is_open_range, ranges))
        out.append((_t(language, f"Lets {_addresses(ranges, language)} reach these ports: {_ticks(ports)}.",
                       f"Permite que {_addresses(ranges, language)} llegue a estos puertos: {_ticks(ports)}."), is_open))
        if str(left.get("direction")).upper() == "INGRESS":
            left.pop("direction")  # "Reach" already says it.
    more = {"COMPARISON_GT": ("above", "más de"), "COMPARISON_LT": ("below", "menos de")}.get(str(left.get("comparison")))
    if more and "threshold_value" in left and "duration_seconds" in left:
        left.pop("comparison")
        number, seconds = left.pop("threshold_value"), left.pop("duration_seconds")
        out.append((_t(language, f"Starts when the number is {more[0]} {number:g} for {seconds} seconds.",
                       f"Empieza cuando el número es {more[1]} {number:g} durante {seconds} segundos."), False))
    if action == "cloud_sql.set_authorized_network" and left.get("network"):
        ranges = _as_list(left.pop("network"))
        out.append((_t(language, f"Lets {_addresses(ranges, language)} reach the database server.",
                       f"Permite que {_addresses(ranges, language)} llegue al servidor de la base."),
                    any(map(_is_open_range, ranges))))
        out.append((_t(language, "The server needs a public address for this. Turn it on first, on its Connections page in the Google Cloud console.",
                       "Para esto el servidor necesita una dirección pública. Actívala antes, en su página Conexiones de la consola de Google Cloud."), False))
    if left.pop("recursive", False):
        out.append((_t(language, "Also deletes everything inside it.", "También borra todo lo que contiene."), False))

    for key, value in left.items():
        if key in PLACES or key in HARMLESS or value in (None, "", [], {}):
            continue
        own_name = naming.is_name_param(action, key) or key in _OWN_NAME
        if own_name and str(value) == shown:
            continue
        texts = [str(v) for v in value if isinstance(v, str)] if isinstance(value, list) else [str(value)]
        risky = any(_is_open_range(t) or t.lower() in _EVERYONE for t in texts)
        out.append((f"{_label(key, language)}: {_value(key, value, language)}.", risky))
    return out


def _grant(action: str, left: dict[str, Any], language: str) -> tuple[str, bool]:
    member, role = str(left.pop("member")), str(left.pop("role"))
    who = _who(member, language)
    kind, resource = str(left.pop("resource_type", "") or ""), str(left.pop("resource", "") or "")
    whole = not resource
    kinds = {"bucket": "el depósito", "topic": "el tema", "secret": "el secreto"}
    where = (
        _t(language, "your whole project", "todo tu proyecto")
        if whole
        else _t(language, f"the {_clean(kind)} `{_clean(resource)}`", f"{kinds.get(kind, _clean(kind))} `{_clean(resource)}`")
    )
    text = _t(language, f"Gives {who} the role `{_clean(role)}` on {where}.",
              f"Da a {who} el rol `{_clean(role)}` en {where}.")
    if role == "roles/owner":
        text += _t(language, " That role can do anything, even remove you.", " Ese rol puede hacer todo, incluso quitarte a ti.")
    elif role == "roles/editor":
        text += _t(language, " That role can change or delete almost everything.",
                   " Ese rol puede cambiar o borrar casi todo.")
    return text, whole or _is_many(member)


_PERMISSIONS = {
    "roles/viewer": ("see everything in", "ver todo lo que hay en"),
    "roles/editor": ("change or delete almost everything in", "cambiar o borrar casi todo en"),
    "roles/owner": ("do anything, even remove you, in", "hacer todo, incluso quitarte a ti, en"),
    "roles/storage.objectviewer": ("see and download the files in", "ver y descargar los archivos de"),
    "roles/storage.objectcreator": ("add files to", "agregar archivos a"),
    "roles/storage.objectuser": ("see, add, change and delete the files in", "ver, agregar, cambiar y borrar los archivos de"),
    "roles/storage.objectadmin": ("see, add, change and delete the files in", "ver, agregar, cambiar y borrar los archivos de"),
    "roles/pubsub.publisher": ("send messages to", "enviar mensajes a"),
    "roles/pubsub.subscriber": ("read the messages from", "leer los mensajes de"),
    "roles/secretmanager.secretaccessor": ("read the password or key in", "leer la contraseña o clave de"),
    "roles/datastore.viewer": ("see the records in", "ver los registros de"),
    "roles/datastore.user": ("see, add, change and delete the records in", "ver, agregar, cambiar y borrar los registros de"),
}


def people_to_name(steps: Iterable[Any], project: str) -> dict[str, str]:
    """Who the user must name before each step gives them access, by step id.

    Everyone counts, except the app account that the same plan makes.
    """
    steps = list(steps)
    own = {
        f"serviceaccount:{step.params.get('account_id')}@{project}.iam.gserviceaccount.com".lower()
        for step in steps if step.action == "iam.create_sa" and project
    }
    people = {}
    for step in steps:
        member = str(step.params.get("member") or "").strip().lower()
        if member and member not in own:
            people[step.id] = member.partition(":")[2].strip() or member
    return people


def _can(role: str, kind: str, resource: str, language: str) -> str:
    """What a role lets someone do, and where."""
    resource = _clean(resource)
    can = _PERMISSIONS.get(role.lower()) or (f"use the role `{_clean(role)}` on", f"usar el rol `{_clean(role)}` en")
    kinds = {"bucket": "el depósito", "topic": "el tema", "secret": "el secreto"}
    if language == "es":
        where = f"{kinds.get(kind, _clean(kind))} `{resource}`" if resource else "todo tu proyecto"
        return f"{can[1]} {where}".replace(" de el ", " del ").replace(" a el ", " al ")
    return f"{can[0]} " + (f"the {_clean(kind)} `{resource}`" if resource else "your whole project")


def grant_text(step: Any, language: str = "en") -> str:
    """What the tick box for this grant says."""
    member, role = str(step.params.get("member") or ""), str(step.params.get("role") or "")
    can = _can(role, str(step.params.get("resource_type") or ""), str(step.params.get("resource") or ""), language)
    who = _who(member, language)
    return f"Dar a {who} permiso para {can}" if language == "es" else f"Give {who} permission to {can}"


def granted_text(member: str, role: str, kind: str, resource: str, language: str = "en") -> str:
    """What someone can do now, after a grant."""
    return f"{_who(member, language)} {'puede' if language == 'es' else 'can'} {_can(role, kind, resource, language)}"


def _parts(member: str) -> list[str]:
    return [part.strip() for part in member.lower().split(":")]


def _is_many(member: str) -> bool:
    """Everyone, a whole domain or a group, however it was written."""
    return bool(_EVERYONE & set(_parts(member))) or _parts(member)[0] in {"group", "domain"}


def _who(member: str, language: str) -> str:
    if "allusers" in _parts(member):
        return _t(language, "anyone on the internet", "cualquiera en internet")
    if "allauthenticatedusers" in _parts(member):
        return _t(language, "anyone with a Google account", "cualquiera con una cuenta de Google")
    kind, _, address = member.partition(":")
    address = f"`{_clean(address or member)}`"
    return {
        "group": _t(language, f"everyone in the group {address}", f"todo el grupo {address}"),
        "domain": _t(language, f"everyone with an address at {address}", f"todos los que tienen una dirección en {address}"),
        "serviceAccount": _t(language, f"the app account {address}", f"la cuenta de app {address}"),
    }.get(kind, address)


def _ttl(left: dict[str, Any], language: str) -> tuple[str, bool]:
    field, offset = _clean(left.pop("field", "")), str(left.pop("expiration_offset", "") or "")
    match = re.fullmatch(r"(\d+)([smhd])", offset)
    if not offset:
        after = _t(language, f"when the time in `{field}` has passed", f"cuando pasa la hora de `{field}`")
    else:
        seconds = int(match.group(1)) * _UNITS[match.group(2)] if match else 0
        days = seconds // 86400 if seconds and seconds % 86400 == 0 else 0
        wait = _t(language, f"{days} day{'s' if days != 1 else ''}", f"{days} día{'s' if days != 1 else ''}") if days else f"`{_clean(offset)}`"
        after = _t(language, f"{wait} after the time in `{field}`", f"{wait} después de la hora de `{field}`")
    return _t(language, f"Deletes records on its own {after}.", f"Borra registros, sin preguntar, {after}."), True


def _is_open_range(value: str) -> bool:
    """True for a range of internet addresses. One single address is not a range."""
    if "/" not in value:
        return False
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError:
        return False
    if net.num_addresses == 1:
        return False
    return not any(net.version == p.version and net.subnet_of(p) for p in _PRIVATE)


def _addresses(ranges: list[str], language: str) -> str:
    text = _ticks(ranges)
    if any(r.strip().endswith("/0") for r in ranges):
        return _t(language, f"anyone on the internet ({text})", f"cualquiera en internet ({text})")
    if any(map(_is_open_range, ranges)):
        return _t(language, f"a range of internet addresses ({text})", f"un rango de direcciones de internet ({text})")
    return _t(language, f"only {text}", f"solo {text}")


def _as_list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


def _ticks(values: list[str]) -> str:
    return ", ".join(f"`{_clean(v)}`" for v in values)


def _clean(value: Any) -> str:
    """Safe inside a code span: one line and no backticks."""
    return " ".join(str(value).replace("`", "'").split())


def _label(key: str, language: str) -> str:
    plain = key.strip("_").replace("_", " ")
    known = (_SPANISH if language == "es" else _ENGLISH).get(key)
    return known or plain[:1].upper() + plain[1:]


def _value(key: str, value: Any, language: str) -> str:
    hidden = _t(language, "not shown here", "no se muestra aquí")
    if secrecy.is_secret_name(key) or hasattr(value, "get_secret_value"):
        return hidden
    if key in _SETTINGS and isinstance(value, dict):
        return f"{_ticks(list(value))} ({_t(language, 'values', 'valores')} {hidden})"
    if isinstance(value, bool):
        return _t(language, "yes", "sí") if value else "no"
    value = secrecy.show(value)
    if value is None:
        return hidden
    if isinstance(value, (list, tuple)) and all(isinstance(v, (str, int, float)) for v in value):
        return _ticks([str(v) for v in value])
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    text = _clean(value)
    if len(text) > _MAX_VALUE:
        more = len(text) - _MAX_VALUE
        return f"`{text[:_MAX_VALUE]}` " + _t(language, f"and {more} more characters", f"y {more} caracteres más")
    return f"`{text}`"
