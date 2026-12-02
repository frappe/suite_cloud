import frappe

SETTINGS = "Suite Cloud Settings"
BACKUP = "Suite Cloud Settings Before Mailroom"


def execute() -> None:
    """Saving a Single deletes the rows of the fields it no longer has. Going back to the earlier
    release needs those of the mail fields, so they are kept under a name that nothing saves."""

    if has_rows(BACKUP):
        return
    frappe.db.sql(
        """insert into `tabSingles` (doctype, field, value)
        select %s, field, value from `tabSingles` where doctype = %s""",
        (BACKUP, SETTINGS),
    )


def has_rows(doctype: str) -> bool:
    """``frappe.db.exists`` never finds a row of Singles: the table has no ``name`` column."""

    return bool(frappe.db.sql("select 1 from `tabSingles` where doctype = %s limit 1", doctype))
