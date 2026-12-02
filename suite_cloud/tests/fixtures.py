"""Shared builders for tests: settings, zones and owners that never touch a network."""

from unittest.mock import patch

import frappe
from frappe.model.document import get_document_cache_key

from suite_cloud.permissions import TENANT_ROLE

ROOT_DOMAIN = "example.test"


def configure_settings(**overrides) -> None:
    settings = frappe.get_single("Suite Cloud Settings")
    settings.acme_contact_email = "ops@example.test"
    for key, value in overrides.items():
        settings.set(key, value)
    settings.save()
    frappe.clear_document_cache("Suite Cloud Settings", "Suite Cloud Settings")
    # The live bench shares Redis and can cache the committed settings again before this test reads
    # them. This process's own cache comes first, so the test keeps the settings it saved; the live
    # bench never sees them.
    key = frappe.cache.make_key(get_document_cache_key("Suite Cloud Settings", "Suite Cloud Settings"))
    frappe.local.cache[key] = settings
    clear_request_cache()
    make_zone()


def make_zone(domain_name: str = ROOT_DOMAIN, **fields):
    """A DNS Zone; provider fields default to "by hand"."""

    if frappe.db.exists("DNS Zone", domain_name):
        zone = frappe.get_doc("DNS Zone", domain_name)
    else:
        zone = frappe.new_doc("DNS Zone")
        zone.domain_name = domain_name
    zone.update({"enabled": 1, "is_default": 1, "dns_provider": "", **fields})
    zone.flags.skip_dns_provider_verification = True
    zone.save()
    frappe.clear_document_cache("DNS Zone", domain_name)
    return zone


def clear_request_cache() -> None:
    cache = getattr(frappe.local, "request_cache", None)
    if cache is not None:
        cache.clear()


def no_dns_provider():
    """DNS Record pushes go nowhere: the provider is unset, so records stay unverified."""

    return patch("suite_cloud.suite_cloud.doctype.dns_record.dns_record.get_dns_provider", return_value=None)


def production_logging():
    """Requests log failures as in production, only 5xx. With developer_mode on, Frappe logs every
    failed request, so a test's deliberate 4xx answers would fill the site's Error Log."""

    from frappe.config import get_site_config  # where frappe.init reads it from, per request

    site_config = get_site_config
    return patch(
        "frappe.config.get_site_config",
        side_effect=lambda *args, **kwargs: frappe._dict(site_config(*args, **kwargs), developer_mode=0),
    )


TENANT_OWNER = "owner@frappe.test"


def make_owner(email: str = TENANT_OWNER, with_role: bool = True) -> str:
    """A user holding the Suite Tenant role, as a tenant's owner must; nothing else."""

    roles = [{"role": TENANT_ROLE}] if with_role else []
    if not frappe.db.exists("User", email):
        frappe.get_doc(
            {
                "doctype": "User",
                "email": email,
                "first_name": "Owner",
                "send_welcome_email": 0,
                "roles": roles,
            }
        ).insert(ignore_permissions=True)
    return email
