"""The client of Mailroom's API, and how each Suite Tenant's Mail Tenant is kept in step."""

import json
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils.password import get_decrypted_password

from suite_cloud.api import tenant as tenant_api
from suite_cloud.hosting.tests.fakes import REGION
from suite_cloud.hosting.tests.fixtures import HostingFixtures
from suite_cloud.mailroom import (
    MailroomClient,
    MailroomRejectedError,
    MailroomUnavailableError,
    rollback,
    tenants,
)
from suite_cloud.patches.v2_0 import back_up_mail_settings, check_mailroom_switch, link_mail_tenants
from suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant import MailNotConfiguredError
from suite_cloud.tests.fixtures import make_zone


def make_response(status: int = 200, body=None, headers: dict | None = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    response.headers.update(headers or {})
    return response


class TestMailroomClient(UnitTestCase):
    def setUp(self) -> None:
        self.client = MailroomClient("https://mailroom.test/", "key", "secret")

    def call(self, response, method: str = "ping", **params):
        kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
        with patch.object(self.client.session, "request", **kwargs) as self.sent:
            return self.client.call(method, **params)

    def test_a_call_carries_the_key_and_the_verb_of_its_name(self) -> None:
        self.assertEqual(self.client.session.headers["Authorization"], "token key:secret")
        base = "https://mailroom.test/api/v2/method/mailroom.api.client."
        for method, verb, kind in (
            ("tenants.get_tenant", "GET", "params"),
            ("domains.check_hosted_domain", "GET", "params"),
            ("tenants.update_tenant", "PATCH", "json"),
            ("tenants.create_tenant", "POST", "json"),
            ("domains.verify_hosted_domain", "POST", "json"),
        ):
            with self.subTest(method):
                self.assertEqual(
                    self.call(make_response(body={"data": {"a": 1}}), method, x=1, y=None), {"a": 1}
                )
                self.assertEqual(self.sent.call_args.args, (verb, f"{base}{method}"))
                self.assertEqual(self.sent.call_args.kwargs[kind], {"x": 1})
                self.assertFalse(self.sent.call_args.kwargs["allow_redirects"])

    def test_what_can_pass_by_itself_is_tried_again(self) -> None:
        def error(status: int, type_: str) -> requests.Response:
            return make_response(status, {"errors": [{"type": type_, "message": "m"}]})

        for response in (
            requests.ConnectionError("refused"),
            requests.Timeout("slow"),
            error(503, "NoClusterError"),
            error(500, "Exception"),
            error(429, "TooManyRequestsError"),
            error(409, "TenantBeingCreatedError"),
            error(401, "AuthenticationError"),  # work waits for an operator to fix the key
            error(403, "PermissionError"),
            make_response(404, b"<html>not Mailroom</html>"),
            make_response(200, b"<html>a proxy's page</html>"),
            make_response(200, {"message": "no data"}),
            make_response(302, {"data": {}}, {"Location": "https://elsewhere.test"}),
        ):
            with self.subTest(response=getattr(response, "status_code", response)):
                self.assertRaises(MailroomUnavailableError, self.call, response)

    def test_a_refusal_keeps_its_type_and_status(self) -> None:
        body = {"errors": [{"type": "DuplicateEntryError", "message": "<b>Taken</b>"}]}
        with self.assertRaises(MailroomRejectedError) as ctx:
            self.call(make_response(409, body))
        error = ctx.exception
        self.assertEqual((str(error), error.error_type, error.status), ("Taken", "DuplicateEntryError", 409))


class TestMailTenants(HostingFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_hosting()
        self.tenant = self.make_hosted_tenant(max_disk_gb=5)
        tenants.ensure_mail_tenant(self.tenant.name, REGION)
        self.tenant.reload()
        self.mailroom.calls.clear()

    @property
    def remote(self) -> dict:
        return self.mailroom.tenants[self.tenant.mail_tenant]

    def pending(self) -> str | None:
        return frappe.db.get_value("Suite Tenant", self.tenant.name, "mail_sync_key")

    def test_a_mail_tenant_is_created_once(self) -> None:
        self.assertEqual(self.remote["reference"], self.tenant.name)
        self.assertEqual(self.remote["client_type"], "Suite Cloud")
        self.assertEqual(
            (self.tenant.mail_tenant_status, self.tenant.jmap_url), ("Active", self.remote["jmap_url"])
        )
        secret = self.remote["secret"]
        tenants.ensure_mail_tenant(self.tenant.name)
        self.assertEqual(self.mailroom.names(), [])  # a second create would replace the secret
        self.assertEqual(self.remote["secret"], secret)

    def test_a_mail_tenant_gets_the_limits_of_the_settings(self) -> None:
        for name, value in {
            "max_accounts": 500,
            "max_domains": 0,
            "max_daily_send_limit": 1000,
            "default_daily_send_limit": 0,  # not sent: the cluster's default
            "max_disk_gb": 0,  # the plan's disk is for every service, and Suite counts them together
            "default_disk_quota_gb": 50,
            "raise_limits_with_age": 0,
        }.items():
            self.set_setting(f"mail_tenant_{name}", value)
        other = self.make_hosted_tenant("limited.frappe.test")
        tenants.ensure_mail_tenant(other.name)

        remote = self.mailroom.tenants[frappe.db.get_value("Suite Tenant", other.name, "mail_tenant")]
        self.assertLessEqual(
            {"max_accounts": 500, "max_domains": 0, "max_daily_send_limit": 1000, "max_disk_gb": 0}.items(),
            remote["limits"].items(),
        )
        self.assertEqual(remote["limits"]["default_disk_quota_gb"], 50)
        self.assertNotIn("default_daily_send_limit", remote["limits"])
        self.assertFalse(remote["raise_limits_with_age"])

    def test_the_tenant_is_locked_only_while_its_mail_tenant_is_created(self) -> None:
        other = self.make_hosted_tenant("locked.frappe.test")
        with patch("frappe.get_doc", wraps=frappe.get_doc) as get_doc:
            tenants.ensure_mail_tenant(other.name)
        get_doc.assert_any_call("Suite Tenant", other.name, for_update=True)
        # Later callers wait on the site, whose request for its mail settings may need the row.
        with patch("frappe.get_doc", wraps=frappe.get_doc) as get_doc:
            tenants.ensure_mail_tenant(other.name)
        get_doc.assert_not_called()

    def test_a_new_secret_is_committed_before_the_site_checks_it(self) -> None:
        self.make_vm()
        self.tenant.create_hosted_site("acme")
        steps = []
        module = "suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant"
        with (
            patch(f"{module}.checkpoint", side_effect=lambda: steps.append("commit")),
            patch(f"{module}.push_secret_to_site", side_effect=lambda site: steps.append("push")),
        ):
            self.tenant.rotate_secret()
        self.assertEqual(steps, ["commit", "push"])

    def test_only_an_active_tenant_gets_one(self) -> None:
        other = self.make_hosted_tenant("other.frappe.test")
        for values in ({"status": "Suspended"}, {"status": "Archived"}, {"status": "Active", "enabled": 0}):
            with self.subTest(values):
                other.db_set({"enabled": 1, **values})
                self.assertRaisesRegex(
                    frappe.ValidationError, "Only an active tenant", tenants.ensure_mail_tenant, other.name
                )

    def test_changes_reach_mailroom(self) -> None:
        self.tenant.update({"title": "Renamed", "contact_email": "ops@example.test"})
        self.tenant.save()
        self.assertEqual(
            (self.remote["title"], self.remote["contact_email"]), ("Renamed", "ops@example.test")
        )
        self.assertIsNone(self.pending())
        self.mailroom.calls.clear()
        # Each app has its own list, and the disk of the plan is not a mail disk quota.
        self.tenant.update({"allowed_ips": "203.0.113.9", "max_disk_gb": 9})
        self.tenant.save()
        self.assertEqual(self.mailroom.calls, [])

    def test_the_state_reaches_mailroom(self) -> None:
        self.tenant.suspend()
        self.assertEqual(self.remote["status"], "Suspended")
        self.tenant.resume()
        self.assertEqual(self.remote["status"], "Active")
        self.tenant.reload()
        self.tenant.enabled = 0  # its secret stops here, so its mail secret stops too
        self.tenant.save()
        self.assertEqual(self.remote["status"], "Suspended")
        self.tenant.enabled = 1
        self.tenant.save()
        self.assertEqual(self.remote["status"], "Active")

    def test_a_new_title_does_not_resume_what_mailroom_suspended(self) -> None:
        self.remote["status"] = "Suspended"  # by Mailroom's operators, for spam
        self.tenant.title = "Renamed"
        self.tenant.save()
        self.assertEqual((self.remote["title"], self.remote["status"]), ("Renamed", "Suspended"))
        self.assertNotIn("resume_tenant", self.mailroom.names())

    def test_an_outage_never_delays_a_suspension_here_and_it_is_sent_later(self) -> None:
        self.mailroom.down = True
        self.tenant.suspend()
        self.tenant.reload()
        self.assertEqual((self.tenant.status, self.tenant.mail_tenant_status), ("Suspended", "Active"))
        self.assertEqual(self.tenant.mail_sync_error, "down")
        self.assertTrue(self.pending())
        self.mailroom.down = False
        tenants.sync_pending_tenants()
        self.tenant.reload()
        self.assertEqual(self.remote["status"], "Suspended")
        self.assertEqual((self.tenant.mail_tenant_status, self.tenant.mail_sync_error), ("Suspended", None))
        self.assertFalse(self.pending())

    def test_a_change_during_a_sync_is_sent_after_it(self) -> None:
        original = self.mailroom.update_tenant

        def change_meanwhile(tenant: str, **values):
            frappe.db.set_value("Suite Tenant", self.tenant.name, "mail_sync_key", "newer")
            return original(tenant, **values)

        self.tenant.db_set("mail_sync_key", "older")
        with patch.object(self.mailroom, "update_tenant", change_meanwhile):
            tenants.sync(self.tenant.name)
        self.assertEqual(self.pending(), "newer")

    def test_a_status_that_arrived_is_kept_when_the_profile_is_refused(self) -> None:
        refusal = MailroomRejectedError("Bad email.", "ValidationError", 422)
        with patch.object(self.mailroom, "update_tenant", side_effect=refusal):
            self.tenant.suspend()
        self.tenant.reload()
        self.assertEqual(
            (self.tenant.mail_tenant_status, self.tenant.mail_sync_error), ("Suspended", "Bad email.")
        )
        self.assertTrue(self.pending())

    def test_an_archive_deletes_the_mail_data_only_when_asked(self) -> None:
        self.tenant.archive()
        self.assertEqual((self.remote["status"], self.remote["data_deleted"]), ("Archived", False))
        self.tenant.archive(delete_data=True)
        self.assertTrue(self.remote["data_deleted"])
        self.tenant.reload()
        self.assertEqual((self.tenant.delete_mail_data, self.pending()), (0, None))

    def test_a_delete_asked_for_while_a_plain_archive_is_sent_is_not_lost(self) -> None:
        original = self.mailroom.archive_tenant

        def ask_meanwhile(tenant: str, delete_data: bool = False):
            answer = original(tenant, delete_data=delete_data)
            if not delete_data:
                frappe.db.set_value(
                    "Suite Tenant", self.tenant.name, {"delete_mail_data": 1, "mail_sync_key": "newer"}
                )
            return answer

        with patch.object(self.mailroom, "archive_tenant", ask_meanwhile):
            self.tenant.archive()
            self.assertEqual(self.pending(), "newer")
            tenants.sync_pending_tenants()
        self.assertTrue(self.remote["data_deleted"])

    def test_a_tenant_with_mail_domains_cannot_be_deleted(self) -> None:
        self.tenant.archive()
        self.tenant.reload()
        self.remote["usage"]["domains"] = 1
        self.assertRaisesRegex(frappe.ValidationError, "mail domains first", self.tenant.delete)
        self.mailroom.down = True
        self.assertRaisesRegex(frappe.ValidationError, "down", self.tenant.delete)
        self.mailroom.down = False
        self.remote["usage"]["domains"] = 0
        self.tenant.db_set("mail_sync_key", "waiting")
        self.assertRaisesRegex(frappe.ValidationError, "not confirmed", self.tenant.delete)
        self.tenant.db_set("mail_sync_key", None)
        self.tenant.delete()

    def test_a_rotated_mail_secret_is_saved_and_the_site_asks_for_it(self) -> None:
        self.make_vm()
        self.tenant.create_hosted_site("acme")
        self.site_api.calls.clear()
        old = self.remote["secret"]
        self.tenant.rotate_mail_secret()
        self.assertNotEqual(self.remote["secret"], old)
        self.assertEqual(
            get_decrypted_password("Suite Tenant", self.tenant.name, "mail_tenant_secret"),
            self.remote["secret"],
        )
        self.assertIn(("validate_suite_cloud_credentials", {}), self.site_api.calls)

    def test_a_form_opened_earlier_does_not_undo_a_sync_or_lose_the_mail_tenant(self) -> None:
        other = self.make_hosted_tenant("stale.frappe.test")
        form = frappe.get_doc("Suite Tenant", other.name)  # opened before there was a Mail Tenant
        tenants.ensure_mail_tenant(other.name)
        secret = get_decrypted_password("Suite Tenant", other.name, "mail_tenant_secret")
        self.mailroom.calls.clear()
        form.title = "Edited"
        form.save()
        saved = frappe.get_doc("Suite Tenant", other.name)
        self.assertTrue(saved.mail_tenant)
        self.assertEqual((saved.title, saved.mail_tenant_status), ("Edited", "Active"))
        self.assertEqual(saved.get_password("mail_tenant_secret"), secret)
        tenants.ensure_mail_tenant(other.name)
        self.assertNotIn("create_tenant", self.mailroom.names())

        form = frappe.get_doc("Suite Tenant", other.name)
        frappe.db.set_value(
            "Suite Tenant",
            other.name,
            {
                "mail_tenant_status": "Suspended",
                "mail_sync_key": "waiting",
                "delete_mail_data": 1,
                "site_ips": "203.0.113.5",
            },
            update_modified=False,
        )
        form.allowed_ips = "203.0.113.9"
        form.save()
        fields = ["mail_tenant_status", "mail_sync_key", "delete_mail_data", "site_ips"]
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", other.name, fields),
            ("Suspended", "waiting", 1, "203.0.113.5"),
        )


class TestMailSettingsApi(HostingFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_hosting()
        self.tenant = self.make_hosted_tenant()
        self.addCleanup(self.act_as, None)

    def act_as(self, tenant) -> None:
        frappe.local.suite_tenant = None
        frappe.set_user(tenant.user if tenant else "Administrator")
        headers = {"Authorization": f"Tenant {tenant.name}:any"} if tenant else {}
        frappe.utils.set_request(headers=headers)
        frappe.local.form_dict = frappe._dict()

    def test_the_site_gets_what_it_needs_for_mail(self) -> None:
        self.act_as(self.tenant)
        with self.assertRaises(MailNotConfiguredError) as ctx:
            tenant_api.get_mail_settings()
        self.assertEqual(ctx.exception.http_status_code, 422)

        tenants.ensure_mail_tenant(self.tenant.name)
        self.act_as(self.tenant)
        remote = next(iter(self.mailroom.tenants.values()))
        self.assertEqual(
            tenant_api.get_mail_settings(),
            {
                "mailroom_url": "https://mailroom.test",
                "mail_tenant": remote["tenant"],
                "mail_tenant_secret": remote["secret"],
                "jmap_url": remote["jmap_url"],
            },
        )
        profile = tenant_api.ping()
        self.assertTrue(profile["has_mail"])
        self.assertNotIn(remote["secret"], str(profile))

    def test_suspended_tenants_and_other_addresses_get_no_secret(self) -> None:
        tenants.ensure_mail_tenant(self.tenant.name)
        for values, error in (
            ({"status": "Suspended"}, tenant_api.TenantSuspendedError),
            ({"status": "Active", "allowed_ips": "203.0.113.9/32"}, tenant_api.TenantAddressError),
        ):
            with self.subTest(values):
                self.tenant.db_set(values)
                frappe.clear_document_cache("Suite Tenant", self.tenant.name)
                self.act_as(self.tenant)
                frappe.local.request_ip = "198.51.100.1"
                with patch("suite_cloud.api.tenant.log_refusal_once"):
                    self.assertRaises(error, tenant_api.get_mail_settings)

    def test_the_owner_cannot_read_the_mail_secret_or_change_the_mail_tenant(self) -> None:
        tenants.ensure_mail_tenant(self.tenant.name)
        name = frappe.db.get_value("Suite Tenant", self.tenant.name, "mail_tenant")
        frappe.set_user(self.tenant.user)
        doc = frappe.get_doc("Suite Tenant", self.tenant.name)
        doc.mail_tenant = "another-tenant"
        doc.save()
        self.assertEqual(frappe.db.get_value("Suite Tenant", doc.name, "mail_tenant"), name)
        doc = frappe.get_doc("Suite Tenant", self.tenant.name)
        doc.apply_fieldlevel_read_permissions()
        self.assertFalse(doc.get("mail_tenant_secret") or doc.get("mail_tenant"))

    def test_a_missing_mail_server_url_is_asked_for_and_kept(self) -> None:
        tenants.ensure_mail_tenant(self.tenant.name)
        self.tenant.reload()
        self.tenant.db_set("jmap_url", None)
        self.mailroom.down = True
        self.assertIsNone(self.tenant.get_mail_settings()["jmap_url"])  # the rest still works
        self.mailroom.down = False
        self.assertEqual(self.tenant.get_mail_settings()["jmap_url"], "https://mail.blr.example.test")
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, "jmap_url"), "https://mail.blr.example.test"
        )


class TestDnsRecords(IntegrationTestCase):
    def test_mailroom_s_live_records_cannot_be_changed_from_here(self) -> None:
        make_zone("records.test", is_default=0)
        values = {"doctype": "DNS Record", "dns_zone": "records.test", "type": "TXT", "category": "Other"}
        for owner in ("Mail Domain", "Stalwart Node"):
            name = f"old-{frappe.scrub(owner)}"
            frappe.get_doc(
                {**values, "name": name, "host": name, "value": "v", "managed_by_doctype": owner}
            ).db_insert()
            record = frappe.get_doc("DNS Record", name)
            record.value = "changed"
            with (
                self.subTest(owner),
                patch("suite_cloud.suite_cloud.doctype.dns_record.dns_record.get_dns_provider") as provider,
            ):
                for action in (record.save, record.delete, record.sync_dns_record):
                    self.assertRaisesRegex(frappe.ValidationError, "Mailroom manages this record", action)
                provider.assert_not_called()
            self.assertTrue(frappe.db.exists("DNS Record", name))


class TestPatches(HostingFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_hosting()

    def test_the_update_waits_for_the_switch(self) -> None:
        last = check_mailroom_switch.LAST_EARLIER_PATCH
        frappe.db.delete("Patch Log", {"patch": last})
        self.assertRaisesRegex(frappe.ValidationError, "e1b5f44", check_mailroom_switch.execute)
        frappe.get_doc({"doctype": "Patch Log", "patch": last}).insert()
        key = check_mailroom_switch.SWITCH_KEY
        with patch.object(frappe.db, "table_exists", return_value=True):
            for value in (None, "another.site"):
                with self.subTest(value), patch.dict(frappe.local.conf, {key: value}):
                    self.assertRaisesRegex(
                        frappe.ValidationError, "stops serving mail", check_mailroom_switch.execute
                    )
            with patch.dict(frappe.local.conf, {key: frappe.local.site}):
                check_mailroom_switch.execute()

    def test_the_mail_settings_outlive_a_save(self) -> None:
        def rows(doctype: str) -> list[str]:
            query = "select value from tabSingles where doctype = %s and field = 'outbound_scan_mode'"
            return frappe.db.sql_list(query, doctype)

        settings, backup = back_up_mail_settings.SETTINGS, back_up_mail_settings.BACKUP
        frappe.db.delete("Singles", {"doctype": backup})
        frappe.db.sql(
            "insert into tabSingles (doctype, field, value) values (%s, 'outbound_scan_mode', 'Enforce')",
            settings,
        )
        back_up_mail_settings.execute()
        self.assertEqual((rows(settings), rows(backup)), (["Enforce"], ["Enforce"]))
        frappe.get_single(settings).save()
        self.assertEqual((rows(settings), rows(backup)), ([], ["Enforce"]))

        count = "select count(*) from tabSingles where doctype = %s"
        before = frappe.db.sql(count, backup)
        back_up_mail_settings.execute()  # a second run keeps the first copy as it is
        self.assertEqual(frappe.db.sql(count, backup), before)

    def test_tenants_keep_their_id_and_secret_for_mailroom(self) -> None:
        tenant = self.make_hosted_tenant()
        disabled = self.make_hosted_tenant("disabled.frappe.test")
        disabled.db_set("enabled", 0)
        link_mail_tenants.execute()
        tenant.reload()
        self.assertEqual((tenant.mail_tenant, tenant.mail_tenant_status), (tenant.name, "Active"))
        self.assertEqual(tenant.get_password("mail_tenant_secret"), tenant.get_password("secret"))
        self.assertFalse(tenant.mail_sync_key)
        self.assertTrue(frappe.db.get_value("Suite Tenant", disabled.name, "mail_sync_key"))
        self.assertEqual(self.mailroom.calls, [])  # nothing is created in Mailroom

        tenant.generate_secret()
        tenant.save()
        link_mail_tenants.execute()  # a second run leaves linked tenants alone
        self.assertNotEqual(tenant.get_password("mail_tenant_secret"), tenant.get_password("secret"))

    def test_a_rollback_brings_back_the_mail_settings_and_repeats_the_patches(self) -> None:
        def value(field: str) -> list[str]:
            query = "select value from tabSingles where doctype = %s and field = %s"
            return frappe.db.sql_list(query, (back_up_mail_settings.SETTINGS, field))

        settings, backup = back_up_mail_settings.SETTINGS, back_up_mail_settings.BACKUP
        frappe.db.delete("Singles", {"doctype": backup})
        with patch.object(frappe.db, "commit"):
            self.assertRaisesRegex(frappe.ValidationError, "nothing was changed", rollback.prepare)
            for field, old in (("outbound_scan_mode", "Enforce"), ("suite_app_ref", "old")):
                frappe.db.sql(
                    "insert into tabSingles (doctype, field, value) values (%s, %s, %s)", (backup, field, old)
                )
            self.set_setting("suite_app_ref", "changed-since")
            frappe.get_single(settings).save()
            tenant = self.make_hosted_tenant()
            link_mail_tenants.execute()
            name = f"{rollback.PATCHES[:-1]}link_mail_tenants"
            if not frappe.db.exists("Patch Log", {"patch": name}):
                frappe.get_doc({"doctype": "Patch Log", "patch": name}).insert()

            rollback.prepare()

        self.assertEqual(value("outbound_scan_mode"), ["Enforce"])
        self.assertEqual(value("suite_app_ref"), ["changed-since"])  # this release owns it
        self.assertFalse(frappe.db.exists("Patch Log", {"patch": name}))
        self.assertIsNone(frappe.db.get_value("Suite Tenant", tenant.name, "mail_tenant"))
        self.assertFalse(
            get_decrypted_password("Suite Tenant", tenant.name, "mail_tenant_secret", raise_exception=False)
        )
        self.assertTrue(get_decrypted_password("Suite Tenant", tenant.name, "secret"))
