# Tenant

Module `suite_cloud.api.tenant`. The conventions are in the [overview](README.md).

## `ping`

`GET tenant.ping`

Checks the credentials and returns the tenant profile.

```json
{
  "tenant": "0199e1a2-3b4c-7d5e-8f60-123456789abc",
  "status": "Active",
  "title": "Acme",
  "contact_email": "it@acme.example",
  "enabled": true,
  "allowed_ips": ["203.0.113.10/32"],
  "has_mail": true,
  "has_meet": true,
  "limits": {"max_disk_gb": 500},
  "usage": {"emails_sent": 182}
}
```

`allowed_ips` are the only addresses that can use the secret: the Allowed IP Addresses of the tenant and the public addresses of its hosted site's server. An empty list allows any address. `has_mail` is `true` when `get_mail_settings` has something to return, and `has_meet` when `get_meet_settings` has. `max_disk_gb` is the disk of the tenant's plan, and 0 means unlimited. It does not limit the quotas of the tenant's accounts. `emails_sent` counts the [emails](email.md) that the tenant's sites sent through Suite Cloud this calendar month.

The mail limits and the mail usage are in Mailroom's `tenant.ping`.

## `get_mail_settings`

`GET tenant.get_mail_settings`

Returns what the tenant's site needs to use mail:

```json
{
  "mailroom_url": "https://mailroom.example.com",
  "mail_tenant": "01a23124-8a71-73aa-bcb8-9cbb1eadb3f6",
  "mail_tenant_secret": "…",
  "jmap_url": "https://mail.bom.example.com"
}
```

The site uses `mail_tenant` and `mail_tenant_secret` for Mailroom's tenant API, at `mailroom_url`. `jmap_url` is the mail server. It is `null` until the Mail Tenant has a cluster.

Call it when the site's Suite Cloud credentials change. Call it again when Mailroom refuses the mail credentials, because an operator can replace the secret. Store the secret encrypted, and do not write it to a log.

A tenant without mail gets a 422 `MailNotConfiguredError`.

## `get_meet_settings`

`GET tenant.get_meet_settings`

Returns what the tenant's site needs to run Meet calls on [Flock](../flock.md):

```json
{
  "flock_url": "https://flock.example.com",
  "flock_project": "p-0f6c2d4b9a8e4c1d8f3a2b1c0d9e8f7a",
  "flock_secret": "…"
}
```

The site's backend calls Flock's `/v1` API at `flock_url`, with `flock_secret` as its bearer token. Browsers never get the secret.

Call it when the site's Suite Cloud credentials change. Call it again when Flock answers `invalid_credentials`, because an operator can replace the secret, and repeat the refused call once. `project_suspended` means the tenant is suspended: asking again does not help. Store the secret encrypted, and do not write it to a log.

A tenant without a Flock project gets a 422 `MeetNotConfiguredError`.

## `update_tenant_profile`

`PATCH tenant.update_tenant_profile`

| Parameter | Type | Meaning |
| --- | --- | --- |
| `title` | string | The tenant's workspace name, shown to operators. It cannot be empty. |
| `contact_email` | string | Where Suite Cloud sends tenant-specific notices. An empty string puts it back to the owner's email. |

Only the fields that you pass change. Suite Cloud sends them to Mailroom too. Returns the tenant profile, as `ping` does.
