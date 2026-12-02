"""The mail domain a hosted site's tenant gets, ``<label>.<tenant mail zone>``. Mailroom owns the
zone: it creates the domain, publishes its records and verifies them."""

import frappe

from suite_cloud import mailroom
from suite_cloud.hosting import checkpoint
from suite_cloud.mailroom.tenants import ensure_mail_tenant


def ensure(site) -> bool:
    """One step towards the tenant's mail domain being live; True once it is."""

    ensure_mail_tenant(site.tenant, site.region)
    mail_tenant = frappe.db.get_value("Suite Tenant", site.tenant, "mail_tenant")
    client = mailroom.get_mailroom_client()
    if not site.mail_domain:
        site.db_set("mail_domain", client.create_hosted_domain(mail_tenant, site.label)["domain"])
        checkpoint()
    state = client.verify_hosted_domain(mail_tenant, site.mail_domain)
    site.db_set(
        {
            "mail_records_published": int(state["records_published"]),
            "mail_domain_verified": int(state["is_live"]),
        }
    )
    return state["is_live"]


def detach(site) -> None:
    """Unlinks the tenant's mail domain: a dropped site must not hold it. The domain and its
    mailboxes stay, for the tenant's next site, until the tenant is archived with its data."""

    site.db_set({"mail_domain": None, "mail_records_published": 0, "mail_domain_verified": 0})
