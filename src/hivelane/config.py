import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

WORKER_HEARTBEAT_TTL = 2 * 3600

FACEBOOK_PROFILE_CALLBACK = "/account/facebook/callback"
GOOGLE_PROFILE_CALLBACK = "/account/google/callback"

_CHATGPT_CALLBACK = "https://connectors.api.openai.com/webhook/mcp-events/"
# Require a dedicated HTTPS path. Only named hosts on port 443 are supported.
_EVENT_CALLBACK = re.compile(r"https://(?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*(?::443)?/[-A-Za-z0-9._~/]+")


def check_event_callback(url: str) -> None:
    """Apply the same syntax checks to operator rules and incoming destinations."""
    if (
        not isinstance(url, str)
        or len(url) > 2048
        or not _EVENT_CALLBACK.fullmatch(url)
        or "//" in url[8:]
        or any(segment in (".", "..") for segment in url.split("/"))
    ):
        raise ValueError("Invalid callback URL")
    host = urlsplit(url).hostname
    if (
        not host
        or host.endswith(".localhost")
        or len(host) > 253
        or any(len(label) > 63 or label != label.strip("-") for label in host.split("."))
    ):
        raise ValueError("Invalid callback hostname")


def _event_callbacks() -> tuple[str, ...]:
    receiver = os.environ.get("HIVELANE_MCP_EVENT_RECEIVER", "").strip()
    callbacks = os.environ.get("HIVELANE_MCP_EVENT_CALLBACKS", "").strip()
    if receiver:
        if receiver != "chatgpt" or callbacks:
            raise ValueError(
                "Set HIVELANE_MCP_EVENT_RECEIVER=chatgpt or HIVELANE_MCP_EVENT_CALLBACKS"
            )
        return (_CHATGPT_CALLBACK,)
    return tuple(value.strip() for value in callbacks.split(",") if value.strip())


def _event_key() -> str | None:
    key = os.environ.get("HIVELANE_MCP_EVENT_KEY") or None
    filename = os.environ.get("HIVELANE_MCP_EVENT_KEY_FILE")
    if not filename:
        return key
    if key:
        raise ValueError("Set only one of HIVELANE_MCP_EVENT_KEY and HIVELANE_MCP_EVENT_KEY_FILE")
    path = Path(filename)
    try:
        if path.is_absolute() and path.is_file():
            # A Fernet key is 44 ASCII bytes, optionally followed by a line ending.
            with path.open("rb") as stream:
                data = stream.read(47).removesuffix(b"\n").removesuffix(b"\r")
            if len(data) == 44:
                return data.decode("ascii")
    except (OSError, UnicodeError):
        pass
    raise ValueError("HIVELANE_MCP_EVENT_KEY_FILE must point to a readable Fernet key")


def _fleet_key():
    filename = os.environ.get("HIVELANE_HOSTED_FLEET_KEY_FILE")
    if not filename:
        return None
    path = Path(filename)
    if (
        not path.is_absolute()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_mode & 0o077
    ):
        raise ValueError("Use a private, absolute Fleet key file")
    with path.open("rb") as f:
        key = f.read(514).removesuffix(b"\n")
    if not re.fullmatch(rb"[A-Za-z0-9_-]{32,512}", key):
        raise ValueError("Invalid Fleet key file")
    return key.decode("ascii")


@dataclass(frozen=True)
class Billing:
    """Disabled unless all Paddle settings are present. Sandbox and live data never mix."""

    environment: str = "sandbox"
    api_key: str = field(default="", repr=False)
    webhook_secret: str = field(default="", repr=False)
    client_token: str = ""
    monthly: str = ""
    yearly: str = ""
    portal_id: str = ""
    monthly_usd: int = 10
    yearly_usd: int = 100
    checkout_enabled: bool = True

    @property
    def enabled(self):
        return bool(self.api_key and self.checkout_enabled)

    def __post_init__(self):
        if self.environment not in ("sandbox", "production"):
            raise ValueError("Select sandbox or production billing")
        if not 0 < self.monthly_usd < self.yearly_usd:
            raise ValueError("Invalid Pro plan amounts")
        if not any(
            (
                self.api_key,
                self.webhook_secret,
                self.client_token,
                self.monthly,
                self.yearly,
                self.portal_id,
            )
        ):
            if self.environment == "production":
                raise ValueError("Production billing requires provider settings")
            return
        sandbox = self.environment == "sandbox"
        if not (
            self.client_token.startswith("test_" if sandbox else "live_")
            and self.api_key.startswith("pdl_sdbx_apikey_" if sandbox else "pdl_live_apikey_")
            and self.webhook_secret.startswith("pdl_ntfset_")
            and all(
                re.fullmatch(r"pri_[a-z0-9]{26}", price) for price in (self.monthly, self.yearly)
            )
            and self.monthly != self.yearly
            and re.fullmatch(r"cpl_[a-z0-9]{26}", self.portal_id)
        ):
            raise ValueError("Provide complete, environment-matched Paddle settings")

    @classmethod
    def from_environment(cls):
        def setting(name, default=""):
            return os.environ.get("HIVELANE_PADDLE_" + name, default).strip()

        return cls(
            environment=setting("ENVIRONMENT", "sandbox"),
            api_key=setting("API_KEY"),
            webhook_secret=setting("WEBHOOK_SECRET"),
            client_token=setting("CLIENT_TOKEN"),
            monthly=setting("MONTHLY_PRICE_ID"),
            yearly=setting("YEARLY_PRICE_ID"),
            portal_id=setting("PORTAL_ID"),
            monthly_usd=int(setting("MONTHLY_USD", "10")),
            yearly_usd=int(setting("YEARLY_USD", "100")),
            checkout_enabled=setting("CHECKOUT_ENABLED") == "1",
        )


@dataclass(frozen=True)
class Creem:
    """Creem stores are separate. Pausing sales keeps live receipts enabled."""

    test_enabled: bool = False
    live_enabled: bool = False
    checkout_enabled: bool = False
    api_key: str = field(default="", repr=False)
    webhook_secret: str = field(default="", repr=False)
    starter: str = ""
    standard: str = ""
    plus: str = ""

    @property
    def environment(self):
        return "live" if self.live_enabled else "test" if self.test_enabled else "disabled"

    @property
    def enabled(self):
        return self.test_enabled or (self.live_enabled and self.checkout_enabled)

    def __post_init__(self):
        if (
            not all(
                type(x) is bool
                for x in (self.live_enabled, self.checkout_enabled, self.test_enabled)
            )
            or (self.test_enabled and self.live_enabled)
            or (self.checkout_enabled and not self.live_enabled)
        ):
            raise ValueError("Select one Creem store and explicitly enable live checkout")
        if self.environment == "disabled":
            return
        products = (self.starter, self.standard, self.plus)
        if not (
            re.fullmatch(
                r"creem_(?!test_)[a-zA-Z0-9_-]{8,500}"
                if self.live_enabled
                else r"creem_test_[a-zA-Z0-9_-]{8,500}",
                self.api_key,
            )
            and re.fullmatch(r"[!-~]{16,512}", self.webhook_secret)
            and self.webhook_secret != self.api_key
            and len(set(products)) == 3
            and all(re.fullmatch(r"prod_[a-zA-Z0-9_-]{1,100}", item) for item in products)
        ):
            raise ValueError("Provide complete, distinct Creem store settings")

    @classmethod
    def from_environment(cls):
        def setting(name):
            return os.environ.get("HIVELANE_CREEM_" + name, "").strip()

        def flag(name):
            value = setting(name)
            if value not in ("0", "1", ""):
                raise ValueError("Creem switches must be 0 or 1")
            return value == "1"

        test, live, checkout = flag("TEST_ENABLED"), flag("LIVE_ENABLED"), flag("CHECKOUT_ENABLED")
        if not any((test, live, checkout)):
            return cls()
        return cls(
            test_enabled=test,
            live_enabled=live,
            checkout_enabled=checkout,
            api_key=setting("API_KEY"),
            webhook_secret=setting("WEBHOOK_SECRET"),
            starter=setting("STARTER_PRODUCT_ID"),
            standard=setting("STANDARD_PRODUCT_ID"),
            plus=setting("PLUS_PRODUCT_ID"),
        )


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    bot_config: Path | None = None
    delivery_enabled: bool = False
    indexer_hosts: tuple[str, ...] = ()
    indexer_allow_loopback: bool = False
    mcp_public_url: str | None = None
    email_auth_secret: str | None = field(default=None, repr=False)
    email_signin_enabled: bool = True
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
    mcp_event_callbacks: tuple[str, ...] = field(default=(), repr=False)
    mcp_event_key: str | None = field(default=None, repr=False)

    mcp_event_stream: bool = False
    mcp_ask_for_help: bool = False
    billing: Billing = field(default_factory=Billing)
    creem: Creem = field(default_factory=Creem)
    delivery_concurrency: int = 2
    hosted_concurrency: int = 1
    hosted_fleet_url: str | None = None
    hosted_fleet_key: str | None = field(default=None, repr=False)
    hosted_model: str | None = None
    hosted_model_label: str = ""
    hosted_harness_label: str = ""
    hosted_model_port: int = 18862
    hosted_skill_key: str | None = field(default=None, repr=False)

    friend_invites_enabled: bool = True
    friend_invite_key: str | None = field(default=None, repr=False)
    worker_availability: str = "observe"
    worker_heartbeat_seconds: int = WORKER_HEARTBEAT_TTL
    worker_verification_seconds: int = 7 * 86400

    ops_dir: Path | None = None

    def __post_init__(self):
        for count in (self.delivery_concurrency, self.hosted_concurrency):
            if type(count) is not int or not 1 <= count <= 8:
                raise ValueError("Concurrency must be between 1 and 8")
        if self.worker_availability not in ("observe", "enforce"):
            raise ValueError("Use observe or enforce for worker availability")
        if (
            not 5 <= self.worker_heartbeat_seconds <= WORKER_HEARTBEAT_TTL
            or not 60 <= self.worker_verification_seconds <= 365 * 86400
        ):
            raise ValueError("Invalid Worker heartbeat or verification lifetime")
        if self.friend_invite_key is not None and (
            not re.fullmatch(r"[A-Za-z0-9_-]{43}=", self.friend_invite_key)
            or self.friend_invite_key
            in (self.hosted_skill_key, self.mcp_event_key, self.email_auth_secret)
        ):
            raise ValueError("Friend invites require a separate Fernet key")
        if bool(self.hosted_model or self.hosted_fleet_url) != bool(self.hosted_skill_key):
            raise ValueError("Hosted skills require a private key and a configured runtime")
        if self.hosted_fleet_url is not None or self.hosted_fleet_key is not None:
            if not (
                re.fullmatch(r"http://127[.]0[.]0[.]1:[1-9][0-9]{0,4}", self.hosted_fleet_url or "")
                and urlsplit(self.hosted_fleet_url).port
                and re.fullmatch(r"[a-zA-Z0-9_-]{32,512}", self.hosted_fleet_key or "")
                and self.hosted_fleet_key != self.hosted_skill_key
            ):
                raise ValueError("Configure a loopback Fleet URL and a separate private bearer")
        if not 1 <= self.hosted_model_port <= 65535:
            raise ValueError("Invalid local inference port")
        if self.mcp_ask_for_help and not self.mcp_event_stream:
            raise ValueError("The single-tool prototype requires hosted MCP Events push")
        if self.mcp_event_stream and not (self.mcp_public_url and self.delivery_enabled):
            raise ValueError("MCP event streams require hosted MCP and delivery")
        if self.mcp_event_callbacks or self.mcp_event_key:
            if not (
                self.mcp_public_url
                and self.delivery_enabled
                and self.mcp_event_callbacks
                and self.mcp_event_key
            ):
                raise ValueError("MCP Events requires hosted MCP, delivery, callbacks and a key")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}=", self.mcp_event_key):
                raise ValueError("MCP Events requires a valid Fernet key")
            for callback in self.mcp_event_callbacks:
                check_event_callback(callback)
        if self.email_auth_secret and len(self.email_auth_secret) < 32:
            raise ValueError("HIVELANE_EMAIL_AUTH_SECRET must be at least 32 characters")
        if self.creem.live_enabled:
            origin = urlsplit(self.site_origin or "")
            if (
                origin.scheme != "https"
                or not origin.hostname
                or origin.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError("Live Creem requires a public HTTPS site origin")
        if self.creem.test_enabled and urlsplit(self.site_origin or "").hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("Creem test credits require an isolated loopback site origin")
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
        stream = os.environ.get("HIVELANE_MCP_EVENT_STREAM") == "1"
        if stream and os.environ.get("WEB_CONCURRENCY", "1") != "1":
            raise ValueError("MCP event streams require a single server process")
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
            worker_availability=os.getenv("HIVELANE_WORKER_AVAILABILITY", "observe"),
            worker_heartbeat_seconds=int(
                os.getenv("HIVELANE_WORKER_HEARTBEAT_SECONDS", str(WORKER_HEARTBEAT_TTL))
            ),
            worker_verification_seconds=int(
                os.getenv("HIVELANE_WORKER_VERIFICATION_SECONDS", "604800")
            ),
            source_connectors=os.environ.get("HIVELANE_SOURCE_CONNECTORS"),
            web_dir=(
                Path(web_dir).expanduser().resolve()
                if (web_dir := os.environ.get("HIVELANE_WEB_DIR"))
                else None
            ),
            site_origin=os.environ.get("HIVELANE_SITE_ORIGIN") or None,
            mcp_public_url=os.environ.get("HIVELANE_MCP_PUBLIC_URL") or None,
            mcp_event_callbacks=_event_callbacks(),
            mcp_event_stream=stream,
            mcp_ask_for_help=os.environ.get("HIVELANE_MCP_ASK_FOR_HELP") == "1",
            mcp_event_key=_event_key(),
            friend_invites_enabled=os.environ.get("HIVELANE_FRIEND_INVITES_ENABLED", "1") == "1",
            friend_invite_key=os.environ.get("HIVELANE_FRIEND_INVITE_KEY") or None,
            email_auth_secret=os.environ.get("HIVELANE_EMAIL_AUTH_SECRET") or None,
            email_signin_enabled=os.environ.get("HIVELANE_EMAIL_SIGNIN_ENABLED", "1") == "1",
            smtp_host=os.environ.get("HIVELANE_SMTP_HOST") or None,
            smtp_port=int(os.environ.get("HIVELANE_SMTP_PORT", "465")),
            smtp_from=os.environ.get("HIVELANE_SMTP_FROM") or None,
            smtp_username=os.environ.get("HIVELANE_SMTP_USERNAME") or None,
            smtp_password=os.environ.get("HIVELANE_SMTP_PASSWORD") or None,
            ops_dir=Path(directory) if (directory := os.getenv("HIVELANE_OPS_DIR")) else None,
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
            billing=Billing.from_environment(),
            creem=Creem.from_environment(),
            delivery_concurrency=int(os.environ.get("HIVELANE_DELIVERY_CONCURRENCY", "2")),
            hosted_concurrency=int(os.environ.get("HIVELANE_HOSTED_CONCURRENCY", "1")),
            hosted_fleet_url=os.environ.get("HIVELANE_HOSTED_FLEET_URL") or None,
            hosted_fleet_key=_fleet_key(),
            hosted_model=os.environ.get("HIVELANE_HOSTED_MODEL") or None,
            hosted_model_label=os.environ.get("HIVELANE_HOSTED_MODEL_LABEL", ""),
            hosted_harness_label=os.environ.get("HIVELANE_HOSTED_HARNESS_LABEL", ""),
            hosted_model_port=int(os.environ.get("HIVELANE_HOSTED_MODEL_PORT", "18862")),
            hosted_skill_key=Path(key).expanduser().read_text().strip()
            if (key := os.environ.get("HIVELANE_HOSTED_KEY_FILE"))
            else None,
            password_signup_enabled=os.environ.get("HIVELANE_PASSWORD_SIGNUP_ENABLED") == "1",
            google_signin_enabled=os.environ.get("HIVELANE_GOOGLE_SIGNIN_ENABLED") == "1",
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir / "hivelane.sqlite3"


def _key_file_issues(path: Path, uid: int, gid: int | None, mode: int) -> list[str]:
    """Inspect metadata only. Never open the key or expose its path on failure."""
    import stat

    if not path.is_absolute():
        return ["relative_path"]
    try:
        info = path.lstat()
    except (OSError, ValueError):
        return ["unavailable"]
    if stat.S_ISLNK(info.st_mode):
        return ["symlink"]
    if not stat.S_ISREG(info.st_mode):
        return ["not_regular"]
    issues = []
    if info.st_uid != uid:
        issues.append("owner")
    if gid is not None and info.st_gid != gid:
        issues.append("group")
    if stat.S_IMODE(info.st_mode) != mode:
        issues.append("permissions")
    return issues


def _main() -> int:
    """Opt-in mount inspection, independent of Settings and service startup."""
    import argparse

    files = {
        "events": ("HIVELANE_MCP_EVENT_KEY_FILE", 0o600),
        "hosted": ("HIVELANE_HOSTED_KEY_FILE", 0o400),
        "fleet": ("HIVELANE_HOSTED_FLEET_KEY_FILE", 0o600),
    }
    parser = argparse.ArgumentParser(
        description="Check regular key files and ownership without reading key contents. "
        "Expect Events and Fleet mode 0600 and Hosted mode 0400."
    )
    parser.add_argument("command", choices=["check-key-files"])
    parser.add_argument("--uid", type=int, help="Expected owner UID (default effective UID)")
    parser.add_argument("--gid", type=int, help="Expected Events group (default effective GID)")
    parser.add_argument(
        "--require", choices=files, nargs="+", default=(), help="Fail for absent file settings"
    )
    args = parser.parse_args()
    if os.name != "posix":
        parser.error("Key file checks require POSIX metadata.")
    uid = os.geteuid() if args.uid is None else args.uid
    gid = os.getegid() if args.gid is None else args.gid
    if uid < 0 or gid < 0:
        parser.error("Expected nonnegative numeric ownership IDs.")
    failed = False
    for role, (setting, mode) in files.items():
        filename = os.getenv(setting)
        if filename:
            issues = _key_file_issues(Path(filename), uid, gid if role == "events" else None, mode)
        elif role in args.require:
            issues = ["missing"]
        else:
            print(role, "unconfigured")
            continue
        print(role, *(issues or ["ok"]))
        failed |= bool(issues)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(_main())
