from uuid import UUID

import frappe
from frappe.model.naming import set_new_name
from frappe.tests import IntegrationTestCase


class TestRecordNames(IntegrationTestCase):
    def test_new_records_are_named_with_uuid7(self) -> None:
        for doctype in ("DNS Record", "Suite Tenant", "Suite Site"):
            doc = frappe.new_doc(doctype)
            set_new_name(doc)
            self.assertEqual(UUID(doc.name).version, 7, doctype)
