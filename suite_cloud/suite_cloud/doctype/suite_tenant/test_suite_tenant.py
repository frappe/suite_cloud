# Copyright (c) 2026, Frappe and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from suite_cloud.api import tenant as tenant_api
from suite_cloud.hosting.tests.fixtures import HostingFixtures
from suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant import InferenceNotConfiguredError
from suite_cloud.utils import clear_config_cache

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []


class IntegrationTestSuiteTenant(HostingFixtures, IntegrationTestCase):
    """Integration tests for SuiteTenant."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.make_hosted_tenant()
        self.addCleanup(self._reset_request)
        self.addCleanup(clear_config_cache)

    def _act_as(self, tenant) -> None:
        frappe.local.suite_tenant = None
        frappe.set_user(tenant.user if tenant else "Administrator")
        headers = {"Authorization": f"Tenant {tenant.name}:any"} if tenant else {}
        frappe.utils.set_request(headers=headers)
        frappe.local.form_dict = frappe._dict()

    def _reset_request(self) -> None:
        self._act_as(None)

    def _set_inference_settings(
        self,
        *,
        base_url: str = "",
        model: str = "",
        api_key: str = "",
        models_json: str = "",
        max_context_tokens: int = 32000,
    ) -> None:
        settings = frappe.get_single("Suite Cloud Settings")
        settings.inference_base_url = base_url
        settings.inference_model = model
        settings.inference_api_key = api_key
        settings.inference_models_json = models_json
        settings.inference_max_context_tokens = max_context_tokens
        settings.save(ignore_permissions=True)
        clear_config_cache()

    def test_get_inference_settings_requires_complete_config(self) -> None:
        self._set_inference_settings(base_url="https://inference.staging.frappe.cloud/openai/v1")
        self._act_as(self.tenant)
        with self.assertRaises(InferenceNotConfiguredError) as ctx:
            tenant_api.get_inference_settings()
        self.assertEqual(ctx.exception.http_status_code, 422)

    def test_get_inference_settings_falls_back_to_global_and_prefers_tenant_key(self) -> None:
        self._set_inference_settings(
            base_url="https://inference.staging.frappe.cloud/openai/v1/",
            model="openai/gpt-6-luna",
            api_key="global-grove-key",
            models_json='{"meet_summary": "openai/gpt-6-sol"}',
            max_context_tokens=64000,
        )
        self._act_as(self.tenant)
        self.assertEqual(
            tenant_api.get_inference_settings(),
            {
                "base_url": "https://inference.staging.frappe.cloud/openai/v1",
                "api_key": "global-grove-key",
                "model": "openai/gpt-6-luna",
                "models": {"meet_summary": "openai/gpt-6-sol"},
                "max_context_tokens": 64000,
            },
        )

        self._act_as(None)
        self.tenant.reload()
        self.tenant.inference_api_key = "tenant-grove-key"
        self.tenant.save(ignore_permissions=True)

        self._act_as(self.tenant)
        self.assertEqual(tenant_api.get_inference_settings()["api_key"], "tenant-grove-key")
