import frappe
from frappe.tests import IntegrationTestCase

from suite_cloud.utils import get_config


class TestSuiteCloudSettings(IntegrationTestCase):
    def setUp(self) -> None:
        self.settings = frappe.get_single("Suite Cloud Settings")
        clear_config_cache()

    def test_public_url_is_normalised(self) -> None:
        self.settings.public_url = "https://cloud.example.test/ "
        self.settings.save()

        self.assertEqual(self.settings.public_url, "https://cloud.example.test")

    def test_config_ignores_site_config(self) -> None:
        self.settings.public_url = ""
        self.settings.save()

        with self.patch_site_config(public_url="https://conf.test"):
            public_url, ttl = get_config(("public_url", "default_dns_ttl"))
            self.assertFalse(public_url)
            self.assertEqual(ttl, self.settings.default_dns_ttl)

    def test_mail_tenant_limits_start_with_the_plan_s(self) -> None:
        meta = frappe.get_meta("Suite Cloud Settings")
        defaults = {
            "max_accounts": "500",
            "max_daily_send_limit": "1000",
            "default_daily_send_limit": "1000",
            "default_disk_quota_gb": "50",
            "raise_limits_with_age": "0",
        }
        for name, default in defaults.items():
            with self.subTest(name=name):
                self.assertEqual(meta.get_field(f"mail_tenant_{name}").default, default)
        for name in ("max_domains", "max_groups", "max_mailing_lists", "max_disk_gb"):
            with self.subTest(name=name):
                self.assertFalse(meta.get_field(f"mail_tenant_{name}").default)  # unlimited

    def test_mail_tenant_limits_are_refused_when_mailroom_would_refuse_them(self) -> None:
        settings = frappe.get_single("Suite Cloud Settings")
        settings.validate_mail_tenant_limits()  # the defaults
        cases = (
            {"mail_tenant_max_accounts": -1},
            {"mail_tenant_max_daily_send_limit": 500, "mail_tenant_default_daily_send_limit": 1000},
            {"mail_tenant_max_disk_gb": 20, "mail_tenant_default_disk_quota_gb": 50},
        )
        for values in cases:
            with self.subTest(values=values):
                settings = frappe.get_single("Suite Cloud Settings")
                settings.update(values)
                self.assertRaises(frappe.ValidationError, settings.validate_mail_tenant_limits)

    def test_unknown_config_key_throws(self) -> None:
        self.assertRaises(frappe.ValidationError, get_config, "root_domain_name")

    def patch_site_config(self, **values):
        from unittest.mock import patch

        clear_config_cache()
        return patch.dict(frappe.local.conf, {"suite_cloud": values})


def clear_config_cache() -> None:
    """get_config is request-cached; tests change settings mid-"request"."""

    cache = getattr(frappe.local, "request_cache", None)
    if cache is not None:
        cache.clear()
