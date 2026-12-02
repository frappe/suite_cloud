"""Prepares a site to go back to the release that served mail itself (docs/mailroom.md)."""

import frappe

from suite_cloud.mailroom.tenants import DOCTYPE, STATE_FIELDS
from suite_cloud.patches.v2_0.back_up_mail_settings import BACKUP, SETTINGS, has_rows

PATCHES = "suite_cloud.patches.v2_0.%"


def prepare() -> None:
    """Run this on this release, before the earlier one is deployed: its migrate fills each missing
    setting with its default, and the saved value could no longer be told apart. Nobody may save
    the settings between the two.

    The patches are forgotten, so a later update waits for the switch again, makes a new backup and
    links the tenants again. Their links go too: they belong to the Mailroom site that is given up.
    """

    if not has_rows(BACKUP):
        frappe.throw(f"There is no backup of {SETTINGS}, so nothing was changed.")
    restore_settings()
    unlink_tenants()
    frappe.db.delete("Patch Log", {"patch": ["like", PATCHES]})
    frappe.db.commit()
    print("Ready: deploy the earlier release and migrate. Do not save Suite Cloud Settings before that.")


def restore_settings() -> None:
    """Only the settings that this release does not have. The others can have changed since."""

    fields = [field.fieldname for field in frappe.get_meta(SETTINGS, cached=False).fields]
    values = {"settings": SETTINGS, "backup": BACKUP, "fields": [*fields, "modified", "modified_by"]}
    frappe.db.sql("delete from `tabSingles` where doctype = %(settings)s and field not in %(fields)s", values)
    frappe.db.sql(
        """insert into `tabSingles` (doctype, field, value)
        select %(settings)s, field, value from `tabSingles`
        where doctype = %(backup)s and field not in %(fields)s""",
        values,
    )
    frappe.db.delete("Singles", {"doctype": BACKUP})
    frappe.clear_document_cache(SETTINGS, SETTINGS)


def unlink_tenants() -> None:
    values = {field: 0 if field == "delete_mail_data" else None for field in STATE_FIELDS}
    frappe.db.set_value(DOCTYPE, {"mail_tenant": ["is", "set"]}, values, update_modified=False)
    frappe.db.delete("__Auth", {"doctype": DOCTYPE, "fieldname": "mail_tenant_secret"})
