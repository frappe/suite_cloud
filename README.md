# Suite Cloud

Suite Cloud creates and manages [Frappe Suite](https://github.com/frappe/suite) sites on Frappe Cloud: signup, servers, sites, domains and Suite's emails. [Mailroom](docs/mailroom.md) runs the mail servers, on its own site. [Flock](docs/flock.md) runs the Meet calls.

## How it works, in short

- **A Suite Tenant** records each customer: its plan, the secret that its site signs in with, and the credentials of its Mail Tenant in Mailroom.
- **Signups and operators** start a site. Suite Cloud creates the Mail Tenant first, then assigns a site and gives it the Suite Tenant's credentials.
- **The site** asks Suite Cloud for its mail settings. Then it calls Mailroom and the mail server directly. Suite Cloud is not in that path.

```
 signup ──▶ Suite Cloud ── client API ──▶ Mailroom ──▶ mail servers
                │    ▲                        ▲              ▲
                │    │ mail settings          │ mail admin   │ mail clients
                ▼    │                        │              │
        Frappe Cloud └──────── Suite site ────┴──────────────┘
```

The app has two modules, and a package for Mailroom:

| Module | Folder | Holds |
| --- | --- | --- |
| **Suite Cloud** | `suite_cloud/suite_cloud` | DNS Zone, DNS Record, Suite Tenant, Tenant Email and Suite Cloud Settings, plus `dns` (provider client, resolver). |
| **Hosting** | `suite_cloud/hosting` | Suite sites on Frappe Cloud: Region, Virtual Machine, Suite Site, Suite Tenant Request, the `central` clients (Central, Pilot, the site's REST API) and the `machines`, `sites`, `domains` and `capacity` steps. |
| (package) | `suite_cloud/mailroom` | The client of Mailroom\'s API, the sync of each Mail Tenant, and the preparation for going back to the earlier release. |

## The pieces

| Record | What it is |
| --- | --- |
| **DNS Zone** | A domain you own, plus the login for the DNS provider that manages it. Suite Cloud publishes the records of site domains there. |
| **DNS Record** | One record that Suite Cloud keeps in a zone for a site domain. It is created and removed with the site domain. |
| **Suite Tenant** | One customer, for example a hosted Suite site: its secret, title, contact email, total disk quota, and the id, secret and status of its Mail Tenant in Mailroom. |
| **Region** | A Frappe Cloud region, synced from Central. Sites and servers go only to regions an operator enabled. An optional Mail Region is the Mailroom region of its tenants' mail (else Mailroom's default cluster). The proxy zone that Central serves the region's sites under is learned from the region's first server. |
| **Virtual Machine** | A Frappe Cloud server Suite Cloud created in its Central team. Each one boots Pilot, is checked against its region's proxy zone and gets the Suite app from git; it then takes up to its Max Sites sites. |
| **Suite Site** | A Suite site on a server: waiting in the region's pool, or assigned to a tenant, connected to Suite Cloud, given the domain `<label>.<site zone>` and a mail domain `<label>.<tenant mail zone>`, and then invites the tenant's owner. |
| **Suite Tenant Request** | One request for a hosted workspace: the email, the organization, and a label made from it (Acme Inc. gives acme, or acme-2 when taken) unless one is given. Once the site can send mail, it invites the owner to an account at the tenant's mail domain, and the owner chooses their password when they accept. A signup through the public API confirms its email with a one-time code; one an operator creates in the desk is processed at once. Its Progress table lists every step from the code to the owner's invite, with when it ran and how long it took, and the form shows a progress bar while it runs. |
| **Tenant Email** | One email Suite Cloud sent for a tenant's site: its type (e.g. `password-reset`), recipient, the Email Account that sent it, and whether it was sent. Kept 90 days. |
| **Suite Cloud Settings** | The public URL, DNS time-to-live, signup, the Email Account that each tenant type's sites send through, and the Frappe Cloud and Mailroom connections. |

## Install

```sh
bench get-app https://github.com/frappe/suite_cloud
bench --site yoursite install-app suite_cloud
```

Operators are System Managers. Installing creates one role, **Suite Tenant**, without desk access:
every Suite Tenant names an owner, a User holding that role, and requests signed with the tenant's
secret run as that owner. The role opens the owner's
own Suite Tenants and Suite Sites, and the app narrows each list to them. On the Suite Tenant
itself an owner may change only the title and the contact email; everything else sits at
permission level 1, for System Managers.

## Hosting Suite sites on Frappe Cloud

Frappe Cloud's control plane, Central, creates servers; Pilot, the bench agent on each server, creates sites on it. Central has no API for sites, so Suite Cloud asks Central for a bench token (`get_bench_link`) and drives Pilot's Admin API with it.

1. **Central.** Create a user for Suite Cloud with an API key, and a team where that user holds a team-wide role with `server:create`, `server:view`, `cluster:view` and `server:console`. The team's spend limit bounds how many servers Suite Cloud can create. Enter the URL, team, key and secret in the **Frappe Cloud** tab of Suite Cloud Settings and run **Test Central Connection**.
2. **Mailroom.** [Connect to Mailroom](docs/mailroom.md#connect-to-mailroom). Every hosted site gets mail, so this is required.
3. **Flock.** [Connect to Flock](docs/flock.md#connect-to-flock) so hosted sites get Meet. Without it, sites are set up without Meet.
4. **Regions.** Run **Sync Regions**, then enable the regions to host in, optionally with the Mail Region of their tenants (else Mailroom's default cluster). Pick the default region. The proxy zone, `<region>.<Central wildcard domain>`, is learned from each region's first server.
5. **Site zone.** Pick a site DNS zone with a DNS provider. It can be Mailroom's Tenant Mail Zone: a tenant labelled `acme` then gets the mail domain `acme.<zone>` and the site domain `acme.sites.<zone>`, since the site's CNAME cannot share a name with the mail domain's records.
6. **Servers.** Create a Virtual Machine in a region, or turn on **Create Servers Automatically**. Each one is created on Central, waits for Pilot, is checked (its wildcard zone must be a zone of the region, and equal the proxy zone the region's first server reported; production mode on), and installs Suite from the repository and branch in Settings. Verify Host gives Pilot the ACME Contact Email as its Let's Encrypt email when it has none (Pilot v0.0.74-pre-alpha and later keep it); a server whose Pilot has no email takes sites but no site or custom domains.
7. **Sites.** Each enabled region keeps **Ready Sites per Region** sites with Suite installed. **Create Hosted Site** on a Suite Tenant, or a signup, claims the oldest one, else creates one. The site gets the Suite Tenant's credentials, reads its mail settings from Suite Cloud, and turns **Active**. While Mailroom is not available, it waits. The site domain and the mail domain follow and never hold up Active. Once the mail domain is verified, Suite Cloud has the site invite the owner (Suite's own Mail Account Request, Suite Admin, valid 7 days) to `username@<label>.<tenant mail zone>`. The owner chooses their password when they accept; **Resend Invite** sends it again, or a fresh one once it expired.

Suite Cloud sends the emails Suite itself sends, such as the owner's invite, password resets and share notices: the site names the email and its parameters, and Suite Cloud renders it from its own template and sends it immediately through the Email Account that **Tenant Email** in Suite Cloud Settings sets for the tenant's type. Set one before the first site is created, or the owner's invite cannot go out; see [docs/api/email.md](docs/api/email.md). Any other mail of a site, such as Frappe's own notifications, goes through an Email Account the site owner sets up.

**Login as Administrator** on a Suite Site opens a fresh session; **Drop Site** deletes the site and its site domain records; the mail domain and its mailboxes stay with the tenant until it is archived with its data. Signup is off until **Allow Signup** is checked; see [docs/api/signup.md](docs/api/signup.md).

## API

Suite Cloud serves one REST API at `/api/v2/method/suite_cloud.api.<module>.<method>`, documented in [docs/api](docs/api/README.md).

The **tenant API** lets a Suite Tenant's site read its profile and [mail settings](docs/api/tenant.md#get_mail_settings), change its title and contact email, and send Suite's emails. The site authenticates with the tenant's id and secret in an `Authorization: Tenant <id>:<secret>` header. A request from outside its allowed addresses is refused. The mail directory API is in Mailroom.

The verb follows the method name (`list_` and `get_` are GETs, `update_` a PATCH, `set_` a PUT, `delete_` and `remove_` a DELETE, the rest POSTs), parameters travel as JSON, the result sits under `data`, and an error answers `{"errors": [{"type", "message"}]}` with a REST status code. Each tenant may make 300 requests per minute.

## Configuration

All configuration lives in Suite Cloud Settings; `site_config.json` is used only to allow the [switch to Mailroom](docs/mailroom.md#switch-a-site-that-served-mail-itself).

## Scheduled work

| When | What |
| --- | --- |
| Every 5 minutes | Send the tenant changes that Mailroom has not confirmed; read every Virtual Machine from Central and drive unfinished ones on; drive Suite Sites that are mid-way, and their mail domains; start signups again that wait; top up each region's pool of ready sites. |
| Hourly | Read the Tenant Mail Zone from Mailroom; add a server to a region short of free site slots, when servers are created automatically. |
| Daily | Verify the DNS Records that Suite Cloud manages; sync regions and every server from Central, marking a server Central no longer lists Terminated; expire stale signups and forget their passwords. |

## Development

[docs/development.md](docs/development.md) sets up a development site step by step: the bench, tests and lint, DNS, Mailroom, a Cloudflare tunnel and Frappe Cloud.

```sh
bench --site yoursite run-tests --app suite_cloud --test-category all
```

Tests live next to their module: `suite_cloud/tests` for the generic app (settings, fixtures), `suite_cloud/hosting/tests` for hosting, with fakes of Central, Pilot and the site's REST API, and `suite_cloud/mailroom/tests` for Mailroom, with a fake of its client API. Nothing reaches a real server or a real DNS provider. CI (`.github/workflows/ci.yml`) runs one job for each of these folders, plus Ruff.

## License

AGPL-3.0
