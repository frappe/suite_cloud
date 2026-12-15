# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from suite_cloud import mailroom
from suite_cloud.mailroom import MailroomError
from suite_cloud.utils import clear_config_cache

# Set all together or not at all; the form marks them with the same rule (mandatory_depends_on).
CENTRAL_CONNECTION_FIELDS = ("central_url", "central_team", "central_api_key", "central_api_secret")
MAILROOM_CONNECTION_FIELDS = ("mailroom_url", "mailroom_api_key", "mailroom_api_secret")
FLOCK_CONNECTION_FIELDS = ("flock_url", "flock_provisioner_token")
# Mailroom's names of the limits of a new Mail Tenant; each is the field mail_tenant_<name> here.
MAIL_TENANT_LIMITS = (
    "max_domains",
    "max_accounts",
    "max_groups",
    "max_mailing_lists",
    "max_daily_send_limit",
    "default_daily_send_limit",
    "max_disk_gb",
    "default_disk_quota_gb",
)


class SuiteCloudSettings(Document):
    # begin: auto-generated types
    # This code is auto-generated. Do not modify anything in this block.

    from typing import TYPE_CHECKING

    if TYPE_CHECKING:
        from frappe.types import DF

        from suite_cloud.suite_cloud.doctype.tenant_email_account.tenant_email_account import (
            TenantEmailAccount,
        )

        acme_contact_email: DF.Data
        allow_signup: DF.Check
        allow_subaddressed_signups: DF.Check
        auto_create_vms: DF.Check
        central_api_key: DF.Data | None
        central_api_secret: DF.Password | None
        central_image_offering: DF.Data
        central_plan: DF.Data | None
        central_team: DF.Autocomplete | None
        central_url: DF.Data | None
        default_dns_ttl: DF.Int
        default_region: DF.Link | None
        disk_per_site_gb: DF.Int
        flock_environment: DF.Data | None
        flock_provisioner_token: DF.Password | None
        flock_url: DF.Data | None
        mail_tenant_default_daily_send_limit: DF.Int
        mail_tenant_default_disk_quota_gb: DF.Float
        mail_tenant_max_accounts: DF.Int
        mail_tenant_max_daily_send_limit: DF.Int
        mail_tenant_max_disk_gb: DF.Float
        mail_tenant_max_domains: DF.Int
        mail_tenant_max_groups: DF.Int
        mail_tenant_max_mailing_lists: DF.Int
        mail_tenant_raise_limits_with_age: DF.Check
        mailroom_api_key: DF.Data | None
        mailroom_api_secret: DF.Password | None
        mailroom_url: DF.Data | None
        max_sites_per_vm: DF.Int
        memory_per_site_mb: DF.Int
        min_free_site_slots: DF.Int
        public_url: DF.Data | None
        ready_sites_per_region: DF.Int
        reserved_disk_gb: DF.Int
        reserved_memory_mb: DF.Int
        site_dns_zone: DF.Link | None
        suite_app_ref: DF.Data
        suite_app_repo: DF.Data
        tenant_email_accounts: DF.Table[TenantEmailAccount]
        tenant_mail_zone: DF.Data | None
        use_tenant_title_as_sender_name: DF.Check
    # end: auto-generated types

    def validate(self) -> None:
        if self.public_url:
            self.public_url = self.public_url.strip().rstrip("/")
        self.validate_mailroom()
        self.validate_mail_tenant_limits()
        self.validate_flock()
        self.validate_tenant_email_accounts()
        self.validate_hosting()

    def on_update(self) -> None:
        clear_config_cache()

    def validate_mailroom(self) -> None:
        """The API key and the tenants' mail secrets travel to this address."""

        if self.mailroom_url:
            self.mailroom_url = self.mailroom_url.strip().rstrip("/")
        self.validate_connection(MAILROOM_CONNECTION_FIELDS, _("Mailroom"))
        if self.has_value_changed("mailroom_url") and self.mailroom_url:
            if not self.mailroom_url.startswith("https://") and not frappe.conf.developer_mode:
                frappe.throw(_("The Mailroom URL must start with https://."))

    def validate_mail_tenant_limits(self) -> None:
        """Mailroom refuses these too, but only when a tenant signs up."""

        for name in MAIL_TENANT_LIMITS:
            if flt(self.get(f"mail_tenant_{name}")) < 0:
                label = _(self.meta.get_label(f"mail_tenant_{name}"))
                frappe.throw(_("{0} cannot be negative; 0 means unlimited.").format(label))
        limits = self.mail_tenant_limits
        if 0 < limits["max_daily_send_limit"] < limits.get("default_daily_send_limit", 0):
            frappe.throw(_("The Default Daily Send Limit cannot be above the Max Daily Send Limit."))
        if 0 < limits["max_disk_gb"] < limits["default_disk_quota_gb"]:
            frappe.throw(_("The Default Disk Quota cannot be above the Total Disk Quota."))

    @property
    def mail_tenant_limits(self) -> dict:
        """The limits of a new Mail Tenant, by Mailroom's names. A Default Daily Send Limit of 0
        is not sent, so the tenant gets its cluster's default."""

        limits = {
            name: (flt if name.endswith("_gb") else cint)(self.get(f"mail_tenant_{name}"))
            for name in MAIL_TENANT_LIMITS
        }
        if not limits["default_daily_send_limit"]:
            del limits["default_daily_send_limit"]
        return limits

    def validate_flock(self) -> None:
        """The provisioner token and the tenants' Flock secrets travel to this address."""

        if self.flock_url:
            self.flock_url = self.flock_url.strip().rstrip("/")
        self.flock_environment = (self.flock_environment or "").strip() or "production"
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", self.flock_environment):
            frappe.throw(_("The Flock Environment takes lowercase letters, digits and hyphens."))
        if self.has_value_changed("flock_environment") and frappe.db.exists(
            "Suite Tenant", {"flock_project": ["is", "set"]}
        ):
            frappe.throw(_("Tenants already have Flock projects in this environment."))
        self.validate_connection(FLOCK_CONNECTION_FIELDS, _("Flock"))
        if self.has_value_changed("flock_url") and self.flock_url:
            if not self.flock_url.startswith("https://") and not frappe.conf.developer_mode:
                frappe.throw(_("The Flock URL must start with https://."))

    def validate_tenant_email_accounts(self) -> None:
        seen = set()
        for row in self.tenant_email_accounts:
            if row.tenant_type in seen:
                frappe.throw(
                    _("Row {0}: {1} tenants already have an Email Account.").format(row.idx, row.tenant_type)
                )
            seen.add(row.tenant_type)
            if not frappe.db.get_value("Email Account", row.email_account, "enable_outgoing"):
                frappe.throw(
                    _("Row {0}: Email Account {1} does not send.").format(row.idx, row.email_account)
                )

    def get_tenant_email_account(self, tenant_type: str) -> str | None:
        return next(
            (row.email_account for row in self.tenant_email_accounts if row.tenant_type == tenant_type), None
        )

    def validate_hosting(self) -> None:
        if self.central_url:
            self.central_url = self.central_url.strip().rstrip("/")
        self.validate_connection(CENTRAL_CONNECTION_FIELDS, _("Central"))
        if self.central_url and not self.mailroom_url and not self.flags.ignore_mandatory:
            frappe.throw(
                _("Set the Mailroom connection: every hosted site gets mail."), frappe.MandatoryError
            )
        if self.default_region and not frappe.db.get_value("Region", self.default_region, "enabled"):
            frappe.throw(
                _("Region {0} is not enabled; enable it before making it the default.").format(
                    self.default_region
                )
            )
        for field in ("memory_per_site_mb", "disk_per_site_gb"):
            if cint(self.get(field)) < 1:
                frappe.throw(_("{0} must be at least 1.").format(_(self.meta.get_label(field))))
        for field in (
            "max_sites_per_vm",
            "ready_sites_per_region",
            "min_free_site_slots",
            "reserved_memory_mb",
            "reserved_disk_gb",
        ):
            if cint(self.get(field)) < 0:
                frappe.throw(_("{0} cannot be negative.").format(_(self.meta.get_label(field))))
        if cint(self.max_sites_per_vm) < 1:
            frappe.throw(_("A server must take at least one site."))
        self.validate_hosting_zones()

    def validate_connection(self, fields: tuple[str, ...], name: str) -> None:
        if self.flags.ignore_mandatory:  # migrate backfilling defaults must not stop on it
            return
        missing = [f for f in fields if not self.get(f)]
        if missing and len(missing) < len(fields):
            labels = ", ".join(_(self.meta.get_label(f)) for f in missing)
            frappe.throw(
                _("Set {0} too, or clear the whole {1} connection.").format(labels, name),
                frappe.MandatoryError,
            )

    def validate_hosting_zones(self) -> None:
        """It may be the tenant mail zone too: site domains then go one level down
        (``labels.site_domain``)."""

        if self.site_dns_zone and not frappe.db.get_value("DNS Zone", self.site_dns_zone, "dns_provider"):
            frappe.throw(
                _("DNS Zone {0} needs a DNS provider to publish records.").format(self.site_dns_zone)
            )

    @property
    def is_central_configured(self) -> bool:
        return all(self.get(f) for f in CENTRAL_CONNECTION_FIELDS)

    @property
    def is_mailroom_configured(self) -> bool:
        return all(self.get(f) for f in MAILROOM_CONNECTION_FIELDS)

    @property
    def is_flock_configured(self) -> bool:
        return all(self.get(f) for f in FLOCK_CONNECTION_FIELDS)

    @frappe.whitelist()
    def test_flock_connection(self) -> dict:
        """Checks the saved provisioner token."""

        frappe.only_for("System Manager")
        from suite_cloud import flock

        try:
            return flock.get_flock_client().ping()
        except flock.FlockError as e:
            frappe.throw(str(e))

    @frappe.whitelist()
    def test_mailroom_connection(self) -> dict:
        """Checks the saved key, and reads the zone of the tenants' mail domains."""

        frappe.only_for("System Manager")
        try:
            return mailroom.sync_tenant_mail_zone()
        except MailroomError as e:
            frappe.throw(str(e))

    @frappe.whitelist()
    def test_central_connection(self) -> dict:
        """What the API key may do in the team, as Central reports it."""

        frappe.only_for("System Manager")
        from suite_cloud.hosting import central

        return central.get_central_client().my_capabilities()

    @frappe.whitelist()
    def get_central_teams(self) -> list[dict]:
        """``[{value: team id, label}]`` for the team picker, from the credentials on the form,
        saved or not: the connection cannot be saved without a team."""

        frappe.only_for("System Manager")
        from suite_cloud.hosting import central

        secret = self.central_api_secret
        if not secret or self.is_dummy_password(secret):
            secret = self.get_password("central_api_secret", raise_exception=False)
        if not (self.central_url and self.central_api_key and secret):
            frappe.throw(_("Enter the Central URL, API key and secret first."))
        credentials = {"url": self.central_url.strip(), "api_key": self.central_api_key, "api_secret": secret}
        try:
            teams = central.get_central_client(credentials).my_teams()
        except central.CentralError as e:
            frappe.throw(_("Central did not list the teams: {0}").format(e))
        return [{"value": t["name"], "label": team_label(t)} for t in teams]

    @frappe.whitelist()
    def sync_regions(self) -> int:
        frappe.only_for("System Manager")
        from suite_cloud.hosting.doctype.region.region import sync_regions

        return sync_regions()


def team_label(team: dict) -> str:
    """Central's ``label`` is the team name, else the owner's email, else the id."""

    label = team.get("label")
    return f"{label} ({team['name']})" if label and label != team["name"] else team["name"]
