"""How signups and sites use Mailroom: in the right order, once, and through its outages."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from suite_cloud.hosting import capacity, labels, sites
from suite_cloud.hosting.doctype.suite_tenant_request import suite_tenant_request
from suite_cloud.hosting.labels import LabelNotAvailableError
from suite_cloud.hosting.tests.fakes import REGION
from suite_cloud.hosting.tests.fixtures import MAIL_ZONE, HostingFixtures, make_region
from suite_cloud.mailroom import MailroomRejectedError

DOMAIN = f"acme.{MAIL_ZONE}"
EMAIL = "mail-signup@frappe.test"


class TestHostedMail(HostingFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_hosting(site_dns_zone=None)  # the site domain has its own tests
        self.vm = self.make_vm()
        self.tenant = self.make_hosted_tenant()
        frappe.db.delete("Suite Tenant", {"user": EMAIL})

    def claim(self):
        return self.site(capacity.claim_site(self.tenant.name, "acme", REGION))

    def request(self, **values):
        values = {"email": EMAIL, "full_name": "Ada Lovelace", "organization": "Acme", **values}
        request = frappe.get_doc({"doctype": "Suite Tenant Request", **values}).insert()
        return frappe.get_doc("Suite Tenant Request", request.name)

    def test_the_mail_tenant_comes_before_the_site(self) -> None:
        def claim_site(tenant: str, label: str, region: str) -> str:
            self.assertTrue(frappe.db.get_value("Suite Tenant", tenant, "mail_tenant"))
            return original(tenant, label, region)

        original = capacity.claim_site
        with patch.object(capacity, "claim_site", claim_site):
            request = self.request()
        self.assertEqual((request.status, request.error), ("Completed", None))
        (created,) = (call[1] for call in self.mailroom.calls if call[0] == "create_tenant")
        self.assertEqual((created["reference"], created["mail_region"]), (request.tenant, "blr"))
        tenant = frappe.get_doc("Suite Tenant", request.tenant)
        secret = self.mailroom.tenants[tenant.mail_tenant]["secret"]
        self.assertEqual(tenant.get_password("mail_tenant_secret"), secret)

    def test_the_site_gets_only_the_suite_tenant_s_credentials(self) -> None:
        site = self.claim()
        config = self.pilot.site_configs[site.hostname]
        self.assertEqual(config["suite_cloud_tenant"], self.tenant.name)
        self.assertNotIn("Mail Settings", self.site_api.singles)
        mail_tenant = self.mailroom.tenants[
            frappe.db.get_value("Suite Tenant", self.tenant.name, "mail_tenant")
        ]
        self.assertNotIn(mail_tenant["secret"], str((config, self.site_api.singles)))

    def test_the_secrets_work_only_from_the_site_s_addresses(self) -> None:
        self.central.servers[self.vm.central_resource_id]["public_ipv4"] = "203.0.113.5"
        self.vm.sync_status()
        make_region(site_ips="198.51.100.7")
        self.tenant.db_set("allowed_ips", "192.0.2.1")  # the operator's own
        self.claim()
        tenant = frappe.get_doc("Suite Tenant", self.tenant.name)
        self.assertEqual(tenant.site_ips, "203.0.113.5\n198.51.100.7/32")
        for address, allowed in (
            ("203.0.113.5", True),
            ("198.51.100.7", True),
            ("192.0.2.1", True),
            ("192.0.2.2", False),
        ):
            with self.subTest(address):
                self.assertEqual(tenant.allows_ip(address), allowed)
        # The operator's list is Suite Cloud's own, so Mailroom gets the site's addresses only.
        mail_tenant = self.mailroom.tenants[tenant.mail_tenant]
        self.assertEqual(mail_tenant["allowed_ips"], ["203.0.113.5", "198.51.100.7/32"])

    def test_a_site_with_no_known_address_changes_no_list(self) -> None:
        self.tenant.db_set("allowed_ips", "192.0.2.1")
        site = self.claim()
        tenant = frappe.get_doc("Suite Tenant", self.tenant.name)
        self.assertEqual((site.status, tenant.site_ips), ("Active", None))
        self.assertNotIn("update_tenant", self.mailroom.names())
        self.assertFalse(tenant.allows_ip("203.0.113.5"))

    def test_the_lists_follow_the_addresses_of_the_site(self) -> None:
        make_region(site_ips="198.51.100.7")
        site = self.claim()
        mail_tenant = self.mailroom.tenants[
            frappe.db.get_value("Suite Tenant", self.tenant.name, "mail_tenant")
        ]
        make_region(site_ips="198.51.100.8")
        self.mailroom.down = True
        sites.provision(site.name)
        site = self.site(site.name)
        self.assertEqual(site.status, "Active")
        self.assertIn("Allowed addresses: waiting: down", site.error)
        # Until Mailroom takes the new list, both keep the old one.
        self.assertEqual(frappe.db.get_value("Suite Tenant", self.tenant.name, "site_ips"), "198.51.100.7/32")
        self.mailroom.down = False
        sites.provision(site.name)
        self.assertIsNone(self.site(site.name).error)
        self.assertEqual(frappe.db.get_value("Suite Tenant", self.tenant.name, "site_ips"), "198.51.100.8/32")
        self.assertEqual(mail_tenant["allowed_ips"], ["198.51.100.8/32"])
        make_region()  # no known address any more: any address can use the secrets again
        sites.provision(site.name)
        self.assertFalse(frappe.db.get_value("Suite Tenant", self.tenant.name, "site_ips"))
        self.assertEqual(mail_tenant["allowed_ips"], [])

    def test_every_step_completes_with_the_owner_invited(self) -> None:
        request = self.request(label="acme")
        statuses = {row.step: row.status for row in request.steps}
        self.assertEqual((statuses.pop("verified"), statuses.pop("site_domain")), ("Skipped", "Skipped"))
        self.assertEqual(set(statuses.values()), {"Completed"})
        site = self.site(request.suite_site)
        self.assertEqual(
            (site.mail_domain, site.mail_records_published, site.mail_domain_verified), (DOMAIN, 1, 1)
        )
        (invite,) = self.site_api.invites()
        self.assertEqual(invite["account"], f"mail-signup@{DOMAIN}")

    def test_a_signup_waits_for_mailroom_and_then_goes_on(self) -> None:
        self.mailroom.down = True
        for label in ("acme", None):  # a given label is checked again later
            frappe.db.delete("Suite Tenant Request", {"email": EMAIL})
            with self.subTest(label=label):
                request = self.request(label=label)
                self.assertIn(request.status, ("Verified", "Processing"))
                self.assertIn("Waiting: down", request.error)
                self.assertFalse(request.suite_site)
        frappe.db.set_value(
            "Suite Tenant Request", request.name, "modified", "2026-01-01", update_modified=False
        )
        self.mailroom.down = False
        suite_tenant_request.resume_requests()
        request.reload()
        self.assertEqual((request.status, request.error), ("Completed", None))

    def test_a_lost_answer_leads_to_the_same_mail_tenant(self) -> None:
        original = self.mailroom.create_tenant

        def lose_the_answer(*args, **kwargs):
            original(*args, **kwargs)
            self.mailroom.create_tenant = original
            self.mailroom.called("lost")
            from suite_cloud.mailroom import MailroomUnavailableError

            raise MailroomUnavailableError("timed out")

        self.mailroom.create_tenant = lose_the_answer
        request = self.request()
        self.assertEqual((request.status, request.suite_site), ("Processing", None))
        first = request.tenant
        self.assertTrue(first)  # kept, so the next call has the same reference
        suite_tenant_request.process_request(request.name)
        request.reload()
        self.assertEqual((request.status, request.tenant), ("Completed", first))
        self.assertEqual([t["reference"] for t in self.mailroom.tenants.values()], [first])
        tenant = frappe.get_doc("Suite Tenant", first)
        self.assertEqual(
            tenant.get_password("mail_tenant_secret"),
            self.mailroom.tenants[tenant.mail_tenant]["secret"],
        )

    def test_a_site_waits_for_mailroom_before_it_is_set_up(self) -> None:
        self.mailroom.down = True
        site = self.claim()
        self.assertEqual((site.status, site.suite_configured), ("Configuring", 0))
        self.assertIn("Waiting: down", site.error)
        self.assertNotIn("Suite Settings", self.site_api.singles)
        self.mailroom.down = False
        sites.provision(site.name)
        self.assertEqual(self.site(site.name).status, "Active")

    def test_the_owner_is_invited_only_once_the_domain_is_live(self) -> None:
        self.mailroom.records_published = False
        site = self.claim()
        self.assertEqual(
            (site.status, site.mail_domain, site.mail_records_published, site.mail_domain_verified),
            ("Active", DOMAIN, 0, 0),
        )
        self.assertFalse(self.site_api.invites())
        self.mailroom.records_published, self.mailroom.resolves = True, False
        sites.provision(site.name)
        site = self.site(site.name)
        self.assertEqual((site.mail_records_published, site.mail_domain_verified), (1, 0))
        self.assertFalse(self.site_api.invites())
        self.mailroom.resolves = True
        sites.provision(site.name)
        self.assertEqual(len(self.site_api.invites()), 1)
        self.assertEqual(self.mailroom.names().count("create_hosted_domain"), 1)

    def test_a_dropped_site_leaves_the_domain_for_the_tenant_s_next_one(self) -> None:
        site = self.claim()
        self.site(site.name).drop_site()
        site = self.site(site.name)
        self.assertEqual((site.status, site.error), ("Dropped", None))
        self.assertFalse(site.mail_domain or site.mail_domain_verified or site.mail_records_published)
        self.assertIn(DOMAIN, self.mailroom.domains)
        self.assertRaises(LabelNotAvailableError, labels.assert_label_available, "acme")  # anyone else

        name = frappe.get_doc("Suite Tenant", self.tenant.name).create_hosted_site("acme")
        site = self.site(name)
        self.assertEqual((site.mail_domain, site.mail_domain_verified), (DOMAIN, 1))

    def test_labels_taken_in_mailroom_or_by_its_clusters_are_refused(self) -> None:
        self.mailroom.taken.add("globex")
        for label in ("globex", "blr", "blr-2"):
            with self.subTest(label):
                self.assertRaises(LabelNotAvailableError, labels.assert_label_available, label)
        labels.assert_label_available("blr-east")
        self.assertEqual(self.mailroom.names().count("list_mail_regions"), 1)  # cached
        self.assertEqual(labels.generate_label("Globex Inc."), "globex-2")

    def test_the_desk_says_why_mailroom_did_not_take_it(self) -> None:
        self.mailroom.down = True
        self.assertRaisesRegex(frappe.ValidationError, "down", self.tenant.create_hosted_site, "acme")
        self.assertFalse(frappe.db.exists("Suite Site", {"tenant": self.tenant.name}))
        self.mailroom.down = False
        refusal = MailroomRejectedError("Bad region.", "ValidationError", 422)
        with patch.object(self.mailroom, "create_tenant", side_effect=refusal):
            self.assertRaisesRegex(frappe.ValidationError, "Bad region", self.tenant.create_mail_tenant)
