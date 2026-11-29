"""Translations of the messages the API sends (errors mostly).

Messages are written in English in the code, wrapped in ``tr()``:

    raise ApiError(409, tr("Seat {seat} is already taken.", seat=seat))

The English template is the key into ``locales/<lang>.json``. The language
comes from the ``X-Lang`` header (sent by the browser app), else from
``Accept-Language``; it falls back to English. ``tests/test_i18n.py`` checks
that every template has a translation with the same placeholders.

The audit log and server logs stay in English on purpose.
"""

from functools import cache
import json
from pathlib import Path
import string

from flask import has_request_context, request

LANGUAGES = ("en-US", "de-DE", "es-ES", "fr-FR", "da-DK", "sv-SE", "it-IT", "pt-PT", "pl-PL")
DEFAULT_LANGUAGE = "en-US"
LOCALES = Path(__file__).parent / "locales"


@cache
def catalog(lang: str) -> dict[str, str]:
    path = LOCALES / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def request_language() -> str:
    if not has_request_context():
        return DEFAULT_LANGUAGE
    wanted = request.headers.get("X-Lang", "")
    if wanted in LANGUAGES:
        return wanted
    return negotiate(request.accept_languages)


def negotiate(accepted) -> str:
    """The language for an Accept-Language header (werkzeug's parsed list, best quality
    first). A regional variant counts as the language we have for its base ("fr-CA" →
    fr-FR), ranked by its own quality, so "fr-CA,en-US;q=0.8" gets French. Ranges with
    q=0 are refused; "*" and anything unknown fall through to English."""
    for value, quality in accepted:
        if quality <= 0:
            continue
        base = value.split("-")[0].lower()
        match = next((lang for lang in LANGUAGES if lang.split("-")[0].lower() == base), None)
        if match:
            return match
    return DEFAULT_LANGUAGE


def tr(template: str, **params) -> str:
    """Translate ``template`` into the request's language and fill in ``params``."""
    return tr_in(request_language(), template, **params)


def tr_in(lang: str, template: str, **params) -> str:
    """Translate into a given language (e.g. a participant's, for an email)."""
    if lang not in LANGUAGES:
        lang = DEFAULT_LANGUAGE
    text = template if lang == DEFAULT_LANGUAGE else catalog(lang).get(template, template)
    return text.format(**params) if params else text


def N_(template: str) -> str:
    """Mark a template for translation without translating it yet (e.g. a constant
    that is passed to ``tr()`` later), so tests/test_i18n.py finds it."""
    return template


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}
