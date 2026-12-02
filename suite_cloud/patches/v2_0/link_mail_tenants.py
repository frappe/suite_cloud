import frappe
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from suite_cloud.mailroom.tenants import get_status


def execute() -> None:
    """Mailroom's copy of the data kept each tenant's id and secret for its Mail Tenant."""

    for name in frappe.get_all("Suite Tenant", {"mail_tenant": ["is", "not set"]}, pluck="name"):
        link(frappe.get_doc("Suite Tenant", name))
    frappe.db.set_value(
        "Suite Site", {"mail_domain_verified": 1}, "mail_records_published", 1, update_modified=False
    )


def link(tenant) -> None:
    secret = get_decrypted_password("Suite Tenant", tenant.name, "secret")
    set_encrypted_password("Suite Tenant", tenant.name, secret, "mail_tenant_secret")
    tenant.db_set(
        {
            "mail_tenant": tenant.name,
            # Mailroom copied the status, but not a cleared Enabled as Suspended: that is sent.
            "mail_tenant_status": tenant.status,
            "mail_tenant_secret": "*" * len(secret),
            "jmap_url": get_jmap_url(tenant.name),
            "mail_sync_key": frappe.generate_hash(length=20) if get_status(tenant) != tenant.status else None,
        },
        update_modified=False,
    )


def get_jmap_url(tenant: str) -> str | None:
    """The tenant's cluster is in a column that the DocType no longer has, and so is its table."""

    if not frappe.db.has_column("Suite Tenant", "stalwart_cluster"):
        return None
    url = frappe.db.sql(
        """select cluster.base_url from `tabSuite Tenant` tenant
        join `tabStalwart Cluster` cluster on cluster.name = tenant.stalwart_cluster
        where tenant.name = %s""",
        tenant,
    )
    return url[0][0] if url else None
