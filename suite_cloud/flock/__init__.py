"""Flock, the media platform behind Meet: its provisioning API, through which Suite Cloud creates
and manages one Flock project for each Suite Tenant (Flock's docs/specs/site-project-provisioning.md)."""

import frappe
import requests
from frappe import _

TIMEOUT = (10, 30)  # seconds to connect, and to wait for data
API = "/v1/provisioning/"
# Flock answers every refusal with 403 and a code. These pass by themselves or wait for an operator.
UNAVAILABLE_CODES = ("invalid_provisioner_credentials", "provisioning_busy", "control_unavailable")


class FlockError(Exception):
    pass


class FlockUnavailableError(FlockError):
    """Flock could not be reached, failed, or cannot do it now; the same call can be made again.
    A missing or refused token is one too: work waits for an operator to fix it."""


class FlockRejectedError(FlockError):
    """Flock refused the call; ``code`` says why."""

    def __init__(self, message: str, code: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class FlockClient:
    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    def ping(self) -> dict:
        """``{provisioner}``"""

        return self.call("ping")

    def bootstrap(self, site_uuid: str, environment: str, operation_id: str, label: str = "") -> dict:
        """``{project, credential_hash, output_state}``, with ``credential: {id, secret}`` only when
        ``output_state`` is ``created``. The same operation again answers ``not_replayed`` without it."""

        return self.call(
            "bootstrap",
            site_uuid=site_uuid,
            environment=environment,
            operation_id=operation_id,
            label=label,
            identity_confirmed=True,
        )

    def rotate(self, site_uuid: str, environment: str, operation_id: str, expected_credential: str) -> dict:
        """As ``bootstrap``. The old credential stops at once."""

        return self.call(
            "rotate",
            site_uuid=site_uuid,
            environment=environment,
            operation_id=operation_id,
            expected_credential=expected_credential,
            identity_confirmed=True,
        )

    def describe(self, site_uuid: str, environment: str) -> dict:
        """``{project, status, credential_hash, ...}``"""

        return self.call("describe", site_uuid=site_uuid, environment=environment)

    def set_status(self, action: str, site_uuid: str, environment: str) -> dict:
        """``action`` is ``suspend``, ``resume`` or ``archive``. Answers ``{project, status}``."""

        return self.call(action, site_uuid=site_uuid, environment=environment)

    def call(self, action: str, **body) -> dict:
        try:
            response = self.session.post(
                f"{self.url}{API}{action}",
                json=body,
                timeout=TIMEOUT,
                allow_redirects=False,  # the token goes to Flock only
            )
        except requests.RequestException as e:
            raise FlockUnavailableError(_("Flock is not reachable: {0}").format(e))
        answer = parse_json(response)
        if response.ok and not response.is_redirect and answer and "code" not in answer:
            return answer
        raise get_error(response.status_code, answer)


def parse_json(response: requests.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def get_error(status: int, body: dict) -> FlockError:
    """An answer that is not Flock's own, such as a proxy's page, says nothing about the call, so it
    can be made again."""

    code = body.get("code") if isinstance(body.get("code"), str) else None
    if code == "invalid_provisioner_credentials":
        return FlockUnavailableError(_("Flock refused Suite Cloud's token."))
    if not code or status >= 500 or code in UNAVAILABLE_CODES:
        return FlockUnavailableError(
            _("Flock cannot do this now: {0}").format(code or _("HTTP {0}").format(status))
        )
    return FlockRejectedError(_("Flock refused the call: {0}").format(code), code, status)


def is_configured() -> bool:
    return frappe.get_cached_doc("Suite Cloud Settings").is_flock_configured


def get_flock_client() -> FlockClient:
    """The seam tests replace with a fake."""

    settings = frappe.get_cached_doc("Suite Cloud Settings")
    if not settings.is_flock_configured:
        raise FlockUnavailableError(_("Set the Flock URL and provisioner token in Suite Cloud Settings."))
    return FlockClient(settings.flock_url, settings.get_password("flock_provisioner_token"))
