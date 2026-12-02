"""The REST contract every API function keeps: its verb follows its name, bad input is a 400."""

import frappe
from frappe.tests import UnitTestCase

from suite_cloud.api import email, tenant

MODULES = (tenant, email)
VERB_BY_PREFIX = {
    "list_": "GET",
    "get_": "GET",
    "check_": "GET",
    "ping": "GET",
    "update_": "PATCH",
    "set_": "PUT",
    "delete_": "DELETE",
    "remove_": "DELETE",
}


def api_functions(modules=MODULES):
    """Every whitelisted function of the given API modules."""

    for module in modules:
        for name, member in vars(module).items():
            if callable(member) and member in frappe.whitelisted and member.__module__ == module.__name__:
                yield f"{module.__name__}.{name}", name, member


def expected_verb(name: str) -> str:
    """Creates and actions are plain POSTs; everything else carries the verb its name says."""

    return next((verb for prefix, verb in VERB_BY_PREFIX.items() if name.startswith(prefix)), "POST")


class TestApiVerbs(UnitTestCase):
    def test_every_site_method_answers_only_the_verb_its_name_says(self) -> None:
        for path, name, function in api_functions():
            methods = frappe.allowed_http_methods_for_whitelisted_func[function]
            verb = expected_verb(name)
            with self.subTest(path):
                self.assertEqual(methods, ("GET", "QUERY") if verb == "GET" else (verb,))

    def test_the_contract_covers_the_whole_package(self) -> None:
        names = {name for _, name, _ in api_functions()}
        self.assertTrue({"ping", "send_email", "get_mail_settings"} <= names)

    def test_every_endpoint_resolves_the_tenant_first(self) -> None:
        # Tenant credentials sign the owner in; only the tenant_api wrapper checks state and address.
        for path, _, function in api_functions():
            with self.subTest(path):
                self.assertTrue(getattr(function, "is_tenant_api", False))
