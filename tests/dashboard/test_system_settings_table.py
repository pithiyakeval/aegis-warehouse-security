"""The System settings table: every setting names its environment variable, and no secret value
is ever shown (secrets are the Settings fields declared with repr=False)."""
from dataclasses import fields

from aegis.core.config import Settings
from aegis.interfaces.dashboard.workspaces.system_settings import ENV_NAME, configuration_rows

SECRETS = {
    "AEGIS_API_KEY": "o" * 40,
    "AEGIS_API_READ_KEY": "r" * 40,
    "TURSO_DATABASE_URL": "libsql://example.turso.io",
    "TURSO_AUTH_TOKEN": "turso-token-value-not-real",
    "GROQ_API_KEY": "groq-key-value-not-real",
    "GEMINI_API_KEY": "gemini-key-value-not-real",
    "AEGIS_OLLAMA_API_KEY": "ollama-key-value-not-real",
}


def test_every_setting_names_its_environment_variable():
    assert {f.name for f in fields(Settings)} - ENV_NAME.keys() == set()


def test_secret_values_are_never_shown_only_whether_they_are_set():
    table = configuration_rows(Settings.from_env(SECRETS))
    text = table.to_string()
    for name, value in SECRETS.items():
        if name != "TURSO_DATABASE_URL":                  # the URL is not a secret (it cannot hold the token)
            assert value not in text, name
    hidden = {f.name for f in fields(Settings) if not f.repr}
    shown = dict(zip(table["Setting"], table["Value"], strict=True))
    assert hidden >= {"api_key", "api_read_key", "turso_auth_token", "groq_api_key", "gemini_api_key",
                      "ollama_api_key"}
    assert all(shown[name] == "set (hidden)" for name in hidden)
