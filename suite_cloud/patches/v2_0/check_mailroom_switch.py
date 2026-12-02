import frappe
from frappe import _

SWITCH_KEY = "mailroom_switch_site"  # in site_config.json: the site's own name
LAST_EARLIER_PATCH = "suite_cloud.patches.v1_0.fill_send_usage_owners"


def execute() -> None:
    """Stops the migrate before any change. From this release Mailroom serves the mail APIs, so the
    update must wait for the switch. It also needs every earlier patch, since they were removed."""

    if not frappe.db.exists("Patch Log", {"patch": LAST_EARLIER_PATCH, "skipped": 0}):
        frappe.throw(_("Update Suite Cloud to commit e1b5f44 and migrate, then update to this release."))
    if frappe.db.table_exists("Stalwart Cluster") and frappe.conf.get(SWITCH_KEY) != frappe.local.site:
        frappe.throw(
            _(
                "This release stops serving mail: Mailroom does. Go back to the earlier release, and see "
                "docs/mailroom.md. For the switch itself, set {0} in site_config.json to {1}."
            ).format(SWITCH_KEY, frappe.local.site)
        )
