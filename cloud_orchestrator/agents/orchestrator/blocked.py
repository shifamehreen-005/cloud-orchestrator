"""Why a plan is blocked, in everyday words, and what to do about it."""

from __future__ import annotations

import re

from orchestrator_core import google_code
from orchestrator_core.busy import busy_line, is_busy
from orchestrator_core.web_guard import is_public

_AGAIN = ("Then send your request again.", "Luego envía tu petición otra vez.")
_BILLING = "https://console.cloud.google.com/billing"

# (what the check says, why, what to do), each in English and Spanish. The first match wins.
_REASONS: tuple[tuple[str, tuple[str, str], tuple[str, str]], ...] = (
    (
        r"no google cloud login",
        ("You are not signed in to Google Cloud.", "No has iniciado sesión en Google Cloud."),
        (
            "Run `gcloud auth login` and `gcloud auth application-default login` in your terminal.",
            "Ejecuta `gcloud auth login` y `gcloud auth application-default login` en tu terminal.",
        ),
    ),
    (
        r"is not in ALLOWED_PROJECTS",
        ("Project `{project}` is not on the allowed list.", "El proyecto `{project}` no está en la lista permitida."),
        ("Add it to `ALLOWED_PROJECTS`, or use a project on the list.", "Agrégalo a `ALLOWED_PROJECTS` o usa un proyecto de la lista."),
    ),
    (
        r"ALLOWED_PROJECTS contains invalid",
        ("The allowed project list has a project id that is not valid.", "La lista de proyectos permitidos tiene un id no válido."),
        ("Fix `ALLOWED_PROJECTS` in your settings.", "Corrige `ALLOWED_PROJECTS` en tu configuración."),
    ),
    (
        r"NAME_PREFIX",
        ("A name in this plan does not start with your chosen prefix.", "Un nombre del plan no empieza con tu prefijo."),
        ("Use a name that starts with `NAME_PREFIX`.", "Usa un nombre que empiece con `NAME_PREFIX`."),
    ),
    (
        r"billing is not enabled",
        ("Google has paused billing on this project.", "Google pausó la facturación de este proyecto."),
        (f"If your free trial ended, upgrade to a paid account, then try again: {_BILLING}",
         f"Si tu prueba gratis terminó, pásate a una cuenta de pago y prueba otra vez: {_BILLING}"),
    ),
    (
        r"no permission to read",
        ("Your account can't read project `{project}`.", "Tu cuenta no puede leer el proyecto `{project}`."),
        ("Ask the project owner for access, or use your own project.", "Pide acceso al dueño del proyecto o usa uno tuyo."),
    ),
    (
        r"does not exist or is not visible",
        ("I can't find project `{project}`.", "No encuentro el proyecto `{project}`."),
        ("Check the project id.", "Revisa el id del proyecto."),
    ),
    (
        r"lifecycleState is",
        ("Project `{project}` is not active.", "El proyecto `{project}` no está activo."),
        ("Restore it, or use another project.", "Restáuralo o usa otro proyecto."),
    ),
    (
        r"budget .* exceeded",
        ("Your budget for this project is used up.", "Tu presupuesto para este proyecto se agotó."),
        ("Raise the budget, or remove things you no longer need.", "Sube el presupuesto o quita lo que ya no necesitas."),
    ),
    (
        r"exceeds remaining",
        ("Google Cloud limits how much you can use, and this plan needs more.", "Google Cloud limita cuánto puedes usar y este plan necesita más."),
        ("Ask for something smaller, or try another location.", "Pide algo más pequeño o prueba otra ubicación."),
    ),
)


def blocked_code(status: str, message: str) -> str:
    """no_billing, or "" for every other reason. The page shows its own words and a link for it."""
    return "no_billing" if status == "BLOCK" and re.search(r"billing is not enabled", message, re.I) else ""


def blocked_words(status: str, message: str, project: str, language: str) -> tuple[str, str]:
    """(why, what to do next) for a plan that can't be built now."""
    pick = 1 if language == "es" else 0
    if status != "BLOCK":
        why = ("The safety check did not run, so this plan can't be built yet.",
               "La revisión de seguridad no se hizo, así que este plan aún no se puede construir.")
        return why[pick], ("Send your request again.", "Envía tu petición otra vez.")[pick]
    if google_code.NOT_ONLINE in message:
        return message.replace("; ", " "), "Ask for the plan without it, or run the program on your own computer."
    if "ALLOWED_PROJECTS" in message and is_public():
        # A visitor can't change our settings.
        return (
            ("This project isn't available here.", "Este proyecto no está disponible aquí.")[pick],
            ("Pick another one.", "Elige otro.")[pick],
        )
    for pattern, why, then in _REASONS:
        if re.search(pattern, message, re.I):
            # The billing line already says to try again.
            return why[pick].format(project=project), then[pick] if _BILLING in then[pick] else f"{then[pick]} {_AGAIN[pick]}"
    if is_busy(message):
        return busy_line(language), ("Wait a minute, then send your request again.", "Espera un minuto y envía tu petición otra vez.")[pick]
    why = ("The project check did not pass.", "La revisión del proyecto no pasó.")
    return f"{why[pick]} {message}".strip(), f"{('Fix this.', 'Corrige esto.')[pick]} {_AGAIN[pick]}"


# The plan already says these, or they are not a warning.
_NOT_A_WARNING = re.compile(
    r"^Plan is plan-only|^PAID steps:|is destructive and needs explicit approval|^No live quota reading|is unlimited\.$"
    r"|fits in remaining|quota cannot be read|^No verified live quota|planned usage is not a region map"
    r"|^planned value for|reporting every (?:needed )?API|^Quota is unknown"
)
_WARNINGS: tuple[tuple[str, tuple[str, str]], ...] = (
    (r"I couldn't check billing", ("I couldn't check billing.", "No pude revisar la facturación.")),
    (r"No budget covers", ("No budget watches this project, so nothing warns you if the cost grows.",
                           "Ningún presupuesto vigila este proyecto, así que nada te avisa si el costo sube.")),
    (r"Budget (?P<name>.+) is near its limit: (?P<spent>\S+) / (?P<limit>[\d.]*\d)",
     ("Your budget `{name}` is almost used up: {spent} of {limit}.",
      "Tu presupuesto `{name}` casi se agotó: {spent} de {limit}.")),
    (r"Could not list budgets|Budget list did not return|spend is not in the Budget API|billing account id could not",
     ("I can't see how much this project has spent.", "No puedo ver cuánto ha gastado este proyecto.")),
    (r"fits, but usage would reach (?P<used>[\d.e+]+) of (?P<limit>[\d.e+]*\d)",
     ("This brings you close to a Google Cloud limit: {used} of {limit}.",
      "Esto te acerca a un límite de Google Cloud: {used} de {limit}.")),
)


def warning_words(reasons: list[str], language: str) -> list[str]:
    """What the guard warned about, for the user to read before the yes. Unknown reasons are shown as they are."""
    said: list[str] = []
    for reason in map(str, reasons):
        if _NOT_A_WARNING.search(reason):
            continue
        for pattern, words in _WARNINGS:
            if match := re.search(pattern, reason):
                reason = words[1 if language == "es" else 0].format(**match.groupdict())
                break
        if reason and reason not in said:
            said.append(reason)
    return said
