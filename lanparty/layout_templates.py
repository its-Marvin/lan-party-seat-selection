"""Seat layout templates: JSON files with a layout that admins can load into an event.

Templates live in ``LAYOUT_TEMPLATES_DIR`` (default ``instance/layout-templates/``;
in Docker a named volume). Admins save an event's layout there from
``/admin/events``, load a template into an event that is not open for
registration yet, and replace or delete templates. A file holds::

    {"name": "Community hall", "description": "…", "layout": {"area": …, "groups": …, "items": …}}

``name`` and ``description`` are either text or an object with one text per
language (``{"en-US": "…", "de-DE": "…"}``, used by the examples). The layout is
checked with ``layout.validate`` like a layout saved in the editor; a file that
fails is listed with its problem and can't be loaded.

The examples in ``lanparty/layout_templates/`` are copied into the folder the
first time it is used (``ensure_examples``). From then on they are ordinary
templates: a marker file remembers the copy, so deleted examples stay deleted.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata

from flask import current_app

from . import layout as lay
from .db import has_unstorable_text, write_transaction
from .i18n import DEFAULT_LANGUAGE, request_language, tr

TEMPLATE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
MAX_FILE_BYTES = 256 * 1024
MAX_TEMPLATES = 200
MAX_NAME, MAX_DESCRIPTION = 60, 300
# in the templates folder: the examples were copied (delete it to restore missing ones)
EXAMPLES_MARKER = ".examples-copied"

_examples_failed: set[str] = set()   # folders this process couldn't copy the examples into


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    description: str
    layout: dict | None
    problem: str | None = None   # why the template can't be loaded

    def public(self) -> dict:
        data = {"id": self.id, "name": self.name, "description": self.description,
                "problem": self.problem, "layout": self.layout}
        if self.layout is not None:
            data["groups"] = len(self.layout["groups"])
            data["seats"] = len(lay.seat_ids(self.layout))
        return data


def examples_dir() -> Path:
    return Path(__file__).parent / "layout_templates"


def custom_dir() -> Path:
    return Path(current_app.config["LAYOUT_TEMPLATES_DIR"])


def _write(folder: Path, target: Path, content: str) -> None:
    """Write via a temporary file and a rename, so readers never see half a file."""
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def ensure_examples() -> None:
    """Copy the examples into the templates folder, once per folder.

    Files that already exist are kept. The copy runs under the global write lock,
    like saving and deleting templates, and the marker is checked again under it:
    otherwise a worker that saw no marker could, after a pause, overwrite an
    admin's replacement of an example or bring back a deleted one. Call it
    outside ``write_transaction()`` (the endpoints do, before their own). If the
    folder can't be written, the app works without examples (logged once per process).
    """
    folder = custom_dir()
    marker = folder / EXAMPLES_MARKER
    if str(folder) in _examples_failed:
        return
    try:
        if marker.exists():
            return
        with write_transaction():
            if marker.exists():     # another worker finished meanwhile
                return
            folder.mkdir(parents=True, exist_ok=True)
            for source in sorted(examples_dir().glob("*.json")):
                target = folder / source.name
                if not target.exists():
                    _write(folder, target, source.read_text(encoding="utf-8"))
            marker.write_text("The example templates were copied here. "
                              "Delete this file to get missing examples back.\n", encoding="utf-8")
    except OSError as exc:
        _examples_failed.add(str(folder))
        current_app.logger.warning("layout template examples not copied to %s: %s", folder, exc)


def _text(value, limit: int) -> str:
    """A plain text, or the request language's entry of a per-language object."""
    if isinstance(value, dict):
        value = value.get(request_language()) or value.get(DEFAULT_LANGUAGE) or ""
    return str(value or "").strip()[:limit]


def _read(path: Path) -> Template:
    template_id = path.stem
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return Template(template_id, template_id, "", None,
                            tr("The file is larger than {size} KB.", size=MAX_FILE_BYTES // 1024))
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return Template(template_id, template_id, "", None,
                        tr("The file can't be read ({error}).", error=exc.strerror or exc))
    except ValueError as exc:   # also UnicodeDecodeError
        return Template(template_id, template_id, "", None,
                        tr("The file is not valid JSON ({error}).", error=exc))
    except RecursionError:      # nesting deeper than json.loads can follow
        return Template(template_id, template_id, "", None,
                        tr("The file is not valid JSON ({error}).", error="too deeply nested"))
    if not isinstance(data, dict):
        return Template(template_id, template_id, "", None, tr("Expected a JSON object."))
    # json_body() keeps these out of requests; a file must not bring them in either
    # (a loaded layout with them could neither be saved again nor written as UTF-8)
    if has_unstorable_text(data):
        return Template(template_id, template_id, "", None,
                        tr("Text must not contain NUL characters or invalid Unicode."))
    name = _text(data.get("name"), MAX_NAME) or template_id
    description = _text(data.get("description"), MAX_DESCRIPTION)
    try:
        layout = lay.validate(data.get("layout"))
    except lay.LayoutError as err:
        return Template(template_id, name, description, None, str(err))
    return Template(template_id, name, description, layout)


def discover() -> dict[str, Template]:
    """All templates by id. A file with a name no template can have gets the id
    ``invalid:<file>`` (listed with its problem, never loadable), so ids stay unique.
    Callers run ``ensure_examples()`` first (it can't run inside a write transaction)."""
    found: dict[str, Template] = {}
    root = custom_dir()
    try:
        if not root.is_dir():
            return found
        files = sorted(p for p in root.iterdir() if p.suffix == ".json" and not p.name.startswith("."))
    except OSError as exc:
        found[f"unreadable:{root}"] = Template(
            f"unreadable:{root}", str(root), "", None,
            tr("The template folder can't be read ({error}).", error=exc.strerror or exc))
        return found
    for path in files:
        if TEMPLATE_ID_RE.fullmatch(path.stem):
            found[path.stem] = _read(path)
        else:
            found[f"invalid:{path.name}"] = Template(
                f"invalid:{path.name}", path.name, "", None,
                tr("File names may only use lowercase letters, digits, - and _ (max. 40)."))
    return found


def get(template_id) -> Template | None:
    """A template that can be loaded, or None."""
    if not isinstance(template_id, str) or not TEMPLATE_ID_RE.fullmatch(template_id):
        return None
    template = discover().get(template_id)
    return template if template is not None and template.problem is None else None


def slug(name: str) -> str:
    """File name for a template name: "Halle 2 (Süd)" -> "halle-2-sud"."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40].strip("-")
    return text or "template"


def validate_new(data) -> tuple[str, str, bool, str | None]:
    """``(name, description, overwrite, replace)`` of a save request. ``replace`` is
    the id of a template to write over (it keeps its file name, e.g. an example)."""
    if not isinstance(data, dict):
        raise TemplateError(tr("Expected a JSON object."))
    name, description = data.get("name"), data.get("description", "")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_NAME:
        raise TemplateError(tr("Template name must be between 1 and {n} characters.", n=MAX_NAME))
    if not isinstance(description, str) or len(description.strip()) > MAX_DESCRIPTION:
        raise TemplateError(tr("Template description must be at most {n} characters.", n=MAX_DESCRIPTION))
    if any(unicodedata.category(c) == "Cc" for c in name + description.replace("\n", "")):
        raise TemplateError(tr("Template names and descriptions must not contain control characters."))
    overwrite = data.get("overwrite", False)
    if not isinstance(overwrite, bool):
        raise TemplateError(tr("'overwrite' must be true or false."))
    replace = data.get("replace")
    if replace is not None and not (isinstance(replace, str) and TEMPLATE_ID_RE.fullmatch(replace)):
        raise TemplateError(tr("'replace' must be a template id."))
    return name.strip(), description.strip(), overwrite, replace


def save(name: str, description: str, layout: dict, overwrite: bool,
         replace: str | None = None) -> tuple[str, bool]:
    """Write a template; returns ``(id, replaced)``.

    Without ``replace`` the file name comes from the name (``FileExistsError``
    if that file exists and ``overwrite`` is false); with it, that existing
    template is written over (``LookupError`` if there is none). Call inside
    ``write_transaction()``: the global write lock keeps two workers from
    writing the same file at once.
    """
    existing = discover()
    folder = custom_dir()
    if replace is not None:
        template_id = replace
        if not (folder / f"{template_id}.json").is_file():
            raise LookupError(template_id)
        replaced = True
    else:
        template_id = slug(name)
        replaced = (folder / f"{template_id}.json").exists()
        if replaced and not overwrite:
            raise FileExistsError(template_id)
    if not replaced and len(existing) >= MAX_TEMPLATES:
        raise TemplateError(tr("At most {n} templates can be saved.", n=MAX_TEMPLATES))
    content = json.dumps({"name": name, "description": description, "layout": lay.validate(layout)},
                         ensure_ascii=False, indent=2) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
    _write(folder, folder / f"{template_id}.json", content)
    return template_id, replaced


def delete(template_id: str) -> bool:
    """Remove a template file (call inside ``write_transaction()``)."""
    if not isinstance(template_id, str) or not TEMPLATE_ID_RE.fullmatch(template_id):
        return False
    try:
        (custom_dir() / f"{template_id}.json").unlink()
    except FileNotFoundError:
        return False
    return True
