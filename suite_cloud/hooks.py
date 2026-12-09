app_name = "suite_cloud"
app_title = "Suite Cloud"
app_publisher = "Frappe"
app_description = "Creates and manages Frappe Suite sites on Frappe Cloud"
app_email = "developers@frappe.io"
app_license = "agpl-3.0"

# Send non-GET requests for this app's endpoints as native `application/json`
# bodies instead of form-encoded, per-key JSON-stringified values.
use_json_request_body = True

# ============================================================================
# Lifecycle
# ============================================================================
after_install = "suite_cloud.install.after_install"
after_migrate = "suite_cloud.install.after_migrate"
after_request = ["suite_cloud.api.tenant.trim_errors"]
auth_hooks = ["suite_cloud.api.tenant.authenticate"]

# ============================================================================
# Permissions: tenant owners reach only the rows of the tenants they own
# ============================================================================
PERMISSIONS = "suite_cloud.permissions"
TENANT_OWNED_DOCTYPES = ("Suite Site",)
permission_query_conditions = {
    "Suite Tenant": f"{PERMISSIONS}.tenant_query_conditions",
    **{doctype: f"{PERMISSIONS}.tenant_document_query_conditions" for doctype in TENANT_OWNED_DOCTYPES},
}
has_permission = {
    "Suite Tenant": f"{PERMISSIONS}.has_tenant_permission",
    **{doctype: f"{PERMISSIONS}.has_tenant_document_permission" for doctype in TENANT_OWNED_DOCTYPES},
}
doc_events = {"User": {"validate": f"{PERMISSIONS}.keep_owner_role"}}

# ============================================================================
# Scheduled tasks
# ============================================================================
scheduler_events = {
    "cron": {
        "*/5 * * * *": [
            "suite_cloud.mailroom.tenants.sync_pending_tenants",
            "suite_cloud.flock.projects.sync_pending_projects",
            "suite_cloud.flock.projects.backfill_projects",
            "suite_cloud.hosting.machines.refresh_fleet",
            "suite_cloud.hosting.sites.poll_pending_sites",
            "suite_cloud.hosting.doctype.suite_tenant_request.suite_tenant_request.resume_requests",
            "suite_cloud.hosting.capacity.ensure_site_pool",
        ],
    },
    "hourly": [
        "suite_cloud.mailroom.sync_tenant_mail_zone_job",
        "suite_cloud.hosting.capacity.ensure_capacity",
    ],
    "daily": [
        "suite_cloud.suite_cloud.doctype.dns_record.dns_record.verify_all_dns_records",
        "suite_cloud.hosting.machines.sync_fleet",
        "suite_cloud.hosting.doctype.suite_tenant_request.suite_tenant_request.expire_requests",
    ],
}

default_log_clearing_doctypes = {"Tenant Email": 90}

export_python_type_annotations = True
require_type_annotated_api_methods = True

# Frappe v17 gives a new user a random ID. The tests still create users by email and use it as the ID.
email_as_user_id_in_tests = True
