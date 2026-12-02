# Development setup

This guide sets up a development site for Suite Cloud. Each part builds on the parts before it, so stop when you have what your work needs:

| Work on | You need |
| --- | --- |
| The APIs, DocTypes and the test suite | [A bench and a site](#1-a-bench-and-a-site) and [tests and lint](#2-tests-and-lint) |
| Hosting Suite sites on Frappe Cloud | Also [a DNS zone](#3-a-dns-zone), [Mailroom](#4-mailroom), [a Cloudflare tunnel](#5-a-cloudflare-tunnel) and [Frappe Cloud](#6-frappe-cloud) |

The tests need none of the outside services. They use fakes of Mailroom, Central, Pilot, the hosted site and the DNS providers.

## 1. A bench and a site

Suite Cloud runs on Frappe `develop` with Python 3.14, MariaDB and Redis.

1. Create a bench: `bench init --python python3.14 suite-bench`.
2. Get the app: `bench get-app https://github.com/frappe/suite_cloud`.
3. Install the development tools: `bench setup requirements --dev`.
4. Create a site: `bench new-site suite-cloud.localhost`.
5. Install the app: `bench --site suite-cloud.localhost install-app suite_cloud`.
6. Turn on developer mode: `bench --site suite-cloud.localhost set-config developer_mode 1`.
7. Start the bench: `bench start`.

Open `http://suite-cloud.localhost:8000/desk` and log in as Administrator. All settings are in **Suite Cloud Settings**. The app does not read `site_config.json`.

Run `bench --site suite-cloud.localhost migrate` after you pull changes or edit a DocType's JSON.

## 2. Tests and lint

The tests run on a site that allows them:

```sh
bench --site suite-cloud.localhost set-config allow_tests true
bench --site suite-cloud.localhost run-tests --app suite_cloud --module suite_cloud.hosting.tests.test_signup
```

CI runs each test module on its own, in three jobs: Core (`suite_cloud/tests`), Mailroom (`suite_cloud/mailroom/tests`) and Hosting (`suite_cloud/hosting/tests`). Run the modules of the folder you changed.

Run the tests on a site of their own, not on one with real tenants.

Lint with the Ruff version CI pins:

```sh
uvx ruff@0.14.10 check .
uvx ruff@0.14.10 format --check .
```

Or install the hooks once with `pre-commit install`. They run the same Ruff version on each commit.

## 3. A DNS zone

A DNS Zone is a domain whose records Suite Cloud writes through the DNS provider's API. Site domains need one.

1. Get a domain for development. Do not use a production domain.
2. Point the name servers of the domain at a provider that Suite Cloud supports, for example DigitalOcean or Cloudflare.
3. Create an API token at the provider with write access to the records of the domain.
4. In the desk, create a **DNS Zone** with the domain as **Domain Name**.
5. Select the **DNS Provider** and enter the **Token**. For Cloudflare, also enter the **Zone ID**.
6. Make sure that **Enabled** is checked.

The site zone can be the same as Mailroom's Tenant Mail Zone. Then site domains go under `sites`, for example `acme.sites.example.com`.

## 4. Mailroom

1. Set up a Mailroom development site with a cluster and a Tenant Mail Zone. Mailroom's `docs/development.md` has the steps.
2. [Connect Suite Cloud to it](mailroom.md#connect-to-mailroom).

The sites on Frappe Cloud call Mailroom too. So Mailroom also needs a [tunnel](#5-a-cloudflare-tunnel). Use its address as the **Mailroom URL**.

## 5. A Cloudflare tunnel

A hosted site calls Suite Cloud: it checks its credentials and gets its mail settings. A server on Frappe Cloud cannot reach `localhost`, so you expose your bench through a tunnel.

1. Install `cloudflared`, for example `brew install cloudflared`.
2. Start a quick tunnel to your site:

   ```sh
   cloudflared tunnel --url http://127.0.0.1:8000 --http-host-header suite-cloud.localhost
   ```

3. Copy the `https://<words>.trycloudflare.com` address that it prints.
4. Paste the address into **Suite Cloud Settings > General > Public URL**.

`--http-host-header` makes Frappe find your site. Without it, the bench gets the tunnel's host name and answers with an error.

A quick tunnel gets a new address each time it starts. After a restart, update **Public URL**. Sites that are already configured keep the old address. **Rotate Secret** on a site's Suite Tenant sends the new address to the site, with a new secret. For an address that does not change, use a named Cloudflare tunnel.

Keep the tunnel running while you work on hosting. When Suite Cloud is not reachable, the **Configuring the Suite Site** step waits with "Suite Cloud is unreachable". It tries again every five minutes.

## 6. Frappe Cloud

Suite Cloud creates servers through Central, Frappe Cloud's control plane, and creates sites through Pilot, the agent on each server.

1. On Central (`https://dashboard.frappe.io`), get a team for development and an API key for a user in that team. The user needs the `server:create`, `server:view`, `cluster:view` and `server:console` permissions. The team's spend limit caps what Suite Cloud can create.
2. In **Suite Cloud Settings > Frappe Cloud**, enter the **Central URL**, **Central API Key** and **Central API Secret**.
3. Select the **Central Team**. The list comes from Central with the key on the form.
4. Click **Test Central Connection**.
5. Set **Image Offering** to `pilot`. Leave **Plan** blank to use the cheapest plan.
6. Set **Repository** to `https://github.com/frappe/suite` and **Branch or Tag** to `develop`, or to the branch you test.
7. Set **Site DNS Zone** to your zone from [part 3](#3-a-dns-zone).
8. Click **Sync Regions**. Open the region to use, for example `mumbai`, and check **Enabled**.
9. Set **Default Region** to that region.
10. Set **Ready Sites per Region** to 0 or 1. Each ready site waits in a pool on a server, and each server costs money.
11. Create a **Virtual Machine** in the region. It turns **Running** and installs Suite in about ten minutes.

A region's **Mail Region** is the Mailroom region of its tenants. Without one, they go to Mailroom's default cluster.

## 7. Create a tenant end to end

1. Create a **Suite Tenant Request** with an email address, a full name and an organization. Leave **Label** blank.
2. Open the request. The progress bar and the **Steps** table show each step with its time.
3. Wait for **Completed**. The owner gets an invite email from the Email Account that **Suite Cloud Settings > Tenant Email** sets for Suite Site tenants.

The steps that wait for DNS take a few minutes. The poll runs every five minutes.

To remove the test, click **Drop Site** on the Suite Site. The tenant's mail domain stays until you archive the tenant with its data.

## Troubleshooting

**Background jobs end with "Work-horse terminated unexpectedly" (signal 6 or 11) on macOS.** RQ runs each job in a forked process. On macOS, the first HTTPS call in a forked process reads the system proxy settings through CoreFoundation, which crashes after a fork. Start the workers with these variables:

```sh
export no_proxy='*'
export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES
```

Or run the bench in a mode that runs jobs in threads, for example Pilot's lite mode. The process stops before the step commits, so nothing is marked failed. The request keeps the status Processing, and the job runs again every five minutes.

**A hosted site reports "Suite Cloud is temporarily unavailable", and its Error Log shows a Cloudflare 502.** The bench restarted while the site called it. A development bench restarts when a file under `apps/` changes. Do not save files under `apps/` while a request runs. Keep scratch scripts in another directory. The step tries again on the next poll.

**The site domain step is skipped with "The server has no Let's Encrypt email".** Pilot on the server has no email for Let's Encrypt. Verify Host sets it from **Suite Cloud Settings > Frappe Cloud > ACME Contact Email**, but only Pilot v0.0.74-pre-alpha and later keep it. Fill in the ACME Contact Email, update Pilot if it is older, and click **Verify Host** on the Virtual Machine. The next poll adds the site domain to the server's Active sites.

**The site domain is attached but "Not Made Primary".** After Pilot attaches the domain, it issues the certificate in a task of its own. Suite Cloud checks `https://<domain>` every 15 seconds for up to 5 minutes and makes the domain primary once it answers. A primary domain gets every visitor of the site, so a domain without HTTPS stays attached only: the site keeps its `suite-<hex>` host name, the request goes on, and an Error Log names the domain. The regional proxy (`proxy.<region>.frappe.cloud`) serves HTTPS for the name only once the certificate was issued; until then port 443 answers without TLS. Look for the failed `setup-letsencrypt` task on the server, for example a missing Let's Encrypt email, and check with `curl -v https://<domain>/api/method/ping`. Once it answers, click **Domains > Make Primary** on the Suite Site.

**A label is "not available".** A site, an open request, a site DNS record, or Mailroom already uses it. Leave **Label** blank to get a free one made from the organization, for example `acme-2`.

## Clean up

Servers and VPSs cost money until you remove them:

1. Drop the Suite Sites that you do not need.
2. Click **Terminate** on each Virtual Machine.
3. Set **Ready Sites per Region** to 0 so that the pool does not create new sites.
