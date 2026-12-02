from core.db_url import normalise_database_url


def test_neon_style_url_is_converted():
    url = "postgresql://user:pw@ep-x.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert normalise_database_url(url) == (
        "postgresql+asyncpg://user:pw@ep-x.us-east-2.aws.neon.tech/neondb?ssl=require"
    )


def test_postgres_scheme_alias_is_converted():
    assert normalise_database_url("postgres://u:p@h:5432/d") == "postgresql+asyncpg://u:p@h:5432/d"


def test_already_asyncpg_url_is_unchanged():
    url = "postgresql+asyncpg://u:p@db:5432/sara_ai"
    assert normalise_database_url(url) == url


def test_explicit_ssl_wins_over_sslmode():
    url = "postgresql://u:p@h/d?sslmode=disable&ssl=require"
    assert normalise_database_url(url) == "postgresql+asyncpg://u:p@h/d?ssl=require"


def test_sqlite_and_empty_are_untouched():
    assert normalise_database_url("sqlite+aiosqlite:///./x.db") == "sqlite+aiosqlite:///./x.db"
    assert normalise_database_url("") == ""
