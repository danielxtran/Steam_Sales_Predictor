import ssl

import pytest

from collector.settings import (
    PROJECT_ROOT,
    MissingDatabaseURL,
    engine,
    resolve_database_url,
)


@pytest.mark.parametrize("url", [None, "", "   "])
def test_missing_url_is_an_error_that_says_how_to_set_it(url):
    with pytest.raises(MissingDatabaseURL, match="DATABASE_URL is not set") as exc:
        resolve_database_url(url)
    assert ".env" in str(exc.value) and "$env:DATABASE_URL" in str(exc.value)


def test_relative_sqlite_path_is_anchored_to_project_root():
    url, args = resolve_database_url("sqlite:///data/v2.db")
    assert url == f"sqlite:///{(PROJECT_ROOT / 'data' / 'v2.db').as_posix()}"
    assert args == {}


def test_other_sqlite_urls_are_unchanged(tmp_path):
    absolute = f"sqlite:///{tmp_path.as_posix()}/x.db"
    assert resolve_database_url(absolute) == (absolute, {})
    assert resolve_database_url("sqlite://") == ("sqlite://", {})


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+pg8000"])
def test_postgres_urls_use_pg8000_with_checked_ssl(scheme):
    url, args = resolve_database_url(f"{scheme}://user:secret@host/db?sslmode=require&channel_binding=require")

    assert url == "postgresql+pg8000://user:secret@host/db"   # libpq-only options removed
    context = args["ssl_context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname


def test_postgres_without_sslmode_still_requires_ssl():
    url, args = resolve_database_url("postgresql://user:secret@host:5432/db")
    assert url == "postgresql+pg8000://user:secret@host:5432/db"
    assert isinstance(args["ssl_context"], ssl.SSLContext)


def test_sslmode_disable_and_prefer():
    assert resolve_database_url("postgresql://u:p@localhost/db?sslmode=disable")[1] == {"ssl_context": False}
    assert resolve_database_url("postgresql://u:p@localhost/db?sslmode=prefer")[1] == {"ssl_context": None}


def test_other_query_options_are_kept():
    url, _ = resolve_database_url("postgresql://u:p@host/db?sslmode=require&application_name=collector")
    assert url == "postgresql+pg8000://u:p@host/db?application_name=collector"


def test_engine_replaces_connections_the_database_closed():
    # Neon suspends after 5 idle minutes and drops connections; pre-ping reconnects.
    assert engine.pool._pre_ping
