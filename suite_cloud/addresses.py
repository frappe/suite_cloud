"""Syntax of labels, domains and email addresses."""

import re

import frappe
from frappe import _
from frappe.utils import validate_email_address as frappe_validate_email

DOMAIN_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def validate_domain_name(value: str | None) -> str:
    domain = (value or "").strip().lower().rstrip(".")
    try:
        domain = domain.encode("idna").decode()
    except UnicodeError:
        frappe.throw(_("{0} is not a valid domain name.").format(value))

    labels = domain.split(".")
    if len(labels) < 2 or not all(DOMAIN_LABEL.match(label) for label in labels) or len(domain) > 253:
        frappe.throw(_("{0} is not a valid domain name.").format(value))
    return domain


def validate_email_address(value: str | None) -> str:
    email = (value or "").strip().lower()
    if not frappe_validate_email(email) or email.count("@") != 1:
        frappe.throw(_("{0} is not a valid email address.").format(value))
    local, domain = email.split("@", 1)
    if "%" in local or "/" in local:  # '%' is Stalwart's master-user separator
        frappe.throw(_("{0} is not a valid email address.").format(value))
    return f"{local}@{validate_domain_name(domain)}"
