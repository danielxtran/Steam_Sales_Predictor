import os
import ssl
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")

STEAM_API_KEY: str = os.getenv("STEAM_API_KEY", "")
ITAD_API_KEY: str = os.getenv("ITAD_API_KEY", "")

MISSING_URL_HELP = """DATABASE_URL is not set, so there is no database to use.
Set it in one of these ways (see .env.example):
  - add a line to .env:     DATABASE_URL=sqlite:///data/v2.db   (local copy)
                       or:  DATABASE_URL=postgresql://...       (Neon, from its dashboard)
  - for one PowerShell window:  $env:DATABASE_URL = "sqlite:///data/v2.db"
  - in GitHub Actions: the DATABASE_URL repository secret"""

# libpq connection options that Neon puts in its URLs. pg8000 doesn't accept them as
# keyword arguments, so they are removed from the URL and turned into an SSL setting.
_LIBPQ_SSL_OPTIONS = ("sslmode", "channel_binding")


class MissingDatabaseURL(RuntimeError):
    pass


def resolve_database_url(url: str | None) -> tuple[str, dict]:
    """
    Return the SQLAlchemy URL to use and the extra arguments for the database driver.

    - An empty or missing URL is an error: there is no silent default database.
    - Plain postgresql:// and postgres:// URLs (as Neon gives them) use the pure-Python
      pg8000 driver. Their sslmode is turned into an ssl_context: SSL with certificate
      checks unless sslmode=disable (allow/prefer try SSL without checks, as pg8000 does).
    - Relative SQLite paths are anchored to the project root so they resolve to the same
      file no matter which directory the code is run from (e.g. notebooks/).
    """
    if not url or not url.strip():
        raise MissingDatabaseURL(MISSING_URL_HELP)
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    parsed = make_url(url)
    connect_args: dict = {}
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+pg8000")
    if parsed.drivername == "postgresql+pg8000":
        sslmode = parsed.query.get("sslmode", "require")
        parsed = parsed.difference_update_query(_LIBPQ_SSL_OPTIONS)
        connect_args["ssl_context"] = _ssl_context(sslmode)
    if parsed.get_backend_name() == "sqlite" and parsed.database and parsed.database != ":memory:":
        path = Path(parsed.database)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
            path.parent.mkdir(exist_ok=True)
            parsed = parsed.set(database=path.as_posix())
    return parsed.render_as_string(hide_password=False), connect_args


def _ssl_context(sslmode: str) -> ssl.SSLContext | bool | None:
    if sslmode == "disable":
        return False   # plain connection, e.g. a local Postgres without SSL
    if sslmode in ("allow", "prefer"):
        return None    # pg8000's default: try SSL without checking the certificate
    # require / verify-ca / verify-full: SSL with the certificate checked against the
    # system's trusted authorities (Neon uses a public certificate).
    return ssl.create_default_context()


try:
    DATABASE_URL, CONNECT_ARGS = resolve_database_url(os.getenv("DATABASE_URL"))
except MissingDatabaseURL as exc:
    raise SystemExit(str(exc)) from None

# Neon's free tier suspends the database after 5 idle minutes and closes open connections.
# pool_pre_ping checks a pooled connection before reusing it and reconnects if it was closed,
# so a job that waits a long time between queries doesn't crash on its next one.
engine = create_engine(DATABASE_URL, echo=False, pool_pre_ping=True, connect_args=CONNECT_ARGS)
# Jobs commit often (every batch) and keep using the rows they loaded. Without
# expire_on_commit=False, every commit would make the next access re-read each row,
# one query per row, which is slow over the network to Neon.
Session = sessionmaker(bind=engine, expire_on_commit=False)
