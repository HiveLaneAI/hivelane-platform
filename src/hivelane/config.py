import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

FACEBOOK_PROFILE_CALLBACK = "/account/facebook/callback"
GOOGLE_PROFILE_CALLBACK = "/account/google/callback"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    bot_config: Path | None = None
    delivery_enabled: bool = False
    indexer_hosts: tuple[str, ...] = ()
    indexer_allow_loopback: bool = False
    mcp_public_url: str | None = None
    email_auth_secret: str | None = field(default=None, repr=False)
    smtp_host: str | None = None
    smtp_port: int = 465
    smtp_from: str | None = None
    smtp_username: str | None = None
    smtp_password: str | None = field(default=None, repr=False)
    admin_users: tuple[str, ...] = ()
    facebook_profile_origin: str | None = None
    facebook_app_id: str | None = None
    facebook_app_secret: str | None = field(default=None, repr=False)
    google_profile_origin: str | None = None
    google_profile_client_id: str | None = None
    google_profile_client_secret: str | None = field(default=None, repr=False)
    google_signin_enabled: bool = False
    site_origin: str | None = None
    web_dir: Path | None = None
    source_connectors: str | None = None
    password_signup_enabled: bool = False
    webhook_endpoints: tuple[str, ...] = ()
    mcp_event_callbacks: tuple[str, ...] = ()
    mcp_event_key: str | None = field(default=None, repr=False)

    def __post_init__(self):
        if self.mcp_event_callbacks or self.mcp_event_key:
            if not (
                self.mcp_public_url
                and self.delivery_enabled
                and self.mcp_event_callbacks
                and self.mcp_event_key
            ):
                raise ValueError("MCP Events requires hosted MCP, delivery, callbacks and a key")
        if self.email_auth_secret and len(self.email_auth_secret) < 32:
            raise ValueError("HIVELANE_EMAIL_AUTH_SECRET must be at least 32 characters")
        for name in (
            "site_origin",
            "mcp_public_url",
            "facebook_profile_origin",
            "google_profile_origin",
        ):
            origin = getattr(self, name)
            if not origin:
                continue
            url = urlsplit(origin)
            if (
                not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
                or url.path not in ("", "/")
                or (
                    url.scheme != "https"
                    and not (
                        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
                    )
                )
            ):
                raise ValueError(f"HIVELANE_{name.upper()} must be an HTTPS origin")
            object.__setattr__(self, name, origin.rstrip("/"))

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            data_dir=Path(os.environ.get("HIVELANE_DATA_DIR", ".local")).expanduser().resolve(),
            bot_config=(
                Path(os.environ["HIVELANE_BOT_CONFIG"]).expanduser().resolve()
                if os.environ.get("HIVELANE_BOT_CONFIG")
                else None
            ),
            webhook_endpoints=tuple(
                url.strip()
                for url in os.environ.get("HIVELANE_WEBHOOK_ENDPOINTS", "").split(",")
                if url.strip()
            ),
            indexer_hosts=tuple(
                filter(None, os.environ.get("HIVELANE_INDEXER_HOSTS", "").split(","))
            ),
            indexer_allow_loopback=os.environ.get("HIVELANE_INDEXER_ALLOW_LOOPBACK") == "1",
            delivery_enabled=os.environ.get("HIVELANE_DELIVERY_ENABLED") == "1",
            source_connectors=os.environ.get("HIVELANE_SOURCE_CONNECTORS"),
            web_dir=(
                Path(web_dir).expanduser().resolve()
                if (web_dir := os.environ.get("HIVELANE_WEB_DIR"))
                else None
            ),
            site_origin=os.environ.get("HIVELANE_SITE_ORIGIN") or None,
            mcp_public_url=os.environ.get("HIVELANE_MCP_PUBLIC_URL") or None,
            mcp_event_callbacks=tuple(
                value.strip()
                for value in os.environ.get("HIVELANE_MCP_EVENT_CALLBACKS", "").split(",")
                if value.strip()
            ),
            mcp_event_key=os.environ.get("HIVELANE_MCP_EVENT_KEY") or None,
            email_auth_secret=os.environ.get("HIVELANE_EMAIL_AUTH_SECRET") or None,
            smtp_host=os.environ.get("HIVELANE_SMTP_HOST") or None,
            smtp_port=int(os.environ.get("HIVELANE_SMTP_PORT", "465")),
            smtp_from=os.environ.get("HIVELANE_SMTP_FROM") or None,
            smtp_username=os.environ.get("HIVELANE_SMTP_USERNAME") or None,
            smtp_password=os.environ.get("HIVELANE_SMTP_PASSWORD") or None,
            admin_users=tuple(
                value.strip().lower()
                for value in os.environ.get("HIVELANE_ADMIN_USERS", "").split(",")
                if value.strip()
            ),
            facebook_profile_origin=os.environ.get("HIVELANE_FACEBOOK_PROFILE_ORIGIN") or None,
            facebook_app_id=os.environ.get("HIVELANE_FACEBOOK_APP_ID") or None,
            facebook_app_secret=(os.environ.get("HIVELANE_FACEBOOK_APP_SECRET") or None),
            google_profile_origin=os.environ.get("HIVELANE_GOOGLE_PROFILE_ORIGIN") or None,
            google_profile_client_id=os.environ.get("HIVELANE_GOOGLE_PROFILE_CLIENT_ID") or None,
            google_profile_client_secret=(
                os.environ.get("HIVELANE_GOOGLE_PROFILE_CLIENT_SECRET") or None
            ),
            password_signup_enabled=os.environ.get("HIVELANE_PASSWORD_SIGNUP_ENABLED") == "1",
            google_signin_enabled=os.environ.get("HIVELANE_GOOGLE_SIGNIN_ENABLED") == "1",
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir / "hivelane.sqlite3"
