"""Each Suite Tenant's Mail Tenant in Mailroom. Suite Cloud creates it, keeps its id and secret for
the tenant's site, and keeps its status, title and contact in step with the Suite Tenant's. The disk
of the plan stays here. The limits of the Mail Tenant, its disk among them, are those Mailroom gives a
new tenant; each of its mail accounts and groups takes 1 GB of that disk.

A change is saved here first and then sent in a job, so it never waits for Mailroom. Until Mailroom
confirms it, ``mail_sync_key`` is set and the job runs again every five minutes.
"""

import frappe
from frappe import _
from frappe.utils.password import set_encrypted_password

from suite_cloud import mailroom
from suite_cloud.hosting import checkpoint, commit, run_in_background
from suite_cloud.mailroom import MailroomError, MailroomRejectedError

DOCTYPE = "Suite Tenant"
SYNCED_FIELDS = ("title", "contact_email", "enabled")
# Mailroom's disk for a new tenant is 1 GB for each account and group, and each needs a disk quota.
NEW_TENANT_LIMITS = {"default_disk_quota_gb": 1}
CLIENT_TYPE = "Suite Cloud"  # what Mailroom records as the client of a tenant
# Written only by jobs and the Suite Tenant's actions; a save of the document leaves them alone.
STATE_FIELDS = (
    "site_ips",
    "mail_tenant",
    "mail_tenant_secret",
    "mail_tenant_status",
    "jmap_url",
    "mail_sync_key",
    "mail_sync_error",
    "delete_mail_data",
)


def ensure_mail_tenant(name: str, region: str | None = None) -> None:
    """Creates the tenant's Mail Tenant, unless it has one. Call it once the tenant is committed:
    its id is the reference, and one that is rolled back would leave its Mail Tenant behind.

    The row stays locked until the answer is saved. Each repeated create replaces the secret, so of
    two at once, the older answer could be the one that is kept.
    """

    if frappe.db.get_value(DOCTYPE, name, "mail_tenant"):
        return  # not locked: the caller may wait on the tenant's site, which asks for its mail settings
    tenant = frappe.get_doc(DOCTYPE, name, for_update=True)
    if tenant.mail_tenant:
        return
    if tenant.status != "Active" or not tenant.enabled:
        frappe.throw(_("Only an active tenant gets a Mail Tenant."))
    mail_region = region and frappe.db.get_value("Region", region, "mail_region")
    created = mailroom.get_mailroom_client().create_tenant(
        tenant.name,
        mail_region=mail_region or None,
        limits=NEW_TENANT_LIMITS,
        client_type=CLIENT_TYPE,
        **get_profile(tenant),
    )
    tenant.db_set(
        {
            "mail_tenant": created["tenant"],
            "mail_tenant_status": created["status"],
            "jmap_url": created["jmap_url"],
        },
        update_modified=False,
    )
    save_secret(tenant, created["secret"])


def rotate_secret(tenant) -> None:
    secret = mailroom.get_mailroom_client().rotate_secret(tenant.mail_tenant)
    save_secret(tenant, secret)


def save_secret(tenant, secret: str) -> None:
    """Committed at once: Mailroom gives a secret only once, and the old one no longer works."""

    set_encrypted_password(DOCTYPE, tenant.name, secret, "mail_tenant_secret")
    tenant.db_set("mail_tenant_secret", "*" * len(secret), update_modified=False)
    checkpoint()


def get_profile(tenant) -> dict:
    return {
        "title": tenant.title,
        "contact_email": tenant.contact_email or frappe.db.get_value("User", tenant.user, "email"),
    }


# --- keeping it in step -----------------------------------------------------------------------


def request_sync(tenant) -> None:
    """A new key for each change: a sync that read an older one does not end this one."""

    if not tenant.mail_tenant:
        return
    tenant.db_set("mail_sync_key", frappe.generate_hash(length=20), update_modified=False)
    enqueue_sync(tenant.name)


def enqueue_sync(name: str) -> None:
    run_in_background("suite_cloud.mailroom.tenants.sync", f"mail-tenant:{name}", tenant=name)


def sync_pending_tenants() -> None:
    """Cron: what Mailroom has not confirmed is sent again."""

    for name in frappe.get_all(DOCTYPE, {"mail_sync_key": ["is", "set"]}, pluck="name"):
        enqueue_sync(name)


def sync(tenant: str) -> None:
    doc = frappe.get_doc(DOCTYPE, tenant)
    if not (doc.mail_sync_key and doc.mail_tenant):
        return
    try:
        sync_status(doc)
        if doc.mail_tenant_status != "Archived":
            answer = mailroom.get_mailroom_client().update_tenant(doc.mail_tenant, **get_profile(doc))
            doc.db_set("jmap_url", answer["jmap_url"], update_modified=False)
    except MailroomError as e:
        frappe.db.set_value(DOCTYPE, tenant, "mail_sync_error", str(e), update_modified=False)
    else:
        frappe.db.set_value(
            DOCTYPE,
            {"name": tenant, "mail_sync_key": doc.mail_sync_key},
            {"mail_sync_key": None, "mail_sync_error": None},
            update_modified=False,
        )
    commit()


def sync_status(doc) -> None:
    """Sent before the profile, and only when it changed here. Mailroom's operators can suspend a
    tenant too, and a new title must not resume it. It is saved as soon as Mailroom confirms it."""

    client, status = mailroom.get_mailroom_client(), get_status(doc)
    if status == doc.mail_tenant_status and not doc.delete_mail_data:
        return
    if status == "Archived":
        answer = client.archive_tenant(doc.mail_tenant, delete_data=bool(doc.delete_mail_data))
    elif status == "Suspended":
        answer = client.suspend_tenant(doc.mail_tenant)
    else:
        answer = client.resume_tenant(doc.mail_tenant)
    doc.db_set("mail_tenant_status", answer["status"], update_modified=False)
    if doc.delete_mail_data:  # only what was sent: it can be asked for while a plain archive is sent
        doc.db_set("delete_mail_data", 0, update_modified=False)
    commit()


def get_status(doc) -> str:
    """A tenant that is not enabled has no working secret here, so its mail one must not work either."""

    return "Suspended" if doc.status == "Active" and not doc.enabled else doc.status


def fill_jmap_url(tenant) -> None:
    """A Mail Tenant without a cluster has none, until Mailroom's operators give it one."""

    if tenant.jmap_url:
        return
    try:
        profile = mailroom.get_mailroom_client().get_tenant(tenant.mail_tenant)
    except MailroomError:
        return  # the site asks again
    tenant.db_set("jmap_url", profile["jmap_url"], update_modified=False)
    frappe.local.flags.commit = True  # the site asks with a GET, which Frappe otherwise rolls back


def assert_no_domains(tenant) -> None:
    """Before the Suite Tenant is deleted: nothing here would lead to the mail data any more."""

    if not tenant.mail_tenant:
        return
    if tenant.mail_sync_key:
        frappe.throw(_("Mailroom has not confirmed the last change of this tenant. Try again later."))
    try:
        profile = mailroom.get_mailroom_client().get_tenant(tenant.mail_tenant)
    except MailroomRejectedError as e:
        if e.status == 404:
            return
        frappe.throw(str(e))
    except MailroomError as e:
        frappe.throw(str(e))
    if profile["usage"]["domains"]:
        frappe.throw(_("Delete the tenant's mail domains first."))
