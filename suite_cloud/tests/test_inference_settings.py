"""Tests for tenant inference settings provisioning."""

from __future__ import annotations

import unittest
from unittest import mock

from suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant import (
    InferenceNotConfiguredError,
    SuiteTenant,
)


def _fake_settings(
    base_url="https://inference.staging.frappe.cloud/openai/v1/",
    model="openai/gpt-6-luna",
    api_key="global-key",
    models_json='{"meet_summary": "openai/gpt-6-sol"}',
    max_context_tokens=64000,
):
    values = {
        "inference_base_url": base_url,
        "inference_model": model,
        "inference_api_key": "****" if api_key else None,
        "inference_models_json": models_json,
        "inference_max_context_tokens": max_context_tokens,
    }
    doc = mock.Mock()
    doc.get.side_effect = values.get
    doc.get_password.side_effect = lambda field, **_: api_key if field == "inference_api_key" else None
    return doc


def _fake_tenant(tenant_key=None):
    tenant = object.__new__(SuiteTenant)
    values = {"inference_api_key": "****" if tenant_key else None}
    tenant.name = "tnt-1"
    tenant.get = values.get
    tenant.get_password = lambda field, **_: tenant_key if field == "inference_api_key" else None
    return tenant


class TestInferenceSettings(unittest.TestCase):
    def test_prefers_per_tenant_key_and_parses_model_overrides(self):
        with mock.patch("frappe.get_cached_doc", return_value=_fake_settings()):
            out = _fake_tenant(tenant_key="tenant-key").get_inference_settings()
        self.assertEqual(
            out,
            {
                "base_url": "https://inference.staging.frappe.cloud/openai/v1",
                "api_key": "tenant-key",
                "model": "openai/gpt-6-luna",
                "models": {"meet_summary": "openai/gpt-6-sol"},
                "max_context_tokens": 64000,
            },
        )

    def test_falls_back_to_global_settings_key(self):
        with mock.patch("frappe.get_cached_doc", return_value=_fake_settings(models_json="")):
            out = _fake_tenant(tenant_key=None).get_inference_settings()
        self.assertEqual(out["api_key"], "global-key")
        self.assertEqual(out["models"], {})

    def test_raises_when_incomplete(self):
        import frappe

        frappe.local.flags = frappe._dict(mute_messages=True)
        frappe.local.message_log = []
        with (
            mock.patch("frappe.get_cached_doc", return_value=_fake_settings(api_key=None)),
            mock.patch(
                "suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant._", side_effect=lambda s: s
            ),
            self.assertRaises(InferenceNotConfiguredError),
        ):
            _fake_tenant(tenant_key=None).get_inference_settings()


if __name__ == "__main__":
    unittest.main()
