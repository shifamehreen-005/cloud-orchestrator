"""Plain names and short purposes for every action. Shown in plans and results.

Each entry: (type, tipo, what it is for, para qué sirve). Purposes are full
phrases of eight words or fewer.
"""

from __future__ import annotations

import re
from typing import Iterable

MAX_PURPOSE_WORDS = 8

_BUCKET = ("Storage bucket", "Depósito de archivos")
_DB = ("Database", "Base de datos")
_TOPIC = ("Message topic", "Tema de mensajes")
_SUB = ("Subscription", "Suscripción")
_ALERT = ("Alert", "Alerta")
_PAGE = ("Status page", "Página de estado")
_ACCOUNT = ("App account", "Cuenta de la app")
_ACCESS = ("Permission", "Permiso")
_SECRET = ("Secret", "Secreto")
_VM = ("Virtual machine", "Máquina virtual")
_SQL = ("SQL database server", "Servidor de base de datos SQL")
_WEB = ("Web service", "Servicio web")
_IMAGES = ("App image store", "Almacén de imágenes de la app")
_DATASET = ("Analytics dataset", "Conjunto de datos de análisis")
_TABLE = ("Analytics table", "Tabla de análisis")
_LOGS = ("Log export", "Exportación de registros")
_NET = ("Private network", "Red privada")
_RELEASE = ("Release pipeline", "Canal de entregas")
_DATA_JOB = ("Data job", "Trabajo de datos")
_K8S = ("Kubernetes cluster", "Clúster de Kubernetes")
_MODEL = ("AI model job", "Trabajo de modelo de IA")

_UPLOADED = ("Uploaded AI model", "Modelo de IA subido")
_ONLINE = ("AI model that is online", "Modelo de IA en línea")
_PARTS = {"vertex.upload_model": _UPLOADED, "vertex.deploy_model": _ONLINE}  # Made inside a bigger step.

_ACTIONS: dict[str, tuple[tuple[str, str], str, str]] = {
    "artifacts.build_image": (_IMAGES, "Packs your app so it can run", "Empaqueta tu app para poder ejecutarla"),
    "artifacts.create_repo": (_IMAGES, "Keeps packed copies of your app", "Guarda copias empaquetadas de tu app"),
    "artifacts.delete_repo": (_IMAGES, "Deletes the store and its app images", "Borra el almacén y sus imágenes"),
    "bigquery.create_dataset": (_DATASET, "Groups tables you want to analyse", "Agrupa tablas que quieres analizar"),
    "bigquery.create_table": (_TABLE, "Holds rows you want to analyse", "Guarda filas que quieres analizar"),
    "bigquery.delete_dataset": (_DATASET, "Deletes the dataset", "Borra el conjunto de datos"),
    "bigquery.delete_table": (_TABLE, "Deletes the table and its rows", "Borra la tabla y sus filas"),
    "bigquery.export_table_gcs": (_TABLE, "Copies the table to file storage", "Copia la tabla al depósito de archivos"),
    "bigquery.insert_json": (_TABLE, "Adds rows to the table", "Agrega filas a la tabla"),
    "cloud_deploy.create_pipeline": (_RELEASE, "Moves new versions through your stages", "Pasa versiones nuevas por tus etapas"),
    "cloud_deploy.list_pipelines": (_RELEASE, "Lists your release pipelines", "Muestra tus canales de entregas"),
    "cloud_deploy.promote_release": (_RELEASE, "Moves a version to the next stage", "Pasa una versión a la siguiente etapa"),
    "cloud_deploy.rollback": (_RELEASE, "Goes back to an earlier version", "Vuelve a una versión anterior"),
    "cloud_run.delete_service": (_WEB, "Deletes the web service", "Borra el servicio web"),
    "cloud_run.deploy_service": (_WEB, "Runs your website or app online", "Pone tu sitio o app en línea"),
    "cloud_run.get_url": (_WEB, "Finds the web address of your app", "Busca la dirección web de tu app"),
    "cloud_run.update_env": (_WEB, "Changes settings your app reads", "Cambia ajustes que lee tu app"),
    "cloud_sql.create_database": (_DB, "Holds your app's SQL tables", "Guarda las tablas SQL de tu app"),
    "cloud_sql.create_instance": (_SQL, "Runs a SQL database for your app", "Ejecuta una base SQL para tu app"),
    "cloud_sql.create_user": (("Database user", "Usuario de base de datos"), "Lets your app sign in to SQL", "Permite que tu app entre a SQL"),
    "cloud_sql.delete_instance": (_SQL, "Deletes the server and its data", "Borra el servidor y sus datos"),
    "cloud_sql.import_sql": (_SQL, "Loads a SQL file into the database", "Carga un archivo SQL en la base"),
    "cloud_sql.set_authorized_network": (_SQL, "Lets one address reach the database", "Permite que una dirección llegue a la base"),
    "compute.create_vm": (_VM, "Runs programs on a small computer", "Ejecuta programas en una computadora pequeña"),
    "compute.delete_vm": (_VM, "Deletes the machine", "Borra la máquina"),
    "compute.get_external_ip": (_VM, "Finds the machine's public address", "Busca la dirección pública de la máquina"),
    "compute.snapshot_disk": (_VM, "Saves a copy of the machine's disk", "Guarda una copia del disco"),
    "compute.start_vm": (_VM, "Turns the machine on", "Enciende la máquina"),
    "compute.stop_vm": (_VM, "Turns the machine off", "Apaga la máquina"),
    "dataflow.cancel_job": (_DATA_JOB, "Stops the running data job", "Detiene el trabajo de datos"),
    "dataflow.launch_flex_template": (_DATA_JOB, "Moves data from one place to another", "Mueve datos de un lugar a otro"),
    "dataflow.list_jobs": (_DATA_JOB, "Lists your data jobs", "Muestra tus trabajos de datos"),
    "dataproc.delete_dataproc_cluster": (("Spark cluster", "Clúster de Spark"), "Deletes the cluster", "Borra el clúster"),
    "dataproc.submit_pyspark_batch": (("Spark job", "Trabajo de Spark"), "Runs your data script once", "Ejecuta tu script de datos una vez"),
    "firestore.create_db": (_DB, "Keeps your app's list of records", "Guarda la lista de registros"),
    "firestore.delete_db": (_DB, "Deletes the database and its records", "Borra la base y sus registros"),
    "firestore.export_gcs": (_DB, "Copies your records to file storage", "Copia tus registros al depósito de archivos"),
    "firestore.seed_docs": (_DB, "Adds first records to the database", "Agrega los primeros registros a la base"),
    "firestore.set_ttl": (_DB, "Removes old records automatically", "Quita registros viejos automáticamente"),
    "gke.create_autopilot_cluster": (_K8S, "Runs apps packed in containers", "Ejecuta apps empaquetadas en contenedores"),
    "gke.delete_cluster": (_K8S, "Deletes the cluster", "Borra el clúster"),
    "gke.helm_install": (_K8S, "Installs an app on the cluster", "Instala una app en el clúster"),
    "gke.scale_deployment": (_K8S, "Changes how many copies run", "Cambia cuántas copias se ejecutan"),
    "iam.create_sa": (_ACCOUNT, "Gives your app its own login", "Da a tu app su propia cuenta"),
    "iam.delete_sa": (_ACCOUNT, "Deletes the app account", "Borra la cuenta de la app"),
    "iam.grant_resource_role": (_ACCESS, "Lets an account use one resource", "Permite que una cuenta use un recurso"),
    "iam.grant_role": (_ACCESS, "Lets an account use your project", "Permite que una cuenta use tu proyecto"),
    "logging.create_sink": (_LOGS, "Sends chosen logs to another place", "Envía registros elegidos a otro lugar"),
    "logging.delete_sink": (_LOGS, "Stops the log export", "Detiene la exportación de registros"),
    "logging.list_sinks": (_LOGS, "Lists your log exports", "Muestra tus exportaciones de registros"),
    "monitoring.create_alert": (_ALERT, "Shows an alert in Google Cloud", "Muestra una alerta en Google Cloud"),
    "monitoring.create_dashboard": (_PAGE, "Shows whether everything is working", "Muestra si todo está funcionando"),
    "monitoring.delete_dashboard": (_PAGE, "Deletes the status page", "Borra la página de estado"),
    "monitoring.delete_alert": (_ALERT, "Deletes the alert", "Borra la alerta"),
    "pubsub.create_subscription": (_SUB, "Receives messages sent to the topic", "Recibe los mensajes del tema"),
    "pubsub.create_topic": (_TOPIC, "Passes messages between parts of your app", "Pasa mensajes entre partes de tu app"),
    "pubsub.delete_subscription": (_SUB, "Deletes the subscription", "Borra la suscripción"),
    "pubsub.delete_topic": (_TOPIC, "Deletes the topic", "Borra el tema"),
    "pubsub.publish": (_TOPIC, "Sends one message to the topic", "Envía un mensaje al tema"),
    "pubsub.pull": (_SUB, "Reads waiting messages", "Lee los mensajes en espera"),
    "secret_manager.access_secret": (_SECRET, "Checks the secret without showing it", "Revisa el secreto sin mostrarlo"),
    "secret_manager.add_version": (_SECRET, "Saves a new value for the secret", "Guarda un valor nuevo del secreto"),
    "secret_manager.create_secret": (_SECRET, "Keeps a password or key safe", "Guarda segura una contraseña o clave"),
    "secret_manager.delete_secret": (_SECRET, "Deletes the secret", "Borra el secreto"),
    "storage.create_bucket": (_BUCKET, "Keeps photos and other files", "Guarda fotos y otros archivos"),
    "storage.delete_bucket": (_BUCKET, "Deletes the empty bucket", "Borra el depósito vacío"),
    "storage.delete_file": (_BUCKET, "Deletes one file", "Borra un archivo"),
    "storage.set_lifecycle_rule": (_BUCKET, "Deletes old files automatically", "Borra archivos viejos automáticamente"),
    "storage.set_public_read": (_BUCKET, "Lets anyone on the internet see files", "Permite que cualquiera vea los archivos"),
    "storage.upload_blob": (_BUCKET, "Adds a file to the bucket", "Agrega un archivo al depósito"),
    "vertex.batch_predict": (_MODEL, "Runs your model on many rows", "Ejecuta tu modelo con muchas filas"),
    "vertex.delete_model": (_UPLOADED, "Deletes the uploaded model", "Borra el modelo subido"),
    "vertex.delete_endpoint": (_MODEL, "Takes the model offline", "Saca el modelo de línea"),
    "vertex.deploy_endpoint": (_MODEL, "Puts your model online", "Pone tu modelo en línea"),
    "vertex.undeploy_model": (_ONLINE, "Takes one model offline", "Saca un modelo de línea"),
    "vertex.train_custom": (_MODEL, "Trains your model", "Entrena tu modelo"),
    "vpc.create_firewall_rule": (("Firewall rule", "Regla de firewall"), "Controls who can reach your network", "Controla quién llega a tu red"),
    "vpc.create_network": (_NET, "Connects your machines privately", "Conecta tus máquinas en privado"),
    "vpc.create_serverless_connector": (_NET, "Links web services to your network", "Une servicios web con tu red"),
    "vpc.create_subnet": (_NET, "Adds a section to your network", "Agrega una sección a tu red"),
    "vpc.delete_network": (_NET, "Deletes the network", "Borra la red"),
    "vpc.delete_firewall_rule": (("Firewall rule", "Regla de firewall"), "Deletes the firewall rule", "Borra la regla de firewall"),
    "vpc.delete_serverless_connector": (_NET, "Removes the link to your network", "Quita la unión con tu red"),
    "vpc.delete_subnet": (_NET, "Deletes a section of your network", "Borra una sección de tu red"),
    "vpc.list_subnets": (_NET, "Lists the sections of your network", "Muestra las secciones de tu red"),
}
_UNKNOWN = (("Cloud piece", "Pieza de nube"), "Part of this plan", "Parte de este plan")


# People expect these to send the email. The model says so too, so its reasons are not used.
_MESSAGES = {"pubsub.create_topic", "pubsub.create_subscription"}
_ALERTS = {"monitoring.create_alert"}  # It has no notification channel.


def your_app_sends(language: str = "en") -> str:
    return (
        "Your app still has to send the email or text."
        if language != "es"
        else "Tu app todavía tiene que enviar el correo o el SMS."
    )


def message_note(actions: Iterable[str], language: str = "en") -> str:
    """What a topic, a subscription and an alert do not do, or "" when there are none."""
    actions = set(actions)
    alert = no_email_yet(language) if _ALERTS & actions else ""
    if not _MESSAGES & actions:
        return f"{type_name('monitoring.create_alert', language)}: {alert}" if alert else ""
    pass_on = (
        "A topic and a subscription only pass a message along."
        if language != "es"
        else "Un tema y una suscripción solo pasan un mensaje."
    )
    return f"{pass_on} {your_app_sends(language)}" + (f" {type_name('monitoring.create_alert', language)}: {alert}" if alert else "")


def no_email_yet(language: str = "en") -> str:
    return "It doesn't email you yet." if language != "es" else "Todavía no te envía correos."


def step_note(action: str, language: str = "en") -> str:
    """What this one piece does not do, or ""."""
    if action in _MESSAGES:
        return your_app_sends(language)
    return no_email_yet(language) if action in _ALERTS else ""


def type_name(action: str, language: str = "en") -> str:
    return (_PARTS.get(action or "") or _ACTIONS.get(action or "", _UNKNOWN)[0])[1 if language == "es" else 0]


def known_actions() -> set[str]:
    return set(_ACTIONS)


# A short "why" ends on a real word, never on a joining word.
_DANGLING = {
    "a", "an", "the", "of", "to", "for", "and", "or", "in", "on", "with", "your", "my", "from", "when", "that",
    "el", "la", "los", "las", "un", "una", "de", "del", "para", "y", "o", "en", "con", "tu", "mi", "cuando", "que",
}
_CLEAN = re.compile(r"[^\W\d_][\w ,'’/-]{3,69}")


def clean_why(why: object, user_text: str = "", secrets: Iterable[str] = ()) -> str:
    """The model's own short reason, or "" when it is not fit to show."""
    if not isinstance(why, str):
        return ""
    text = re.sub(r"\s+", " ", why).strip().rstrip(".")
    words = text.split(" ")
    if not _CLEAN.fullmatch(text) or not 2 <= len(words) <= MAX_PURPOSE_WORDS:
        return ""
    lowered = text.lower()
    if words[-1].lower() in _DANGLING or "for this app" in lowered or "para esta aplicación" in lowered:
        return ""
    # Text lifted from the message is often a cut-off piece of it.
    if len(words) >= 3 and lowered in re.sub(r"\s+", " ", user_text or "").lower():
        return ""
    if any(secret and secret in text for secret in secrets):
        return ""
    return text[0].upper() + text[1:]


def purpose(action: str, language: str = "en", why: str = "") -> str:
    """What the piece is for: the cleaned reason, else a fixed phrase."""
    if why and action not in _MESSAGES | _ALERTS:
        return why
    entry = _ACTIONS.get(action or "", _UNKNOWN)
    return entry[2 if language == "es" else 1]
