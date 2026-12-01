"""The indexes the hot queries and the uniqueness rules rely on, and none that repeat the primary key."""

import frappe
from frappe.tests import IntegrationTestCase

COMPOSITE_INDEXES = {
    "DNS Record": [("dns_zone", "host")],
    "Suite Site": [("region", "status"), ("status",)],
    "Suite Tenant Request": [("status",), ("tenant",)],
    "Tenant Email": [("tenant", "sent_at")],
}

UNIQUE_INDEXES = {}

NAME_FIELDS = {
    "DNS Zone": "domain_name",
    "Region": "region",
}


def get_indexes(doctype: str, unique: bool) -> set[tuple[str, ...]]:
    columns: dict[str, list[str]] = {}
    for row in frappe.db.sql(f"SHOW INDEX FROM `tab{doctype}`", as_dict=True):
        if row.Key_name != "PRIMARY" and bool(row.Non_unique) != unique:
            columns.setdefault(row.Key_name, []).append(row.Column_name)
    return {tuple(found) for found in columns.values()}


class TestIndexes(IntegrationTestCase):
    def test_query_indexes_exist(self):
        for doctype, expected in COMPOSITE_INDEXES.items():
            for columns in expected:
                self.assertIn(columns, get_indexes(doctype, unique=False), doctype)

    def test_unique_indexes_exist(self):
        for doctype, expected in UNIQUE_INDEXES.items():
            for columns in expected:
                self.assertIn(columns, get_indexes(doctype, unique=True), doctype)

    def test_name_fields_have_no_second_index(self):
        for doctype, fieldname in NAME_FIELDS.items():
            indexed = get_indexes(doctype, unique=True) | get_indexes(doctype, unique=False)
            self.assertNotIn((fieldname,), indexed, doctype)
            self.assertFalse(frappe.get_meta(doctype).get_field(fieldname).unique, doctype)
