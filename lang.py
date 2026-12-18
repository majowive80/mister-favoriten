"""Zwei Sprachen: jede Meldung steht deutsch und englisch an ihrer Stelle, tr() waehlt.

Die Sprache gilt je Thread, weil jeder Aufruf im Webserver eine andere haben kann."""
import locale
import os
import threading

LANGUAGES = ("de", "en")
_current = threading.local()


def set_language(code):
    _current.code = code if code in LANGUAGES else "de"


def language():
    return getattr(_current, "code", "de")


def tr(german, english):
    return english if language() == "en" else german


def of_browser(header):
    """Aus Accept-Language. Ohne Angabe bleibt es Deutsch."""
    return "de" if not header or header.strip().lower().startswith("de") else "en"


def of_system():
    """Sprache des Rechners, fuer die Kommandozeile."""
    name = os.environ.get("LC_ALL") or os.environ.get("LANG") or locale.getlocale()[0] or ""
    return "de" if name.lower().startswith(("de", "german")) else "en"
