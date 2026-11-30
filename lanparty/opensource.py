"""The open-source software the app is built on, for the /open-source page.

Every Python package the app installs (``requirements.txt`` and, in Docker,
``docker/requirements-docker.txt``, with their dependencies) must be listed:
``tests/test_footer_pages.py`` walks the installed dependencies and fails on a
missing one. No version numbers: the page is public, and exact versions only
help someone looking for a vulnerable one.
"""

REPOSITORY = "https://github.com/its-Marvin/lan-party-seat-selection"
APP_LICENSE = "MIT"

# use: what it is used for (translated in the browser: web, database, server, runtime, image)
COMPONENTS = (
    {"name": "Python", "package": None, "license": "PSF-2.0", "use": "runtime",
     "url": "https://www.python.org/"},
    {"name": "SQLite", "package": None, "license": "Public domain", "use": "database",
     "url": "https://sqlite.org/"},
    {"name": "Flask", "package": "flask", "license": "BSD-3-Clause", "use": "web",
     "url": "https://flask.palletsprojects.com/"},
    {"name": "Werkzeug", "package": "werkzeug", "license": "BSD-3-Clause", "use": "web",
     "url": "https://werkzeug.palletsprojects.com/"},
    {"name": "Jinja", "package": "jinja2", "license": "BSD-3-Clause", "use": "web",
     "url": "https://jinja.palletsprojects.com/"},
    {"name": "MarkupSafe", "package": "markupsafe", "license": "BSD-3-Clause", "use": "web",
     "url": "https://markupsafe.palletsprojects.com/"},
    {"name": "ItsDangerous", "package": "itsdangerous", "license": "BSD-3-Clause", "use": "web",
     "url": "https://itsdangerous.palletsprojects.com/"},
    {"name": "Click", "package": "click", "license": "BSD-3-Clause", "use": "web",
     "url": "https://click.palletsprojects.com/"},
    {"name": "Blinker", "package": "blinker", "license": "MIT", "use": "web",
     "url": "https://blinker.readthedocs.io/"},
    {"name": "Psycopg", "package": "psycopg", "license": "LGPL-3.0-only", "use": "database",
     "url": "https://www.psycopg.org/"},
    # the binary wheel bundles libpq, OpenSSL and further libraries under their own licenses
    {"name": "psycopg-binary", "package": "psycopg-binary", "license": "LGPL-3.0-only", "use": "database",
     "url": "https://www.psycopg.org/"},
    {"name": "typing_extensions", "package": "typing-extensions", "license": "PSF-2.0", "use": "runtime",
     "url": "https://github.com/python/typing_extensions"},
    {"name": "Gunicorn", "package": "gunicorn", "license": "MIT", "use": "server",
     "url": "https://gunicorn.org/"},
    {"name": "PostgreSQL", "package": None, "license": "PostgreSQL", "use": "database",
     "url": "https://www.postgresql.org/"},
    {"name": "Debian", "package": None, "license": "DFSG", "use": "image",
     "url": "https://www.debian.org/"},
)
USES = ("runtime", "database", "web", "server", "image")
