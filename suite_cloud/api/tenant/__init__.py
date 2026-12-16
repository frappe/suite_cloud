"""Tenant-facing API: what a tenant may read and change about itself.

The tenant sends ``Authorization: Tenant <id>:<secret>``; the ``authenticate`` auth hook checks
the secret and runs the request as the tenant's owner. Every endpoint then resolves the calling
tenant from the id in the header and only ever touches that tenant.
"""

import functools
import inspect
import json
import secrets
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import cint, get_datetime, sbool
from frappe.utils.password import get_decrypted_password

API_PATHS = ("/api/v2/method/suite_cloud.api.", "/api/method/suite_cloud.api.")
ERROR_KEYS = ("type", "message", "exception")

MANAGER_ROLES = ("System Manager",)
RATE_LIMIT = 300  # requests per tenant per minute


class TenantAuthError(frappe.AuthenticationError):
    pass


class TenantSuspendedError(frappe.PermissionError):
    pass


class TenantAddressError(frappe.PermissionError):
    """The secret is valid but the request did not come from one of the tenant's allowed addresses."""


class InvalidInputError(frappe.ValidationError):
    """The request itself is malformed: a value the API could not even parse."""

    http_status_code = 400


def current_tenant():
    """The Suite Tenant behind this request (cached for the request)."""

    if tenant := getattr(frappe.local, "suite_tenant", None):
        return tenant

    tenant = _resolve_tenant()
    frappe.local.suite_tenant = tenant
    return tenant


def authenticate() -> None:
    """Frappe auth hook: ``Authorization: Tenant <id>:<secret>`` signs in the tenant's owner.

    Only for the tenant API: every endpoint there resolves the tenant and checks its state and
    address first. Anywhere else the owner's roles would be reachable with the secret alone.
    """

    name, secret = _credentials_from_header()
    if not name:
        return
    if not frappe.request.path.startswith(API_PATHS):
        raise frappe.AuthenticationError(_("Tenant credentials are accepted only by the tenant API."))

    stored = None
    tenant = frappe.db.get_value("Suite Tenant", name, ["enabled", "user"], as_dict=True)
    if tenant and tenant.enabled:
        stored = get_decrypted_password("Suite Tenant", name, "secret", raise_exception=False)
    if not stored or not secrets.compare_digest(stored, secret):
        request_ip = getattr(frappe.local, "request_ip", None)
        throttle(f"address:{request_ip or 'unknown'}")  # guessing secrets is paced like everything else
        raise frappe.AuthenticationError(_("Tenant authentication failed."))

    form_dict = frappe.local.form_dict
    frappe.set_user(tenant.user)
    frappe.local.form_dict = form_dict  # set_user clears the request body Frappe already parsed


def _tenant_from_secret() -> str | None:
    """The tenant whose secret signed this request in: the auth hook ran it as the tenant's owner."""

    name = _credentials_from_header()[0]
    if name and frappe.session.user == frappe.db.get_value("Suite Tenant", name, "user"):
        return name
    return None


def _tenant_from_operator() -> str | None:
    """Operators may act on behalf of a tenant from the desk or a script."""

    if frappe.session.user == "Guest" or not set(frappe.get_roles()) & set(MANAGER_ROLES):
        return None
    return frappe.form_dict.get("tenant") or frappe.get_request_header("X-Suite-Tenant")


def _resolve_tenant():
    via_secret = _tenant_from_secret()
    name = via_secret or _tenant_from_operator()

    request_ip = getattr(frappe.local, "request_ip", None)
    if not name or not frappe.db.exists("Suite Tenant", name):
        throttle(f"address:{request_ip or 'unknown'}")  # guessing keys is paced like everything else
        frappe.throw(_("Tenant authentication failed."), TenantAuthError)

    tenant = frappe.get_cached_doc("Suite Tenant", name)
    throttle(f"tenant:{tenant.name}")  # counted before any refusal, so refusals cannot be free
    if not tenant.enabled or tenant.status != "Active":
        frappe.throw(
            _("Tenant {0} is {1} and cannot use the API.").format(tenant.name, tenant.status.lower()),
            TenantSuspendedError,
        )
    if via_secret and not tenant.allows_ip(request_ip):
        # A secret copied out of a tenant's config is worthless from anywhere but the tenant's own servers.
        # Either the secret has leaked or the tenant moved servers; operators need to know which.
        log_refusal_once(tenant.name, request_ip, ", ".join(str(n) for n in tenant.allowed_networks))
        frappe.throw(
            _("Tenant {0} does not accept requests from this address.").format(tenant.name),
            TenantAddressError,
        )
    return tenant


def _credentials_from_header() -> tuple[str, str]:
    scheme, _, credential = frappe.get_request_header("Authorization", "").partition(" ")
    if scheme.lower() != "tenant":
        return "", ""
    name, _, secret = credential.strip().partition(":")
    return name, secret


def throttle(subject: str, limit: int = RATE_LIMIT) -> None:
    """A fixed one-minute window per subject (a tenant, a node, or an address that failed to
    authenticate)."""

    if not getattr(frappe.local, "request", None):
        return

    window = frappe.utils.now_datetime().strftime("%Y%m%d%H%M")
    key = frappe.cache.make_key(f"suite_cloud:ratelimit:{subject}:{window}")
    count = frappe.cache.incr(key)
    if count == 1:
        frappe.cache.expire(key, 90)
    if count > limit:
        frappe.throw(
            _("More than {0} requests in a minute. Wait a moment and try again.").format(limit),
            frappe.TooManyRequestsError,
        )


def log_refusal_once(tenant_name: str, request_ip: str | None, allowed: str) -> None:
    """One Error Log per tenant and address per ten minutes: a flood must not drown the signal,
    and the row is inserted on the side so the refusal's rollback cannot discard it."""

    key = f"suite_cloud:refused:{tenant_name}:{request_ip or 'unknown'}"
    if frappe.cache.get_value(key):
        return
    frappe.cache.set_value(key, 1, expires_in_sec=600)
    frappe.log_error(
        title=f"[Suite Cloud] {tenant_name}: request from an address outside its allowed list",
        message=_("Request from {0} to {1}; allowed: {2}").format(
            request_ip or _("an unknown address"),
            getattr(getattr(frappe.local, "request", None), "path", None) or "?",
            allowed,
        ),
        defer_insert=True,
    )


def tenant_api(fn: Callable) -> Callable:
    """Resolves the tenant, throttles, and turns refusals into REST-shaped errors."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        current_tenant()  # resolves and throttles once per request
        assert_arguments(fn, args, kwargs)
        with api_errors():
            return fn(*args, **kwargs)

    wrapper.is_tenant_api = True  # the contract test checks every endpoint carries this
    return wrapper


def assert_arguments(fn: Callable, args: tuple, kwargs: dict) -> None:
    """A required parameter the request left out is a 400 that names it, not Python's TypeError."""

    parameters = list(inspect.signature(fn).parameters.values())[len(args) :]
    for parameter in parameters:
        if parameter.default is parameter.empty and parameter.name not in kwargs:
            frappe.throw(_("The {0} field is required.").format(parameter.name), InvalidInputError)


@contextmanager
def api_errors():
    """A refusal of Suite Cloud's own leaves as 422: Frappe's 417 for a validation error means
    nothing to a REST client."""

    try:
        yield
    except frappe.ValidationError as e:
        if e.http_status_code == 417:
            e.http_status_code = 422
        raise


def trim_errors(response, request) -> None:
    """Only the documented keys of an error leave the API: Frappe's desk hints (title, indicator,
    as_table) mean nothing to a REST client."""

    if not request.path.startswith(API_PATHS) or response.status_code < 400 or not response.is_json:
        return
    body = response.get_json(silent=True)
    if not body or "errors" not in body:
        return
    body["errors"] = [{k: v for k, v in error.items() if k in ERROR_KEYS} for error in body["errors"]]
    response.set_data(json.dumps(body))


@frappe.whitelist(methods=["GET"])
@tenant_api
def ping() -> dict:
    """Confirms the credentials and returns the tenant profile."""

    return current_tenant().to_api()


@frappe.whitelist(methods=["GET"])
@tenant_api
def get_mail_settings() -> dict:
    """What the tenant's site needs to use mail: Mailroom's URL, its credentials for Mailroom, and
    the mail server's URL. The site asks when its own credentials are saved."""

    return current_tenant().get_mail_settings()


@frappe.whitelist(methods=["GET"])
@tenant_api
def get_meet_settings() -> dict:
    """What the tenant's site needs to run Meet calls: Flock's URL, and its project's id and secret.
    The site asks when its own credentials are saved, and when Flock refuses the secret it has."""

    return current_tenant().get_meet_settings()


@frappe.whitelist(methods=["GET"])
@tenant_api
def get_inference_settings() -> dict:
    """What the tenant's site needs for shared AI inference (Grove URL, API key, and models)."""

    return current_tenant().get_inference_settings()


@frappe.whitelist(methods=["PATCH"])
@tenant_api
def update_tenant_profile(title: str | None = None, contact_email: str | None = None) -> dict:
    """What the tenant says about itself: its workspace name as the title, and where to reach it.

    Only the fields passed change; an empty string puts the contact back to the owner's email. The
    title cannot be empty.
    """

    tenant = current_tenant()
    if title is not None:
        tenant.title = title.strip()
    if contact_email is not None:
        tenant.contact_email = contact_email.strip() or None
    tenant.save()
    return tenant.to_api()
