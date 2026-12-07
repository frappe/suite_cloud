"""The client of Flock's provisioning API, and how each Suite Tenant's Flock project is kept."""

import json
import uuid
from unittest.mock import patch

import frappe
import requests
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils.password import get_decrypted_password

from suite_cloud.api import tenant as tenant_api
from suite_cloud.flock import FlockClient, FlockRejectedError, FlockUnavailableError, projects
from suite_cloud.flock.tests.fake import FakeFlock
from suite_cloud.hosting.tests.fixtures import HostingFixtures
from suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant import MeetNotConfiguredError

FLOCK_SETTINGS = {"flock_url": "https://flock.test", "flock_provisioner_token": "flpv_test"}


def make_response(status: int = 200, body=None) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return response


class TestFlockClient(UnitTestCase):
    def setUp(self) -> None:
        self.client = FlockClient("https://flock.test/", "flpv_token")

    def call(self, response, action: str = "ping", **body):
        kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
        with patch.object(self.client.session, "post", **kwargs) as self.sent:
            return self.client.call(action, **body)

    def test_a_call_posts_json_with_the_token_and_follows_no_redirect(self) -> None:
        self.assertEqual(self.client.session.headers["Authorization"], "Bearer flpv_token")
        self.assertEqual(
            self.call(make_response(body={"provisioner": "a"}), "describe", x=1), {"provisioner": "a"}
        )
        self.assertEqual(self.sent.call_args.args, ("https://flock.test/v1/provisioning/describe",))
        self.assertEqual(self.sent.call_args.kwargs["json"], {"x": 1})
        self.assertFalse(self.sent.call_args.kwargs["allow_redirects"])

    def test_what_can_pass_by_itself_or_needs_an_operator_is_unavailable(self) -> None:
        for response in (
            make_response(403, {"code": "invalid_provisioner_credentials"}),
            make_response(403, {"code": "provisioning_busy"}),
            make_response(503, {"code": "control_unavailable"}),
            make_response(502, b"<html>bad gateway</html>"),
            make_response(301, {}),
            requests.ConnectionError("refused"),
        ):
            with self.subTest(response):
                self.assertRaises(FlockUnavailableError, self.call, response)

    def test_a_refusal_keeps_its_code(self) -> None:
        with self.assertRaises(FlockRejectedError) as ctx:
            self.call(make_response(403, {"code": "credential_conflict", "message": "x"}), "rotate")
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("credential_conflict", 403))

    def test_the_site_uuid_is_a_stable_version_4_uuid(self) -> None:
        first = projects.get_site_uuid("01a23124-8a71-73aa-bcb8-9cbb1eadb3f6")
        self.assertEqual(first, projects.get_site_uuid("01a23124-8a71-73aa-bcb8-9cbb1eadb3f6"))
        self.assertEqual((str(uuid.UUID(first)), uuid.UUID(first).version), (first, 4))
        self.assertNotEqual(first, projects.get_site_uuid("another"))


class FlockFixtures(HostingFixtures):
    def setup_flock(self) -> None:
        self.setup_hosting(**FLOCK_SETTINGS)
        self.addCleanup(self.set_setting, "flock_url", None)
        self.flock = FakeFlock()
        context = self.flock.install()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def secret(self, tenant) -> str | None:
        return get_decrypted_password("Suite Tenant", tenant.name, "flock_secret", raise_exception=False)


class TestFlockProjects(FlockFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_flock()
        self.tenant = self.make_hosted_tenant("Acme")

    def test_a_project_is_created_once_and_its_secret_kept(self) -> None:
        projects.ensure_flock_project(self.tenant.name)
        self.tenant.reload()
        remote = self.flock.only()
        self.assertEqual(
            (self.tenant.flock_project, self.tenant.flock_project_status, self.tenant.flock_site_uuid),
            (remote["project"], "active", projects.get_site_uuid(self.tenant.name)),
        )
        self.assertEqual((self.secret(self.tenant), remote["label"]), (remote["secret"], "Acme"))
        self.flock.calls.clear()
        projects.ensure_flock_project(self.tenant.name)
        self.assertEqual(self.flock.calls, [])

    def test_nothing_happens_until_flock_is_connected(self) -> None:
        self.set_setting("flock_url", None)
        projects.ensure_flock_project(self.tenant.name)
        self.tenant.reload()
        self.assertEqual((self.flock.calls, self.tenant.flock_project), ([], None))

    def test_a_lost_answer_is_recovered_with_a_new_secret(self) -> None:
        self.flock.lose_next_answer = True
        self.assertRaises(FlockUnavailableError, projects.ensure_flock_project, self.tenant.name)
        self.assertIsNone(frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project"))
        projects.ensure_flock_project(self.tenant.name)
        self.assertEqual(self.flock.names()[-2:], ["bootstrap", "rotate"])
        self.assertEqual(self.secret(self.tenant), self.flock.only()["secret"])

    def test_a_key_revoked_in_flock_is_replaced(self) -> None:
        self.flock.lose_next_answer = True
        self.assertRaises(FlockUnavailableError, projects.ensure_flock_project, self.tenant.name)
        self.flock.only()["revoked"] = True
        projects.ensure_flock_project(self.tenant.name)
        self.assertEqual(self.flock.names()[-3:], ["bootstrap", "describe", "rotate"])
        self.assertEqual(self.secret(self.tenant), self.flock.only()["secret"])

    def test_only_an_active_tenant_gets_one(self) -> None:
        for values in ({"status": "Suspended"}, {"status": "Archived"}, {"status": "Active", "enabled": 0}):
            with self.subTest(values):
                self.tenant.db_set({"enabled": 1, **values})
                self.assertRaisesRegex(
                    frappe.ValidationError,
                    "Only an active tenant",
                    projects.ensure_flock_project,
                    self.tenant.name,
                )

    def test_the_state_reaches_flock(self) -> None:
        projects.ensure_flock_project(self.tenant.name)
        self.tenant.reload()
        remote = self.flock.only()
        self.tenant.suspend()
        self.assertEqual(remote["status"], "suspended")
        self.tenant.resume()
        self.assertEqual(remote["status"], "active")
        self.tenant.reload()
        self.tenant.enabled = 0
        self.tenant.save()
        self.assertEqual(remote["status"], "suspended")
        self.tenant.enabled = 1
        self.tenant.save()
        self.assertEqual(remote["status"], "active")
        self.tenant.reload()
        self.tenant.archive()
        self.assertEqual((remote["status"], remote["revoked"]), ("archived", True))
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project_status"), "archived"
        )

    def test_an_outage_never_delays_a_suspension_here_and_it_is_sent_later(self) -> None:
        projects.ensure_flock_project(self.tenant.name)
        self.tenant.reload()
        self.flock.down = True
        self.tenant.suspend()
        self.assertEqual(frappe.db.get_value("Suite Tenant", self.tenant.name, "status"), "Suspended")
        state = frappe.db.get_value("Suite Tenant", self.tenant.name, ["flock_sync_key", "flock_sync_error"])
        self.assertTrue(all(state))
        self.flock.down = False
        projects.sync_pending_projects()
        self.assertEqual(self.flock.only()["status"], "suspended")
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, ["flock_sync_key", "flock_sync_error"]),
            (None, None),
        )

    def test_a_form_opened_earlier_does_not_lose_the_project(self) -> None:
        form = frappe.get_doc("Suite Tenant", self.tenant.name)
        projects.ensure_flock_project(self.tenant.name)
        secret = self.secret(self.tenant)
        form.title = "Renamed"
        form.save()
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project"),
            self.flock.only()["project"],
        )
        self.assertEqual(self.secret(self.tenant), secret)


class TestHostedFlock(FlockFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_flock()
        self.make_vm()
        self.tenant = self.make_hosted_tenant()

    def test_a_hosted_site_gets_a_project_before_it_is_configured(self) -> None:
        name = self.tenant.create_hosted_site("acme")
        self.assertEqual(self.site(name).status, "Active")
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project"),
            self.flock.only()["project"],
        )

    def test_a_flock_outage_does_not_hold_the_site_and_the_backfill_catches_up(self) -> None:
        self.flock.down = True
        name = self.tenant.create_hosted_site("acme")
        self.assertEqual(self.site(name).status, "Active")
        self.assertIsNone(frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project"))
        self.flock.down = False
        projects.backfill_projects()
        self.assertEqual(
            frappe.db.get_value("Suite Tenant", self.tenant.name, "flock_project"),
            self.flock.only()["project"],
        )

    def test_a_rotated_flock_secret_is_saved_and_the_site_asks_for_it(self) -> None:
        self.tenant.create_hosted_site("acme")
        self.tenant.reload()
        self.site_api.calls.clear()
        old = self.flock.only()["secret"]
        self.tenant.rotate_flock_secret()
        self.assertNotEqual(self.flock.only()["secret"], old)
        self.assertEqual(self.secret(self.tenant), self.flock.only()["secret"])
        self.assertIn(("validate_suite_cloud_credentials", {}), self.site_api.calls)


class TestMeetSettingsApi(FlockFixtures, IntegrationTestCase):
    def setUp(self) -> None:
        self.setup_flock()
        self.tenant = self.make_hosted_tenant()
        self.addCleanup(self.act_as, None)

    def act_as(self, tenant) -> None:
        frappe.local.suite_tenant = None
        frappe.set_user(tenant.user if tenant else "Administrator")
        headers = {"Authorization": f"Tenant {tenant.name}:any"} if tenant else {}
        frappe.utils.set_request(headers=headers)
        frappe.local.form_dict = frappe._dict()

    def test_the_site_gets_what_it_needs_for_meet(self) -> None:
        self.act_as(self.tenant)
        with self.assertRaises(MeetNotConfiguredError) as ctx:
            tenant_api.get_meet_settings()
        self.assertEqual(ctx.exception.http_status_code, 422)
        self.act_as(None)
        projects.ensure_flock_project(self.tenant.name)
        self.act_as(self.tenant)
        remote = self.flock.only()
        self.assertEqual(
            tenant_api.get_meet_settings(),
            {
                "flock_url": "https://flock.test",
                "flock_project": remote["project"],
                "flock_secret": remote["secret"],
            },
        )
        profile = tenant_api.ping()
        self.assertTrue(profile["has_meet"])
        self.assertNotIn(remote["secret"], str(profile))
