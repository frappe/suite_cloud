import functools
import json
import re
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint
from frappe.utils.caching import request_cache

CONFIG_KEYS = (
    "default_dns_ttl",
    "public_url",
    "acme_contact_email",
    "mailroom_url",
    "flock_url",
    "central_url",
    "central_team",
    "central_api_key",
    "default_region",
    "central_image_offering",
    "central_plan",
    "max_sites_per_vm",
    "reserved_memory_mb",
    "memory_per_site_mb",
    "reserved_disk_gb",
    "disk_per_site_gb",
    "min_free_site_slots",
    "auto_create_vms",
    "suite_app_repo",
    "suite_app_ref",
    "ready_sites_per_region",
    "allow_signup",
    "allow_subaddressed_signups",
    "site_dns_zone",
    "tenant_mail_zone",
    "inference_base_url",
    "inference_model",
    "inference_models_json",
    "inference_max_context_tokens",
)


@request_cache
def get_config(key: str | tuple[str, ...] | None = None) -> dict[str, Any] | tuple | Any:
    """Fetches configuration values from Suite Cloud Settings.

    Cached per request: the returned dict is shared, so callers must treat it as read-only.
    """

    settings = frappe.get_cached_doc("Suite Cloud Settings")
    config = {field: settings.get(field) for field in CONFIG_KEYS}

    if not key:
        return config

    keys = (key,) if isinstance(key, str) else key
    for k in keys:
        if k not in config:
            frappe.throw(_("Suite Cloud config key '{0}' not found").format(k))

    return tuple(config[k] for k in keys) if len(keys) > 1 else config[keys[0]]


def clear_config_cache() -> None:
    """Forgets what get_config has read, so a change to Suite Cloud Settings is seen within the
    request that saved it: Frappe clears the document's own cache only once its hooks have run,
    and get_config keeps its answer for the rest of the request besides."""

    frappe.clear_document_cache("Suite Cloud Settings", "Suite Cloud Settings")
    cache = getattr(frappe.local, "request_cache", None)
    if cache is not None:
        cache.pop(get_config.__wrapped__, None)


def password_or_none(doc, field: str) -> str | None:
    """Returns the decrypted password if the field is set, otherwise None."""

    return doc.get_password(field) if doc.get(field) else None


def log_error(title: str | None = None, message: str | None = None, **kwargs) -> None:
    """Logs an error, prefixing the title with "[Suite Cloud]" so these errors can be filtered out."""

    prefix = "[Suite Cloud] "
    if title and not title.startswith(prefix):
        title = f"{prefix}{title}"

    frappe.log_error(title=title, message=message, **kwargs)


def log_exception(title: str, doc=None) -> None:
    """The current exception's traceback, without local variables.

    Frappe's default adds every frame's locals and masks only names that look like secrets; a
    connection or plan object holding a password would go in whole. The plain traceback carries
    what is needed to find the fault.
    """

    prefix = "[Suite Cloud] "
    if not title.startswith(prefix):
        title = f"{prefix}{title}"
    frappe.log_error(
        title=title,
        message=frappe.get_traceback(),
        reference_doctype=doc.doctype if doc is not None else None,
        reference_name=doc.name if doc is not None else None,
    )


def enqueue_job(
    method: str | Callable, job_id: str | None = None, deduplicate: bool = False, **kwargs
) -> None:
    """Enqueues a background job, deriving a stable job id when deduplicating."""

    if deduplicate and not job_id:
        job_id = method.split(".")[-1] if isinstance(method, str) else method.__name__

    frappe.enqueue(method, job_id=job_id, deduplicate=deduplicate, **kwargs)


@contextmanager
def user_context(user: str) -> Generator[None]:
    """Temporarily switches the session user."""

    session_user = frappe.session.user
    session_sid = frappe.session.sid
    session_data = frappe.session.data.copy()
    form_dict = frappe.local.form_dict

    if session_user == user:
        yield
        return

    try:
        frappe.set_user(user)
        yield
    finally:
        # frappe.set_user() overwrites session.sid with the username and wipes session.data and
        # form_dict, so restore all three alongside the user to avoid corrupting the original
        # session. form_dict matters beyond tidiness: rate limiting keys its counter off
        # form_dict.cmd, so leaving it emptied silently unlimits the rest of the request.
        frappe.set_user(session_user)
        frappe.session.sid = session_sid
        frappe.session.data = session_data
        frappe.local.form_dict = form_dict
