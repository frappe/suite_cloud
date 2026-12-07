"""Each Suite Tenant's project in Flock, which runs its Meet calls. Suite Cloud creates it, keeps its
id and secret for the tenant's site, and keeps its status in step with the Suite Tenant's.

Like the Mail Tenant in Mailroom, a change of status is saved here first and sent in a job, so it
never waits for Flock. Until Flock confirms it, ``flock_sync_key`` is set and the job runs again
every five minutes.
"""

import hashlib
import uuid

import frappe
from frappe import _
from frappe.utils.password import set_encrypted_password

from suite_cloud import flock
from suite_cloud.flock import FlockError, FlockRejectedError
from suite_cloud.hosting import checkpoint, commit, run_in_background
from suite_cloud.utils import log_exception

DOCTYPE = "Suite Tenant"
# Written only here and by the Suite Tenant's actions; a save of the document leaves them alone.
STATE_FIELDS = (
    "flock_site_uuid",
    "flock_project",
    "flock_secret",
    "flock_project_status",
    "flock_sync_key",
    "flock_sync_error",
)
ACTIONS = {"Active": "resume", "Suspended": "suspend", "Archived": "archive"}
BACKFILL_BATCH = 50


def get_site_uuid(name: str) -> str:
    """Flock names a site by a version 4 UUID and an environment. Derived from the tenant's id, so a
    create that is repeated after a lost answer asks for the same project."""

    raw = bytearray(hashlib.sha256(f"suite-cloud-tenant:{name}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(raw)))


def get_environment() -> str:
    return frappe.get_cached_doc("Suite Cloud Settings").flock_environment or "production"


def ensure_flock_project(name: str) -> None:
    """Creates the tenant's Flock project, unless it has one or Flock is not set up. Call it once the
    tenant is committed.

    The row stays locked until the secret is saved. Flock gives a secret only once: when an earlier
    answer was lost, the same create answers without it, and the secret is replaced instead.
    """

    if not flock.is_configured() or frappe.db.get_value(DOCTYPE, name, "flock_project"):
        return
    tenant = frappe.get_doc(DOCTYPE, name, for_update=True)
    if tenant.flock_project:
        return
    if tenant.status != "Active" or not tenant.enabled:
        frappe.throw(_("Only an active tenant gets a Flock project."))
    site_uuid, environment = get_site_uuid(tenant.name), get_environment()
    client = flock.get_flock_client()
    try:
        answer = client.bootstrap(site_uuid, environment, "initial", label=get_label(tenant))
    except FlockRejectedError as e:
        if e.code != "credential_inactive":  # revoked in Flock: a new secret brings it back
            raise
        answer = {"credential_hash": client.describe(site_uuid, environment)["credential_hash"]}
    if answer.get("output_state") != "created":
        answer = client.rotate(site_uuid, environment, new_operation("recover"), answer["credential_hash"])
    tenant.db_set(
        {"flock_site_uuid": site_uuid, "flock_project": answer["project"], "flock_project_status": "active"},
        update_modified=False,
    )
    save_secret(tenant, answer["credential"]["secret"])


def ensure_quietly(name: str) -> None:
    """For steps that must not wait on Flock: a failure is logged, and the backfill job tries again."""

    try:
        ensure_flock_project(name)
    except FlockError:
        log_exception(f"Flock project for Suite Tenant {name} could not be created", None)


def rotate_secret(tenant) -> None:
    client = flock.get_flock_client()
    site_uuid, environment = tenant.flock_site_uuid, get_environment()
    current = client.describe(site_uuid, environment)["credential_hash"]
    answer = client.rotate(site_uuid, environment, new_operation("rotate"), current)
    save_secret(tenant, answer["credential"]["secret"])


def save_secret(tenant, secret: str) -> None:
    """Committed at once: Flock gives a secret only once, and the old one no longer works."""

    set_encrypted_password(DOCTYPE, tenant.name, secret, "flock_secret")
    tenant.db_set("flock_secret", "*" * len(secret), update_modified=False)
    checkpoint()


def new_operation(kind: str) -> str:
    return f"{kind}-{frappe.generate_hash(length=16)}"


def get_label(tenant) -> str:
    title = "".join(c for c in (tenant.title or "") if ord(c) >= 32 and ord(c) != 127)
    return title[:120]


def backfill_projects() -> None:
    """Cron: tenants with a hosted site that have no Flock project yet, such as those set up before
    Flock was connected, or while it was down. Their sites pick it up when they next ask."""

    if not flock.is_configured():
        return
    tenants = frappe.get_all(
        "Suite Site",
        {"status": "Active", "tenant": ["is", "set"]},
        pluck="tenant",
        distinct=True,
    )
    pending = frappe.get_all(
        DOCTYPE,
        {
            "name": ["in", tenants or [""]],
            "flock_project": ["is", "not set"],
            "status": "Active",
            "enabled": 1,
        },
        pluck="name",
        limit=BACKFILL_BATCH,
    )
    for name in pending:
        ensure_quietly(name)
        commit()


# --- keeping it in step -----------------------------------------------------------------------


def request_sync(tenant) -> None:
    """A new key for each change: a sync that read an older one does not end this one."""

    if not tenant.flock_project:
        return
    tenant.db_set("flock_sync_key", frappe.generate_hash(length=20), update_modified=False)
    enqueue_sync(tenant.name)


def enqueue_sync(name: str) -> None:
    run_in_background("suite_cloud.flock.projects.sync", f"flock-project:{name}", tenant=name)


def sync_pending_projects() -> None:
    """Cron: what Flock has not confirmed is sent again."""

    for name in frappe.get_all(DOCTYPE, {"flock_sync_key": ["is", "set"]}, pluck="name"):
        enqueue_sync(name)


def sync(tenant: str) -> None:
    from suite_cloud.mailroom.tenants import get_status

    doc = frappe.get_doc(DOCTYPE, tenant)
    if not (doc.flock_sync_key and doc.flock_project):
        return
    try:
        action = ACTIONS[get_status(doc)]
        answer = flock.get_flock_client().set_status(action, doc.flock_site_uuid, get_environment())
        doc.db_set("flock_project_status", answer["status"], update_modified=False)
    except FlockError as e:
        frappe.db.set_value(DOCTYPE, tenant, "flock_sync_error", str(e), update_modified=False)
    else:
        frappe.db.set_value(
            DOCTYPE,
            {"name": tenant, "flock_sync_key": doc.flock_sync_key},
            {"flock_sync_key": None, "flock_sync_error": None},
            update_modified=False,
        )
    commit()
