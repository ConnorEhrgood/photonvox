from __future__ import annotations

import base64
import binascii
import uuid
from typing import Dict, FrozenSet, List, Literal, Optional
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def ws_origin(url: str) -> Optional[str]:
    """`wss://host[:port]` of a WebSocket URL, lower case, the default port left out; None for anything else. How a gateway is told apart in
    GATEWAY_PINS (the web app's `wsOrigin` does the same for the browser's list)."""
    try:
        u = urlsplit(url.strip())
        host, port = (u.hostname or ""), u.port
    except ValueError:
        return None
    if u.scheme.lower() != "wss" or not host:
        return None
    host = f"[{host}]" if ":" in host else host
    return f"wss://{host}" if port in (None, 443) else f"wss://{host}:{port}"


def spki_pin_ok(pin: str) -> bool:
    """A standard-base64 SHA-256 of a certificate's public key (44 characters, OkHttp's `sha256/` form without the prefix)."""
    try:
        return len(pin) == 44 and len(base64.b64decode(pin, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


# The kinds of records RETENTION_DELETE may name (app/retention.py).
RETENTION_KINDS = frozenset({"911-calls", "911-confirmations", "911-mail", "alert-mail"})
# What PHONE_BUTTONS_ENGINE may name (app/buttons/rules.py `Engine`).
BUTTON_ENGINE = frozenset({"pickup", "intercom"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Three database logins (the same split as the sister products): the OWNER runs migrations and nothing else; the API connects as `vox_app`,
    # to which row-level security applies; the worker and the few cross-organization paths (the directory sync, resolving a first sign-in)
    # connect as `vox_system`. Empty `migrate_database_url`: the same as `database_url` (development). Empty `system_database_url`: the same again.
    database_url: str = "postgresql+psycopg://vox_app:vox_app@localhost:5432/photonvox"
    system_database_url: str = ""
    migrate_database_url: str = ""
    # The passwords migration 0001 gives the two login roles. Empty: the role is created without a login (and must be given one by hand).
    app_db_password: str = ""
    system_db_password: str = ""

    # OIDC (PhotonID, Zitadel). PhotonVox never sees passwords; it verifies tokens issued by id.photonind.com. Tokens carry identity only.
    oidc_issuer: str = ""
    oidc_audience: str = ""
    oidc_jwks_url: str = ""  # defaults to {issuer}/oauth/v2/keys
    oidc_algorithms: str = "RS256"
    # Browser origins allowed to call the API (the web app). Comma separated; empty = none. Development: http://localhost:5183.
    cors_origins: str = ""

    # The PhotonID directory (organizations, sites, people, access). Our copy is read-only and kept by notify-then-pull.
    directory_url: str = ""                 # https://api.account.photonind.com
    directory_product: str = "vox"          # our key in the directory
    directory_client_id: str = ""
    directory_client_secret: str = ""
    # The secret the directory signs its data-free notices with (a separate secret from the client one). Two values may be listed during
    # rotation, comma separated: a notice is accepted if either matches.
    directory_notice_secret: str = ""
    directory_pull_every_s: int = 300       # a lost notice delays a change by at most this long, never loses it
    directory_resolve_timeout_s: float = 3.0
    directory_timeout_s: float = 10.0

    # PhotonVox's own web app's PhotonID client id: a token issued to any other app (the PhotonID account app, for the home dashboard) is
    # accepted on GET /v1/summary only, and refused everywhere else. Empty: not checked (development).
    oidc_web_client_id: str = ""
    # PhotonVox's native apps' PhotonID client ids (the Android app), comma separated. A token from one of them is accepted on the few routes in
    # deps.APP_ROUTES only (its own enrollment), and refused everywhere else. Empty: no native app can sign in with PhotonID (the pairing code
    # still works).
    oidc_app_client_ids: str = ""
    # The home dashboard's origin(s): CORS on GET /v1/summary only (comma separated).
    summary_origins: str = "https://account.photonind.com"

    # Fernet key for the secrets PhotonVox keeps: engine database logins, the SIP passwords and voicemail PINs it gave phones, agent secrets.
    # Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Comma separated: the first
    # encrypts, all decrypt (rotation).
    secrets_key: str = ""

    # Email (Postmark, paid tier). Empty token: nothing is sent; requests to carriers stay open for staff to send by hand.
    postmark_token: str = ""
    mail_from: str = "PhotonVox <vox@photonind.com>"
    # Hickory Telephone's contact for 911 address changes (decision 31: an email per change, tracked until Hickory confirms).
    htc_e911_email: str = ""
    # A number held through a carrier without an API (HTC) is not published as a 911 number for the first time before Photon staff recorded that the
    # carrier confirmed its 911 address (`manage confirm-911`; December audit VOX-A-7). Unset: in production only, so a development stack needs no
    # carrier. false: staff's override for the whole installation, as before the audit.
    e911_confirm_first: Optional[bool] = None
    # Around each publish PhotonVox reads 911 and 933 as the engine's own dial plans would take them (app/engine/live911.py; December audit VOX-B-15). A
    # phone system taken over and protected is refused, or put back, when a way to dial 911 would not go through PhotonVox's emergency route. For the ones
    # PhotonVox built, `report` (the default) publishes all the same and tells Photon staff; `block` refuses those too.
    live_911_check: Literal["report", "block"] = "report"
    # A phone with a second way out for 911 (docs/911-SECOND-WAY-OUT.md): how many seconds the first carrier may say nothing at all before the call goes to
    # the second. Too short, and a call the first was about to connect is dropped and made again; measure the first carrier before changing it. Takes
    # effect for each phone system at its next publish.
    emergency_backup_after_s: int = Field(6, ge=3, le=20)
    # Organizations (ids, separated by commas or spaces) whose phone systems are not published to until staff take them off this list: for a release
    # whose next publish changes something on the engine that has to wait for a planned evening (docs/DEPLOY.md, "Holding an organization's changes").
    # A setting, not a row: it is in the host's .env before the version that reads it starts. app/engine/service.py `held` says what it stops.
    publish_hold: str = ""
    # Reading a customer's phone system from a spreadsheet into its draft (docs/MOVE-OVER.md). Off: its routes are 404s and the web app shows nothing of it. It never
    # publishes and never touches a phone, a carrier or GDMS, on or off.
    move_over_import: bool = False
    # The page for desk phones' buttons (docs/PHONE-BUTTONS.md): for nobody (empty, the default), for `all`, or for the organizations listed (ids, separated by commas or
    # spaces). Where it is off its routes are 404s, the web app shows nothing of it and nothing is ever sent to a phone.
    phone_buttons: str = ""
    # What the engine can do for buttons that FusionPBX's standard dial plans can't (docs/PHONE-BUTTONS.md, section 4): `pickup` and `intercom`, once Photon has added each
    # to every engine. Words separated by commas or spaces.
    phone_buttons_engine: str = ""
    # Moving numbers in from another provider (docs/PORTING.md). Off: its routes are 404s and the web app shows nothing of it. Transfers that are under way when it is switched
    # off go on being read by the worker, and staff go on being told about them: the numbers move whether the page is there or not.
    number_transfers: bool = False
    # Photon staff are told when the balance at Telnyx is under this many dollars (docs/TELNYX.md, "The balance"; December audit OPS-10). Telnyx refills it by
    # itself before that, so it means that the refill failed: keep it under the point where Telnyx refills. 0: never told, and not read by itself.
    carrier_low_balance: float = 15.0
    # Photon staff's address for monitoring (docs/STEP5-PLAN.md §3.7): the worker's "monitoring stopped" email (app/monitor/watchdog.py)
    # and every staff alert (app/alerts.py). Empty: nothing is sent to staff; the worker logs it, and the alerts are recorded as not sent.
    ops_alert_email: str = ""
    # Monitoring alerts (app/alerts.py, STEP5-PLAN §3.7 "Modes"): `off` records what would be sent and sends nothing (the default); `staff`
    # sends every alert to OPS_ALERT_EMAIL only, partners' as copies (the shadow week in production); `on` sends to the partners' contacts
    # and to staff. `on` needs a Postmark token (or a MAIL_SINK outside production).
    monitor_alerts: Literal["off", "staff", "on"] = "off"
    # Whether a phone that dropped alone at a site where it was the last one working (the rules' `phone_or_site`: the phone, or the site's
    # internet or power) is mailed on the site's confirm time like a site outage. Off: it is mailed only by the site's per-phone alert, as
    # STEP5-PLAN §3.7 says (a decision for Connor: WP1 as built).
    alert_phone_or_site: bool = False
    # The Postmark message stream for alert email (the house pattern, photonguard ALERT_EMAIL_STREAM): give alerts their own ("alerts")
    # once the account has one, so a burst of alerts never costs invitations' or voicemail's reputation.
    alert_mail_stream: str = "outbound"
    # How long records of 911 and alert email are kept (app/retention.py, docs/OPERATIONS.md §12; December audit VOX-A-11), and which kinds the daily clean-up
    # deletes once they are older: words of RETENTION_KINDS, separated by commas or spaces. Empty: nothing is deleted, and staff see what would be.
    retention_911_months: int = 60                     # 911 calls and the alert email about them, from the call
    retention_911_confirmation_months: int = 60        # the 911 notice a person confirmed, from when they no longer have the line
    retention_alert_mail_days: int = 90                # every other alert email
    retention_delete: str = ""
    # Development only: `file:<folder>` writes every email (alerts, carrier requests, the watchdog's) there instead of sending it.
    # Refused in production.
    mail_sink: str = ""
    # The web app's address, for the link in alert email (the organization's dashboard).
    web_url: str = "https://vox.photonind.com"

    # Text-to-speech for greetings (decision 30): Google Cloud Text-to-Speech, an API key restricted to that API and this server's address.
    # Empty: menus are published without a spoken greeting (they answer and take keys silently) until a recording or a key is added.
    google_tts_api_key: str = ""

    # The PhotonVox phone app's pairing link (docs/A3-ANDROID.md, "The pairing link"): the code, this API's public origin, the line's gateway and,
    # for a gateway with a self-signed certificate, its pin. API_URL is the origin a phone reaches this API at (https://api.vox.photonind.com);
    # empty: the origin the admin's own request arrived at (right behind the proxy, wrong when the admin uses another address than the phone,
    # as on a LAN demo). GATEWAY_PINS: `wss://host[:port]=<pin>[,<pin>]`, entries separated by spaces or semicolons, a pin being the standard
    # base64 SHA-256 of the gateway certificate's public key (docs/A3-ANDROID.md section 6 has the openssl command). A gateway not listed carries
    # no pin and is verified against the system roots. Pins are public values, not secrets.
    api_url: str = ""
    gateway_pins: str = ""

    # Yealink phones (docs/YEALINK.md). `off`, the default: nothing of it exists; no page offers it and no file is served. `on` also needs
    # YEALINK_FILES_URL, the origin the phones fetch their settings from (https, a name of its own that the proxy lets reach /provision/yealink/ only).
    yealink_phones: Literal["off", "on"] = "off"
    yealink_files_url: str = ""

    environment: str = "development"

    @property
    def yealink_files_origin(self) -> str:
        return self.yealink_files_url.strip().rstrip("/")

    def yealink_problem(self) -> Optional[str]:
        """A reason the Yealink settings can't be used, or None. The files hold passwords, so in production they are never served without TLS."""
        if self.yealink_phones == "off":
            return None
        wrong = "YEALINK_PHONES=on needs YEALINK_FILES_URL, the origin phones fetch their settings from: https://host[:port] with no path"
        try:
            u = urlsplit(self.yealink_files_origin)
            u.port
        except ValueError:
            return wrong
        fine = u.scheme in ("http", "https") and u.hostname and not (u.path or u.query or u.fragment or u.username)
        return None if fine and (u.scheme == "https" or self.environment != "production") else wrong

    @property
    def notice_secrets(self) -> List[str]:
        return [s.strip() for s in self.directory_notice_secret.split(",") if s.strip()]

    @property
    def summary_origin_list(self) -> List[str]:
        return [o.strip() for o in self.summary_origins.split(",") if o.strip()]

    @property
    def app_client_ids(self) -> List[str]:
        return [c.strip() for c in self.oidc_app_client_ids.split(",") if c.strip()]

    @property
    def cors_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def gateway_pin_map(self) -> Dict[str, List[str]]:
        """GATEWAY_PINS by gateway origin (`ws_origin`); an entry that does not parse is left out (`gateway_pins_problem` names it)."""
        out: Dict[str, List[str]] = {}
        for entry in self.gateway_pins.replace(";", " ").split():
            origin, _, pins = entry.partition("=")
            origin, listed = ws_origin(origin), pins.split(",")
            if origin is None or not all(spki_pin_ok(p) for p in listed):
                continue
            kept = out.setdefault(origin, [])
            kept.extend(p for p in listed if p not in kept)
        return out

    def gateway_pins_problem(self) -> Optional[str]:
        """A reason GATEWAY_PINS cannot be used, or None: an entry whose gateway is not `wss://host[:port]` or whose pin is not 44 base64 characters."""
        for entry in self.gateway_pins.replace(";", " ").split():
            origin, _, pins = entry.partition("=")
            if ws_origin(origin) is None or not pins or not all(spki_pin_ok(p) for p in pins.split(",")):
                return "GATEWAY_PINS entries are `wss://host[:port]=<base64 SHA-256 of the certificate's public key>[,<pin>]`, separated by spaces or semicolons"
        return None

    def api_url_problem(self) -> Optional[str]:
        """A reason API_URL cannot be in the pairing link, or None (empty is fine)."""
        raw = self.api_url.strip()
        if not raw:
            return None
        problem = "API_URL must be an origin: https://host[:port] with no path"
        try:
            u = urlsplit(raw)
            u.port                                  # raises ValueError for a port that is not a number or not 0-65535
        except ValueError:                          # also an unterminated IPv6 literal such as https://[::1
            return problem
        if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/") or u.query or u.fragment or u.username:
            return problem
        return None

    @property
    def held_organizations(self) -> FrozenSet[uuid.UUID]:
        """PUBLISH_HOLD's organizations; an entry that is not an id is left out (`publish_hold_problem` names it)."""
        out = set()
        for entry in self.publish_hold.replace(",", " ").split():
            try:
                out.add(uuid.UUID(entry))
            except ValueError:
                pass
        return frozenset(out)

    def publish_hold_problem(self) -> Optional[str]:
        """A reason PUBLISH_HOLD cannot be used, or None. One bad entry stops the start: left out, it would hold nobody and say nothing."""
        entries = self.publish_hold.replace(",", " ").split()
        for entry in entries:
            try:
                uuid.UUID(entry)
            except ValueError:
                return f"PUBLISH_HOLD lists organization ids, separated by commas or spaces: {entry[:60]!r} is not one"
        return "PUBLISH_HOLD holds nobody: write whom, or take it out" if self.publish_hold.strip() and not entries else None

    def phone_buttons_for(self, tenant_id: uuid.UUID) -> bool:
        """Whether an organization has the page for phone buttons."""
        words = self.phone_buttons.lower().replace(",", " ").split()
        return "all" in words or str(tenant_id) in words

    @property
    def button_engine(self) -> FrozenSet[str]:
        return frozenset(self.phone_buttons_engine.lower().replace(",", " ").split()) & BUTTON_ENGINE

    def phone_buttons_problem(self) -> Optional[str]:
        """A reason the PHONE_BUTTONS settings cannot be used, or None: a slip would leave an organization without its page and say nothing."""
        for entry in self.phone_buttons.lower().replace(",", " ").split():
            try:
                uuid.UUID(entry if entry != "all" else "0" * 32)
            except ValueError:
                return f"PHONE_BUTTONS is `all`, or lists organization ids, separated by commas or spaces: {entry[:60]!r} is neither"
        wrong = sorted(set(self.phone_buttons_engine.lower().replace(",", " ").split()) - BUTTON_ENGINE)
        return f"PHONE_BUTTONS_ENGINE knows {' and '.join(sorted(BUTTON_ENGINE))}: {wrong[0][:40]!r} is neither" if wrong else None

    @property
    def retention_deletes(self) -> FrozenSet[str]:
        """RETENTION_DELETE's kinds; a word that is none is left out (`retention_problem` names it)."""
        return frozenset(self.retention_delete.replace(",", " ").split()) & RETENTION_KINDS

    def retention_problem(self) -> Optional[str]:
        """A reason the RETENTION_ settings cannot be used, or None. A slip here deletes records for good, so one stops the start."""
        wrong = sorted(set(self.retention_delete.replace(",", " ").split()) - RETENTION_KINDS)
        if wrong:
            return f"RETENTION_DELETE lists kinds of records ({', '.join(sorted(RETENTION_KINDS))}): {wrong[0][:40]!r} is not one"
        if self.retention_911_months < 12 or self.retention_911_confirmation_months < 12:
            return "RETENTION_911_MONTHS and RETENTION_911_CONFIRMATION_MONTHS must be 12 or more"
        if self.retention_alert_mail_days < 30:
            return "RETENTION_ALERT_MAIL_DAYS must be 30 or more"
        return None

    def production_safe(self) -> Optional[str]:
        """A reason this configuration is unsafe in production, or None."""
        if self.environment != "production":
            return None
        if not self.oidc_issuer or not self.oidc_audience:
            return "OIDC_ISSUER and OIDC_AUDIENCE must be set"
        if not self.directory_url.startswith("https://"):
            return "DIRECTORY_URL must be an https:// URL"
        if not self.directory_client_id or not self.directory_client_secret:
            return "DIRECTORY_CLIENT_ID and DIRECTORY_CLIENT_SECRET must be set (the directory refuses unknown products)"
        if not self.notice_secrets or any(len(s) < 32 for s in self.notice_secrets):
            return "DIRECTORY_NOTICE_SECRET must be set to a long random value (without it anyone could trigger a sync)"
        if not self.system_database_url:
            return "SYSTEM_DATABASE_URL must be set (the worker and the directory sync connect as vox_system)"
        if not self.oidc_web_client_id:
            return "OIDC_WEB_CLIENT_ID must be set (without it a token PhotonID issued to any other Photon app is accepted everywhere)"
        if not self.secrets_key:
            return "SECRETS_KEY must be set (engine credentials and phones' SIP passwords are kept encrypted with it)"
        if not self.cors_list:
            return "CORS_ORIGINS must list the web app's origin"
        if any(not o.startswith("https://") for o in self.cors_list):
            return "CORS_ORIGINS must contain only https:// origins in production"
        if self.mail_sink:
            return "MAIL_SINK must be empty in production (it writes email to files instead of sending it)"
        problem = self.api_url_problem() or self.gateway_pins_problem() or self.publish_hold_problem() or self.retention_problem() or self.phone_buttons_problem()
        if problem:
            return problem
        if self.api_url and not self.api_url.startswith("https://"):
            return "API_URL must be an https:// origin in production"
        return self.alerts_problem() or self.yealink_problem()

    @property
    def confirms_911_first(self) -> bool:
        return self.e911_confirm_first if self.e911_confirm_first is not None else self.environment == "production"

    @property
    def photon_told(self) -> str:
        """What a failure's sentence may say about Photon (December audit VOX-A-3): that it was told only when it really is (the problem the
        failure opens is emailed to staff: app/monitor/outbox.py `_changes`), else whom to contact."""
        return "Photon has been told" if self.monitor_alerts != "off" and self.ops_alert_email else "contact Photon"

    def alerts_problem(self) -> Optional[str]:
        """A reason the alert settings cannot work, in any environment (the monitor and the worker refuse to start on one), or None."""
        if self.monitor_alerts == "on" and not self.postmark_token and not self.mail_sink:
            return "MONITOR_ALERTS=on needs POSTMARK_TOKEN (alerts would otherwise be recorded as sent and never leave)"
        return None


settings = Settings()
