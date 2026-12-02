"""Normalise PostgreSQL connection URLs for SQLAlchemy's asyncpg driver.

Hosted providers (Neon, Render, Supabase, ...) hand out URLs such as
``postgresql://user:pass@host/db?sslmode=require&channel_binding=require``.
SQLAlchemy's asyncpg driver needs the ``postgresql+asyncpg`` scheme and does not
understand libpq-only options like ``sslmode`` or ``channel_binding``, so they are
translated or dropped here. Non-PostgreSQL URLs (for example SQLite in development
and tests) are returned unchanged.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_LIBPQ_ONLY = {"channel_binding"}


def normalise_database_url(url: str) -> str:
    if not url:
        return url

    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in {"postgres", "postgresql"}:
        scheme = "postgresql+asyncpg"
    elif scheme != "postgresql+asyncpg":
        return url

    pairs = parse_qsl(parts.query, keep_blank_values=True)
    has_ssl = any(key == "ssl" for key, _ in pairs)

    query: list[tuple[str, str]] = []
    for key, value in pairs:
        if key in _LIBPQ_ONLY:
            continue
        if key == "sslmode":
            if not has_ssl:
                query.append(("ssl", value))
            continue
        query.append((key, value))

    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
