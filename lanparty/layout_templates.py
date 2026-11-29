"""Seat layout templates: JSON files with a layout that admins can load into an event.

Built-in templates live in ``lanparty/layout_templates/<id>.json``, custom ones in
``LAYOUT_TEMPLATES_DIR`` (default ``instance/layout-templates/``; in Docker a named
volume). Admins save an event's layout there from ``/admin/events`` and load a
template into an event that is not open for registration yet. A file holds::

    {"name": "Community hall", "description": "…", "layout": {"area": …, "groups": …, "items": …}}

``name`` and ``description`` are either text or an object with one text per
language (``{"en-US": "…", "de-DE": "…"}``, used by the built-in templates). The
layout is checked with ``layout.validate`` like a layout saved in the editor; a
file that fails is listed with its problem and can't be loaded.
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
from .i18n import DEFAULT_LANGUAGE, request_language, tr

TEMPLATE_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
MAX_FILE_BYTES = 256 * 1024
MAX_CUSTOM_TEMPLATES = 200
MAX_NAME, MAX_DESCRIPTION = 60, 300


class TemplateError(ValueError):
    pass


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    description: str
    builtin: bool
    layout: dict | None
    problem: str | None = None   # why the template can't be loaded

    def public(self) -> dict:
        data = {"id": self.id, "name": self.name, "description": self.description,
                "builtin": self.builtin, "problem": self.problem, "layout": self.layout}
        if self.layout is not None:
            data["groups"] = len(self.layout["groups"])
            data["seats"] = len(lay.seat_ids(self.layout))
        return data


def builtin_dir() -> Path:
    return Path(__file__).parent / "layout_templates"


def custom_dir() -> Path:
    return Path(current_app.config["LAYOUT_TEMPLATES_DIR"])


def _text(value, limit: int) -> str:
    """A plain text, or the request language's entry of a per-language object."""
    if isinstance(value, dict):
        value = value.get(request_language()) or value.get(DEFAULT_LANGUAGE) or ""
    return str(value or "").strip()[:limit]


def _read(path: Path, builtin: bool) -> Template:
    template_id = path.stem
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return Template(template_id, template_id, "", builtin, None,
                            tr("The file is larger than {size} KB.", size=MAX_FILE_BYTES // 1024))
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return Template(template_id, template_id, "", builtin, None,
                        tr("The file can't be read ({error}).", error=exc.strerror or exc))
    except ValueError as exc:   # also UnicodeDecodeError
        return Template(template_id, template_id, "", builtin, None,
                        tr("The file is not valid JSON ({error}).", error=exc))
    if not isinstance(data, dict):
        return Template(template_id, template_id, "", builtin, None, tr("Expected a JSON object."))
    name = _text(data.get("name"), MAX_NAME) or template_id
    description = _text(data.get("description"), MAX_DESCRIPTION)
    try:
        layout = lay.validate(data.get("layout"))
    except lay.LayoutError as err:
        return Template(template_id, name, description, builtin, None, str(err))
    return Template(template_id, name, description, builtin, layout)


def discover() -> dict[str, Template]:
    """All templates by id, built-in first. Custom files can't replace built-in ones.

    Files that can't be used at all (bad name, name clash) get an id that no
    template can have (``invalid:…``, ``conflict:…``), so every id stays unique."""
    found: dict[str, Template] = {}
    for root, builtin in ((builtin_dir(), True), (custom_dir(), False)):
        try:
            if not root.is_dir():
                continue
            files = sorted(p for p in root.iterdir() if p.suffix == ".json" and not p.name.startswith("."))
        except OSError as exc:
            found[f"unreadable:{root}"] = Template(
                f"unreadable:{root}", str(root), "", builtin, None,
                tr("The template folder can't be read ({error}).", error=exc.strerror or exc))
            continue
        for path in files:
            if not TEMPLATE_ID_RE.fullmatch(path.stem):
                found[f"invalid:{path.name}"] = Template(
                    f"invalid:{path.name}", path.name, "", builtin, None,
                    tr("File names may only use lowercase letters, digits, - and _ (max. 40)."))
            elif path.stem in found:
                found[f"conflict:{path.name}"] = Template(
                    f"conflict:{path.name}", path.name, "", builtin, None,
                    tr("A built-in template already has this name; rename the file."))
            else:
                found[path.stem] = _read(path, builtin)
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


def validate_new(data) -> tuple[str, str, bool]:
    """``(name, description, overwrite)`` of a save request."""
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
    return name.strip(), description.strip(), overwrite


def save(name: str, description: str, layout: dict, overwrite: bool) -> tuple[str, bool]:
    """Write a custom template; returns ``(id, replaced)``.

    Call inside ``write_transaction()``: the global write lock keeps two workers
    from writing the same file at once. The file is written to a temporary name
    and renamed, so readers never see half a template.
    """
    template_id = slug(name)
    existing = discover()
    current = existing.get(template_id)
    if current is not None and current.builtin:
        raise TemplateError(tr("A built-in template already has this name; choose another one."))
    folder = custom_dir()
    target = folder / f"{template_id}.json"
    replaced = target.exists()
    if replaced and not overwrite:
        raise FileExistsError(template_id)
    custom = sum(1 for t in existing.values() if not t.builtin)
    if not replaced and custom >= MAX_CUSTOM_TEMPLATES:
        raise TemplateError(tr("At most {n} templates can be saved.", n=MAX_CUSTOM_TEMPLATES))
    content = json.dumps({"name": name, "description": description, "layout": lay.validate(layout)},
                         ensure_ascii=False, indent=2) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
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
    return template_id, replaced


def delete(template_id: str) -> bool:
    """Remove a custom template file (call inside ``write_transaction()``)."""
    if not isinstance(template_id, str) or not TEMPLATE_ID_RE.fullmatch(template_id):
        return False
    if (builtin_dir() / f"{template_id}.json").exists():
        raise TemplateError(tr("Built-in templates can't be deleted."))
    try:
        (custom_dir() / f"{template_id}.json").unlink()
    except FileNotFoundError:
        return False
    return True
