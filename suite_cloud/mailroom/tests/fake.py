"""An in-process stand-in for Mailroom's client API, behind the client factory. It keeps the rules
that Suite Cloud relies on: one tenant for each reference, a new secret for each repeated create,
and archiving for good."""

import itertools
import secrets
from contextlib import contextmanager
from unittest.mock import patch

from suite_cloud.mailroom import MailroomRejectedError, MailroomUnavailableError


class FakeMailroom:
    def __init__(self, zone: str | None) -> None:
        self.zone = zone
        self.ids = itertools.count(1)
        self.tenants: dict[str, dict] = {}
        self.domains: dict[str, dict] = {}  # name -> {tenant, records_published, is_live}
        self.taken: set[str] = set()
        self.calls: list[tuple] = []
        self.down = False
        self.records_published = True
        self.resolves = True

    @contextmanager
    def install(self):
        with patch("suite_cloud.mailroom.get_mailroom_client", return_value=self):
            yield self

    # --- helpers for tests --------------------------------------------------------

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]

    def called(self, name: str, **arguments) -> None:
        if self.down:
            raise MailroomUnavailableError("down")
        self.calls.append((name, arguments))

    def find(self, tenant: str) -> dict:
        if tenant not in self.tenants:
            raise MailroomRejectedError(f"Tenant {tenant} was not found.", "DoesNotExistError", 404)
        return self.tenants[tenant]

    # --- the client's methods -------------------------------------------------------

    def ping(self) -> dict:
        self.called("ping")
        return {"client": "suite-cloud@frappe.test", "tenant_mail_zone": self.zone}

    def list_mail_regions(self) -> list[dict]:
        self.called("list_mail_regions")
        return [{"code": "blr", "title": "Bengaluru"}]

    def create_tenant(self, reference: str, title: str, contact_email: str, **values) -> dict:
        self.called("create_tenant", reference=reference, title=title, **values)
        tenant = next((t for t in self.tenants.values() if t["reference"] == reference), None)
        if tenant and tenant["status"] == "Archived":
            raise MailroomRejectedError("The tenant is archived.", "DuplicateEntryError", 409)
        if not tenant:
            tenant = {
                "tenant": f"mail-tenant-{next(self.ids)}",
                "reference": reference,
                "title": title,
                "contact_email": contact_email,
                "status": "Active",
                "jmap_url": "https://mail.blr.example.test",
                "limits": values.get("limits") or {},
                "client_type": values.get("client_type", "Other"),
                "raise_limits_with_age": values.get("raise_limits_with_age", True),
                "usage": {"domains": 0},
            }
            self.tenants[tenant["tenant"]] = tenant
        tenant["secret"] = secrets.token_hex(8)
        return dict(tenant)

    def get_tenant(self, tenant: str) -> dict:
        self.called("get_tenant", tenant=tenant)
        return {key: value for key, value in self.find(tenant).items() if key != "secret"}

    def update_tenant(self, tenant: str, **values) -> dict:
        self.called("update_tenant", tenant=tenant, **values)
        self.find(tenant).update(values)
        return dict(self.find(tenant))

    def rotate_secret(self, tenant: str) -> str:
        self.called("rotate_secret", tenant=tenant)
        self.find(tenant)["secret"] = secrets.token_hex(8)
        return self.find(tenant)["secret"]

    def suspend_tenant(self, tenant: str) -> dict:
        return self.set_status("suspend_tenant", tenant, "Suspended")

    def resume_tenant(self, tenant: str) -> dict:
        return self.set_status("resume_tenant", tenant, "Active")

    def archive_tenant(self, tenant: str, delete_data: bool = False) -> dict:
        self.find(tenant)["data_deleted"] = delete_data or self.find(tenant).get("data_deleted", False)
        return self.set_status("archive_tenant", tenant, "Archived", delete_data=delete_data)

    def set_status(self, name: str, tenant: str, status: str, **arguments) -> dict:
        self.called(name, tenant=tenant, **arguments)
        doc = self.find(tenant)
        if doc["status"] == "Archived" and status != "Archived":
            raise MailroomRejectedError("The tenant is archived.", "ValidationError", 422)
        doc["status"] = status
        return {"tenant": tenant, "status": status}

    def check_hosted_domain(self, label: str, tenant: str | None = None) -> dict:
        self.called("check_hosted_domain", label=label, tenant=tenant)
        name = f"{label}.{self.zone}"
        domain = self.domains.get(name)
        is_own = bool(domain and tenant and domain["tenant"] == tenant)
        return {"domain": name, "is_available": is_own or not (domain or label in self.taken)}

    def create_hosted_domain(self, tenant: str, label: str) -> dict:
        self.called("create_hosted_domain", tenant=tenant, label=label)
        name = f"{label}.{self.zone}"
        if self.domains.setdefault(name, {"tenant": tenant, "is_live": False})["tenant"] != tenant:
            raise MailroomRejectedError(f"Domain {name} is not available.", "DuplicateEntryError", 409)
        self.find(tenant)["usage"]["domains"] = 1
        return {"domain": name, "is_live": self.domains[name]["is_live"]}

    def verify_hosted_domain(self, tenant: str, domain: str) -> dict:
        self.called("verify_hosted_domain", tenant=tenant, domain=domain)
        self.domains[domain]["is_live"] = self.records_published and self.resolves
        return {
            "domain": domain,
            "records_published": self.records_published,
            "is_live": self.domains[domain]["is_live"],
        }
