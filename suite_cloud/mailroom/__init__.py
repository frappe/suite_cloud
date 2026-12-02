"""Mailroom, the app that runs the mail servers: the client API that manages Suite Cloud's tenants
and their domains in Mailroom's zone (docs/api/client.md in Mailroom)."""

import frappe
import requests
from frappe import _

from suite_cloud.utils import clear_config_cache, get_config

TIMEOUT = (10, 30)  # seconds to connect, and to wait for data
API = "/api/v2/method/mailroom.api.client."
RETRYABLE_TYPES = ("TenantBeingCreatedError",)  # a 409 that passes by itself
REGIONS_TTL = 600
VERBS = {"list_": "GET", "get_": "GET", "check_": "GET", "ping": "GET", "update_": "PATCH"}


class MailroomError(Exception):
    pass


class MailroomUnavailableError(MailroomError):
    """Mailroom could not be reached, failed, or cannot do it now; the same call can be made again.
    A missing or refused key is one too: work waits for an operator to fix it instead of failing."""


class MailroomRejectedError(MailroomError):
    """Mailroom refused the call; ``error_type`` and ``status`` say why."""

    def __init__(self, message: str, error_type: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.status = status


class MailroomClient:
    def __init__(self, url: str, api_key: str, api_secret: str) -> None:
        self.url = url.rstrip("/")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"token {api_key}:{api_secret}"

    # --- methods ----------------------------------------------------------------

    def ping(self) -> dict:
        """``{client, tenant_mail_zone}``"""

        return self.call("ping")

    def list_mail_regions(self) -> list[dict]:
        return self.call("list_mail_regions")

    def create_tenant(self, reference: str, title: str, contact_email: str, **values) -> dict:
        """The profile with its ``secret``. The same reference again returns the same tenant with a
        new secret, so make one call at a time and save its answer."""

        return self.call(
            "tenants.create_tenant", reference=reference, title=title, contact_email=contact_email, **values
        )

    def get_tenant(self, tenant: str) -> dict:
        return self.call("tenants.get_tenant", tenant=tenant)

    def update_tenant(self, tenant: str, **values) -> dict:
        return self.call("tenants.update_tenant", tenant=tenant, **values)

    def rotate_secret(self, tenant: str) -> str:
        return self.call("tenants.rotate_secret", tenant=tenant)["secret"]

    def suspend_tenant(self, tenant: str) -> dict:
        return self.call("tenants.suspend_tenant", tenant=tenant)

    def resume_tenant(self, tenant: str) -> dict:
        return self.call("tenants.resume_tenant", tenant=tenant)

    def archive_tenant(self, tenant: str, delete_data: bool = False) -> dict:
        return self.call("tenants.archive_tenant", tenant=tenant, delete_data=delete_data)

    def check_hosted_domain(self, label: str, tenant: str | None = None) -> dict:
        """``{domain, is_available}``"""

        return self.call("domains.check_hosted_domain", label=label, tenant=tenant)

    def create_hosted_domain(self, tenant: str, label: str) -> dict:
        return self.call("domains.create_hosted_domain", tenant=tenant, label=label)

    def verify_hosted_domain(self, tenant: str, domain: str) -> dict:
        """``{domain, records_published, is_live}``, after one step towards a live domain."""

        return self.call("domains.verify_hosted_domain", tenant=tenant, domain=domain)

    # --- transport ----------------------------------------------------------------

    def call(self, method: str, **params):
        name = method.rsplit(".", 1)[-1]
        verb = next((verb for prefix, verb in VERBS.items() if name.startswith(prefix)), "POST")
        params = {key: value for key, value in params.items() if value is not None}
        payload = {"params": params} if verb == "GET" else {"json": params}
        try:
            response = self.session.request(
                verb,
                f"{self.url}{API}{method}",
                timeout=TIMEOUT,
                allow_redirects=False,  # the key goes to Mailroom only
                **payload,
            )
        except requests.RequestException as e:
            raise MailroomUnavailableError(_("Mailroom is not reachable: {0}").format(e))
        body = parse_json(response)
        if response.ok and not response.is_redirect and "data" in body:
            return body["data"]
        raise get_error(response.status_code, body)


def parse_json(response: requests.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def get_error(status: int, body: dict) -> MailroomError:
    """An answer that is not Mailroom's own, such as a proxy's page, says nothing about the call, so
    it can be made again."""

    errors = body.get("errors")
    error = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    error_type = error.get("type")
    message = frappe.utils.strip_html(str(error.get("message") or "")) or _("HTTP {0}").format(status)
    if status in (401, 403):
        return MailroomUnavailableError(_("Mailroom refused Suite Cloud's key: {0}").format(message))
    if not 400 <= status < 500 or status in (408, 429) or not error_type or error_type in RETRYABLE_TYPES:
        return MailroomUnavailableError(_("Mailroom cannot do this now: {0}").format(message))
    return MailroomRejectedError(message, error_type, status)


def get_mailroom_client() -> MailroomClient:
    """The seam tests replace with a fake."""

    settings = frappe.get_cached_doc("Suite Cloud Settings")
    if not settings.is_mailroom_configured:
        raise MailroomUnavailableError(_("Set the Mailroom URL, API key and secret in Suite Cloud Settings."))
    return MailroomClient(
        settings.mailroom_url, settings.mailroom_api_key, settings.get_password("mailroom_api_secret")
    )


def sync_tenant_mail_zone() -> dict:
    """Keeps a copy of Mailroom's zone of tenant mail domains, which decides where site domains go."""

    answer = get_mailroom_client().ping()
    if (answer["tenant_mail_zone"] or None) != (get_config("tenant_mail_zone") or None):
        frappe.db.set_single_value("Suite Cloud Settings", "tenant_mail_zone", answer["tenant_mail_zone"])
        clear_config_cache()
    return answer


def sync_tenant_mail_zone_job() -> None:
    """Hourly. An unreachable Mailroom keeps the zone as it is."""

    if not frappe.get_cached_doc("Suite Cloud Settings").is_mailroom_configured:
        return
    try:
        sync_tenant_mail_zone()
    except MailroomUnavailableError:
        pass


def get_mail_region_codes() -> list[str]:
    key = "suite_cloud:mail_region_codes"
    codes = frappe.cache.get_value(key, expires=True)
    if codes is None:
        codes = [region["code"] for region in get_mailroom_client().list_mail_regions()]
        frappe.cache.set_value(key, codes, expires_in_sec=REGIONS_TTL)
    return codes
