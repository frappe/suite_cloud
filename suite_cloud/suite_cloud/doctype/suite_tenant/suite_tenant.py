# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import ipaddress
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid7

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, get_first_day, now, now_datetime, today

from suite_cloud.flock import FlockError
from suite_cloud.flock import projects as flock_projects
from suite_cloud.hosting import checkpoint
from suite_cloud.mailroom import MailroomError, tenants
from suite_cloud.permissions import TENANT_ROLE, assert_can_own
from suite_cloud.utils import get_config, log_exception


class MailNotConfiguredError(frappe.ValidationError):
    """The tenant has no Mail Tenant yet, so its site has no mail to set up."""

    http_status_code = 422


class MeetNotConfiguredError(frappe.ValidationError):
    """The tenant has no Flock project yet, so its site has no Meet to set up."""

    http_status_code = 422


class InferenceNotConfiguredError(frappe.ValidationError):
    """Inference is not configured for this tenant."""

    http_status_code = 422


class SuiteTenant(Document):
    # begin: auto-generated types
    # This code is auto-generated. Do not modify anything in this block.

    from typing import TYPE_CHECKING

    if TYPE_CHECKING:
        from frappe.types import DF

        allowed_ips: DF.SmallText | None
        archived_at: DF.Datetime | None
        contact_email: DF.Data | None
        delete_mail_data: DF.Check
        enabled: DF.Check
        flock_project: DF.Data | None
        flock_project_status: DF.Data | None
        flock_secret: DF.Password | None
        flock_site_uuid: DF.Data | None
        flock_sync_error: DF.SmallText | None
        flock_sync_key: DF.Data | None
        jmap_url: DF.Data | None
        mail_sync_error: DF.SmallText | None
        mail_sync_key: DF.Data | None
        mail_tenant: DF.Data | None
        mail_tenant_secret: DF.Password | None
        mail_tenant_status: DF.Data | None
        max_disk_gb: DF.Float
        site_ips: DF.SmallText | None
        user: DF.Link
        secret: DF.Password | None
        title: DF.Data
        status: DF.Literal["Active", "Suspended", "Archived"]
        tenant_type: DF.Literal["Suite Site", "Team", "Development"]
    # end: auto-generated types

    # --- lifecycle ------------------------------------------------------------

    def autoname(self) -> None:
        self.name = str(uuid7())

    def before_insert(self) -> None:
        self.status = "Active"
        self.new_secret = self.generate_secret()

    def validate(self) -> None:
        if not self.is_new():
            self.keep_mail_state()
        self.title = (self.title or "").strip()
        if self.contact_email:
            self.contact_email = self.contact_email.strip().lower()
            if not frappe.utils.validate_email_address(self.contact_email):
                frappe.throw(_("{0} is not a valid email address.").format(self.contact_email))
        self.allowed_ips = "\n".join(str(n) for n in parse_networks(self.allowed_ips))
        if self.user and (self.is_new() or self.has_value_changed("user")):
            assert_can_own(self.user)  # a missing owner is the mandatory check's to report
        if flt(self.max_disk_gb) < 0:
            frappe.throw(_("Total Disk Quota cannot be negative; 0 means unlimited."))

    def keep_mail_state(self) -> None:
        """Jobs write these fields without a new timestamp, so a form that was opened earlier can
        still be saved. Its old values would unlink the Mail Tenant, lose its secret or undo a sync.
        The row is locked, so no job writes them before this save is done."""

        stored = frappe.db.get_value(
            self.doctype,
            self.name,
            (*tenants.STATE_FIELDS, *flock_projects.STATE_FIELDS),
            as_dict=True,
            for_update=True,
        )
        self.update(stored or {})

    def on_update(self) -> None:
        before = self.get_doc_before_save()
        if before and any(before.get(field) != self.get(field) for field in tenants.SYNCED_FIELDS):
            tenants.request_sync(self)
        if before and before.enabled != self.enabled:
            flock_projects.request_sync(self)

    def on_trash(self) -> None:
        self.assert_no_live_site()
        if self.status != "Archived":
            frappe.throw(_("Archive the tenant before deleting it."))
        tenants.assert_no_domains(self)

    # --- secrets --------------------------------------------------------------

    def generate_secret(self) -> str:
        secret = frappe.generate_hash(length=40)
        self.secret = secret
        return secret

    @frappe.whitelist()
    def rotate_secret(self) -> str:
        """Returns the new secret once; it is stored encrypted and never shown again. A hosted
        site gets it at once."""

        frappe.only_for("System Manager")
        from suite_cloud.hosting.central.site import SiteError, get_api_host

        if site := self.get_live_site():
            try:
                get_api_host(site)  # checked first: a site that cannot get the new secret keeps the old one
            except SiteError as e:
                frappe.throw(str(e))
        secret = self.generate_secret()
        self.save(ignore_permissions=True)
        if site:
            checkpoint()  # the site checks the new secret with Suite Cloud before it keeps it
            push_secret_to_site(site)
        return secret

    # --- hosting ----------------------------------------------------------------

    def get_live_site(self) -> Document | None:
        name = frappe.db.get_value("Suite Site", {"tenant": self.name, "status": ["!=", "Dropped"]}, "name")
        return frappe.get_doc("Suite Site", name) if name else None

    def assert_no_live_site(self) -> None:
        if site := frappe.db.get_value("Suite Site", {"tenant": self.name, "status": ["!=", "Dropped"]}):
            frappe.throw(_("Drop the tenant's site {0} first.").format(site))

    @frappe.whitelist()
    def create_hosted_site(self, label: str, region: str | None = None) -> str:
        """Claims a ready site of the region for the tenant, or creates one."""

        frappe.only_for("System Manager")
        from suite_cloud.hosting import capacity, labels

        if self.tenant_type != "Suite Site":
            frappe.throw(_("Only a Suite Site tenant gets a hosted site."))
        self.assert_no_live_site()
        region = capacity.assert_region_enabled(region or get_config("default_region"))
        label = labels.validate_label(label)
        with desk_errors():
            tenants.ensure_mail_tenant(self.name, region)  # before the site, which asks for it
            labels.assert_label_available(label, tenant=self.name)
        return capacity.claim_site(self.name, label, region)

    @frappe.whitelist()
    def create_mail_tenant(self) -> None:
        """For a tenant whose site Suite Cloud does not host."""

        frappe.only_for("System Manager")
        with desk_errors():
            tenants.ensure_mail_tenant(self.name)

    @frappe.whitelist()
    def create_flock_project(self) -> None:
        """For a tenant whose site Suite Cloud does not host, or one that has none yet."""

        frappe.only_for("System Manager")
        if not flock_projects.flock.is_configured():
            frappe.throw(_("Set the Flock connection in Suite Cloud Settings first."))
        with desk_errors():
            flock_projects.ensure_flock_project(self.name)

    @frappe.whitelist()
    def rotate_flock_secret(self) -> None:
        """The old secret stops at once. A hosted site is told to get the new one from Suite Cloud;
        any other site gets it when Flock refuses the old one."""

        frappe.only_for("System Manager")
        self.assert_meet_configured()
        with desk_errors():
            flock_projects.rotate_secret(self)
        if site := self.get_live_site():
            push_secret_to_site(site)

    @frappe.whitelist()
    def rotate_mail_secret(self) -> None:
        """The old secret stops at once. A hosted site is told to get the new one from Suite Cloud;
        any other site gets it when Mailroom refuses the old one."""

        frappe.only_for("System Manager")
        self.assert_mail_configured()
        with desk_errors():
            tenants.rotate_secret(self)
        if site := self.get_live_site():
            push_secret_to_site(site)

    # --- state ----------------------------------------------------------------

    @frappe.whitelist()
    def suspend(self) -> None:
        # The key keeps authenticating so the tenant gets a 403 naming the suspension, not a bare 401.
        frappe.only_for("System Manager")
        if self.status == "Archived":
            frappe.throw(_("An archived tenant cannot be suspended."))
        self.db_set({"status": "Suspended"})
        tenants.request_sync(self)
        flock_projects.request_sync(self)

    @frappe.whitelist()
    def resume(self) -> None:
        frappe.only_for("System Manager")
        if self.status == "Archived":
            frappe.throw(_("An archived tenant cannot be resumed."))
        self.db_set({"enabled": 1, "status": "Active"})
        tenants.request_sync(self)
        flock_projects.request_sync(self)

    @frappe.whitelist()
    def archive(self, delete_data: bool = False) -> None:
        """Locks the tenant out, here and in Mailroom. With ``delete_data``, Mailroom also deletes its
        mail data."""

        frappe.only_for("System Manager")
        self.assert_no_live_site()
        self.db_set({"enabled": 0, "status": "Archived", "archived_at": now()})
        if delete_data:
            self.db_set("delete_mail_data", 1)
        tenants.request_sync(self)
        flock_projects.request_sync(self)

    # --- limits -----------------------------------------------------------------

    def sent_email_count(self) -> int:
        """Emails the tenant's sites sent through Suite Cloud this calendar month."""

        filters = {"tenant": self.name, "status": "Sent", "sent_at": [">=", get_first_day(today())]}
        return frappe.db.count("Tenant Email", filters)

    # --- helpers ----------------------------------------------------------------

    def get_mail_settings(self) -> dict:
        """What the tenant's site needs to reach Mailroom and its mail server."""

        self.assert_mail_configured()
        tenants.fill_jmap_url(self)
        return {
            "mailroom_url": get_config("mailroom_url"),
            "mail_tenant": self.mail_tenant,
            "mail_tenant_secret": self.get_password("mail_tenant_secret"),
            "jmap_url": self.jmap_url,
        }

    def get_meet_settings(self) -> dict:
        """What the tenant's site needs to run Meet calls on Flock."""

        self.assert_meet_configured()
        return {
            "flock_url": get_config("flock_url"),
            "flock_project": self.flock_project,
            "flock_secret": self.get_password("flock_secret"),
        }

    def get_inference_settings(self) -> dict:
        """What the tenant's site needs for shared OpenAI-compatible inference (e.g. Grove)."""
        import json

        settings = frappe.get_cached_doc("Suite Cloud Settings")
        base_url = (settings.get("inference_base_url") or "").strip().rstrip("/")
        model = (settings.get("inference_model") or "").strip()
        api_key = (
            self.get_password("inference_api_key", raise_exception=False)
            if self.get("inference_api_key")
            else None
        ) or (
            settings.get_password("inference_api_key", raise_exception=False)
            if settings.get("inference_api_key")
            else None
        )
        if not (base_url and api_key and model):
            frappe.throw(
                _("Inference is not configured for tenant {0}.").format(self.name),
                InferenceNotConfiguredError,
            )
        models = {}
        raw_models = settings.get("inference_models_json")
        if raw_models:
            try:
                parsed = json.loads(raw_models) if isinstance(raw_models, str) else raw_models
                if isinstance(parsed, dict):
                    models = {str(k): str(v) for k, v in parsed.items() if k and v}
            except ValueError:
                pass
        return {
            "base_url": base_url,
            "api_key": api_key,
            "model": model,
            "models": models,
            "max_context_tokens": int(settings.get("inference_max_context_tokens") or 32000),
        }

    def assert_meet_configured(self) -> None:
        if not self.flock_project:
            frappe.throw(
                _("Tenant {0} is not set up for Meet yet.").format(self.name), MeetNotConfiguredError
            )

    def assert_mail_configured(self) -> None:
        if not self.mail_tenant:
            frappe.throw(
                _("Tenant {0} is not set up for Mail yet.").format(self.name), MailNotConfiguredError
            )

    def get_site_hosts(self) -> set[str]:
        """The host names of the tenant's hosted sites; none for a tenant whose site Suite Cloud
        does not host."""

        sites = frappe.get_all(
            "Suite Site", {"tenant": self.name, "status": ["!=", "Dropped"]}, ["name", "hostname"]
        )
        domains = frappe.get_all(
            "Suite Site Domain", {"parent": ["in", [s.name for s in sites] or [""]]}, pluck="domain"
        )
        return {host.lower() for host in [*(s.hostname for s in sites), *domains] if host}

    @property
    def allowed_networks(self) -> list:
        """The operator's list and the addresses of the tenant's hosted site."""

        return parse_networks("\n".join(filter(None, (self.allowed_ips, self.site_ips))))

    def allows_ip(self, ip: str | None) -> bool:
        """Whether a request from ``ip`` may use the tenant's secret. No list means any address."""

        networks = self.allowed_networks
        if not networks:
            return True
        try:
            address = ipaddress.ip_address((ip or "").strip())
        except ValueError:
            return False
        return any(address in network for network in networks)

    def to_api(self) -> dict:
        return {
            "tenant": self.name,
            "status": self.status,
            "title": self.title,
            "contact_email": self.contact_email,
            "enabled": bool(self.enabled),
            "allowed_ips": [str(network) for network in self.allowed_networks],
            "has_mail": bool(self.mail_tenant),
            "has_meet": bool(self.flock_project),
            "limits": {"max_disk_gb": self.max_disk_gb},
            "usage": {"emails_sent": self.sent_email_count()},
        }


@contextmanager
def desk_errors() -> Iterator[None]:
    """Mailroom's and Flock's refusals and outages as messages for the operator who clicked."""

    try:
        yield
    except (MailroomError, FlockError) as e:
        frappe.throw(str(e))


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def owner_query(
    doctype: str, txt: str, searchfield: str, start: int, page_len: int, filters: dict | None
) -> list:
    """Link search for the owner: enabled users holding the Suite Tenant role. Operators only:
    the list names every tenant owner."""

    frappe.only_for("System Manager")
    return frappe.get_all(
        "User",
        filters=[["Has Role", "role", "=", TENANT_ROLE], ["User", "enabled", "=", 1]],
        or_filters=[
            ["User", "name", "like", f"%{txt}%"],
            ["User", "email", "like", f"%{txt}%"],
            ["User", "full_name", "like", f"%{txt}%"],
        ],
        fields=["name", "full_name"],
        order_by="name",
        start=start,
        page_length=page_len,
        as_list=True,
        distinct=True,
    )


def push_secret_to_site(site) -> None:
    """An Active site gets the new secret now, and reads its mail settings again; otherwise
    Configure runs again and does both."""

    from suite_cloud.hosting import sites

    if site.status == "Active":
        try:
            sites.configure_suite(site, site.get_site_client())
            return
        except Exception:
            log_exception(f"New secret could not reach Suite Site {site.name}", site)
    if site.suite_configured:
        site.db_set("suite_configured", 0)
        if site.status == "Active":
            site.db_set("status", "Assigned")
        sites.enqueue_provision(site.name)


def parse_networks(text: str | None) -> list:
    """Addresses or CIDR ranges, one per line; a single address is its own /32 or /128."""

    networks = []
    for line in (text or "").splitlines():
        value = line.strip()
        if not value:
            continue
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            frappe.throw(_("{0} is not an IP address or CIDR range.").format(value))
    return networks
