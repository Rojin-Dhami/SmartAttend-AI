"""Create Supabase clients from environment variables or Streamlit secrets."""

import os
from urllib.parse import urlsplit

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from supabase import Client, create_client


def read_secret(section: str, key: str) -> str:
    try:
        return str(st.secrets[section][key]).strip()
    except (StreamlitSecretNotFoundError, KeyError):
        return ""


def _project_settings() -> tuple[str, str]:
    url = os.getenv("SUPABASE_URL", "").strip() or read_secret("supabase", "url")
    key = os.getenv("SUPABASE_KEY", "").strip() or read_secret("supabase", "key")
    return url, key


def get_supabase_client() -> tuple[Client | None, str | None]:
    """Return a user-scoped client; login attaches the user's access token."""
    url, key = _project_settings()
    if not url or not key:
        return None, (
            "Supabase is not configured. Set SUPABASE_URL and SUPABASE_KEY, "
            "or add [supabase] url and key to .streamlit/secrets.toml."
        )

    parsed_url = urlsplit(url)
    if parsed_url.scheme not in {"https", "http"} or not parsed_url.netloc:
        return None, "SUPABASE_URL must be a valid http or https project URL."
    return create_client(url, key), None


def get_supabase_admin_client() -> tuple[Client | None, str | None]:
    """Return a server-only client for Supabase Auth Admin API operations."""
    url, _ = _project_settings()
    service_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not service_key:
        service_key = read_secret("supabase_admin", "service_role_key")
    if not url or not service_key:
        return None, (
            "Admin User Management needs SUPABASE_SERVICE_ROLE_KEY on the server "
            "to list registered accounts and manage Auth access, or "
            "[supabase_admin] service_role_key in Streamlit secrets."
        )

    parsed_url = urlsplit(url)
    if parsed_url.scheme not in {"https", "http"} or not parsed_url.netloc:
        return None, "SUPABASE_URL must be a valid http or https project URL."
    return create_client(url, service_key), None
