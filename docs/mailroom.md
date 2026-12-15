# Mailroom

[Mailroom](https://github.com/frappe/mailroom) runs the mail servers. It has its own site. Suite Cloud creates the tenants' sites, and uses Mailroom's client API to manage the tenants' mail.

## How they work together

1. A signup, or **Create Hosted Site** on a Suite Tenant, makes Suite Cloud create a Mail Tenant in Mailroom. The ID of the Suite Tenant is its reference.
2. Suite Cloud saves the ID and the secret of the Mail Tenant on the Suite Tenant. Then it assigns a site.
3. Suite Cloud gives the site the ID and the secret of the **Suite Tenant** only. Pilot writes them to the site's `site_config.json`, where Suite reads them.
4. The site checks these credentials with Suite Cloud and calls [`get_mail_settings`](api/tenant.md#get_mail_settings). Then it calls Mailroom and the mail server directly.
5. Suite Cloud asks Mailroom for the site's mail domain, `<label>.<tenant mail zone>`, until it is live. Mailroom publishes its DNS records. Then Suite Cloud invites the owner.

Suite Cloud and Mailroom each have their own secret and **Allowed IP Addresses** for a tenant. A list that an operator enters in one app does not go to the other.

**The addresses of a hosted site** are the public addresses of its server. Suite Cloud saves them as the **Site IP Addresses** of the Suite Tenant, and sends them to Mailroom, where they replace the Allowed IP Addresses of the Mail Tenant. Both secrets then work only from these addresses. Suite Cloud's secret also works from the tenant's own Allowed IP Addresses. Suite Cloud sets the addresses before it gives the site its credentials. When a site moves to another server, or the addresses of its server change, its tenant follows within five minutes. A site whose server has no public address changes neither list, so any address can use its secrets. The addresses of a dropped site stay until the tenant's next site replaces them.

**While Mailroom is not available**, signups and new sites wait, and go on by themselves. A missing or refused API key has the same effect. Each request and site shows what it waits for. Sites that are set up keep working.

**Suite Cloud owns** the status, title and contact email of a tenant. A change takes effect here at once, and then goes to Mailroom. Until Mailroom confirms it, Suite Cloud sends it again every five minutes, and **Mailroom Sync Error** shows why. Suite Cloud sends a status only when it changes here, so an edit does not resume a tenant that Mailroom's operators suspended. **Mailroom owns** the clusters and mail data. The **Total Disk Quota** of a Suite Tenant is the disk of its plan for all services, so Suite Cloud does not send it to Mailroom, where a disk quota is shared out among the mail accounts of a tenant. Suite counts mail and Drive against it together. Suite Cloud creates the Mail Tenant with the client type `Suite Cloud`, which Mailroom's operators see on the tenant, and with the limits in **Suite Cloud Settings > Mailroom > Mail Tenant Limits**:

| Limit | Default | Meaning |
| --- | --- | --- |
| Max Mailboxes | 500 | Mail accounts. A tenant sends at most this many times the Max Daily Send Limit in a day |
| Max Domains, Max Groups, Max Mailing Lists | 0 | 0 means unlimited |
| Max Daily Send Limit | 1,000 | Recipients a day: the most an admin can give one mailbox |
| Default Daily Send Limit | 1,000 | A new mailbox's limit, one of Mailroom's send limits. 0 leaves it to Mailroom |
| Total Disk Quota (GB) | 0 | The mail disk of the tenant. 0 leaves the plan's disk to Suite |
| Default Disk Quota (GB) | 50 | The disk of a new mailbox or group |
| Raise Limits With Age | Off | On, Mailroom replaces these limits with its own, which start low and rise as the tenant ages |

A change to these limits applies to new Mail Tenants only.

## Connect to Mailroom

1. In Mailroom, set the **Tenant Mail Zone**. Then make a user with only the **Mailroom Client** and **Mailroom Trusted Client** roles, and generate its API keys. Without the second role, Mailroom refuses the Total Disk Quota of a new Mail Tenant, so signups wait. After a move from Suite Cloud, use `suite-cloud@mailroom.internal`.
2. In **Suite Cloud Settings > Mailroom**, enter the **Mailroom URL**, **Mailroom API Key** and **Mailroom API Secret**. Sites use this URL too, so they must be able to reach it. It must start with `https://`, except in developer mode.
3. Save, and click **Mailroom > Test Mailroom Connection**. This also reads the Tenant Mail Zone. Suite Cloud reads it again every hour.
4. In each Region, select the **Mail Region**. A blank one uses Mailroom's default cluster.

The site zone and the tenant mail zone can be the same. Site domains then go under `sites`, for example `acme.sites.example.com`. No tenant can have the code of a mail region as its label, or that code with a number, because clusters have these names.

A tenant whose site Suite Cloud does not host needs **Create Mail Tenant** on its Suite Tenant.

**Rotate Mail Secret** replaces the secret of the Mail Tenant, and tells a hosted site to get the new one. Other sites get it when Mailroom refuses the old one, or when their credentials are checked again.

## Switch a site that served mail itself

This release does not serve the mail, sending usage and telemetry APIs, and does not forward them. `migrate` stops before it changes anything, until you allow the switch. **If it stops, the new code is already live and the mail APIs do not work. Go back to the earlier release at once.**

Rehearse every step on copies that cannot reach the mail servers, DNS providers or Frappe Cloud.

### Before the switch

1. Update Suite Cloud to commit `e1b5f44`, and migrate. This release does not have the earlier patches.
2. Make sure that the new release of Suite is ready. It must get its mail settings from Suite Cloud and call Mailroom.
3. Keep Insights on the site until you are sure that you will not go back. Do not uninstall Suite Cloud: that deletes the old mail tables.
4. Update the sites in the pool to the new Suite too. An older one cannot get its mail settings.

### Switch

1. Follow Mailroom's guide to move the data, `docs/move.md`, up to the step that deploys this release. The live site is then in maintenance mode, its workers are stopped, and you have a backup. **Make the copy for Mailroom before you update the live site.** The move needs the earlier release.
2. Generate the API keys of `suite-cloud@mailroom.internal` in Mailroom.
3. In the `site_config.json` of the live site, set `mailroom_switch_site` to the name of the site.
4. Deploy this release, and run `bench --site <site> migrate`. Each Suite Tenant is linked to the Mail Tenant that has its ID, with the secret that it already has.
5. Remove `mailroom_switch_site` from `site_config.json`.
6. [Connect to Mailroom](#connect-to-mailroom). You must do this before you can save other changes to the settings.
7. Update Suite on every site, and check its credentials in Suite Settings. Make sure that the site can read and change its mail domains and accounts.
8. Continue with Mailroom's guide. Start the workers and the scheduler of this site only when the guide says so.

### What stays on the site

- **Every old mail table and secret.** Their DocTypes are gone, so the desk does not show them.
- **A copy of the settings**, in the `tabSingles` table as `Suite Cloud Settings Before Mailroom`. The first save of the settings deletes the mail settings from the settings themselves.
- **The old DNS Records of the mail servers and domains.** Nothing in Suite Cloud can change or delete them, or push them to the DNS provider, because Mailroom manages the live ones. Some of them cannot be opened.

DNS Records without an owner are on both sites. Change each one on only one site.

Insights removes the Stalwart dashboards. Going back adds them again.

## Go back

You can go back without losing data only until Mailroom takes changes. After that, the old tables do not have the new changes.

1. Stop the workers and the scheduler of both sites, and turn on maintenance mode.
2. **While this release is still deployed**, run:

   ```sh
   bench --site <site> execute suite_cloud.mailroom.rollback.prepare
   ```

   It puts the mail settings back, unlinks the Mail Tenants, and forgets this release's patches. A later update is then stopped again until you allow it. **Do this before you deploy the earlier release.** Its migrate fills each missing setting with its default, and you cannot tell the defaults from your own values.

3. **Do not save Suite Cloud Settings.**
4. Remove `mailroom_switch_site` from `site_config.json`, if it is still there.
5. Deploy commit `e1b5f44`, and run `bench --site <site> migrate`.
6. Go back to an earlier release of Suite on each site, and check its credentials.
7. If a cluster already has Mailroom's config, follow **Go back** in Mailroom's `docs/move.md`.

If you switch again later, make a new copy for Mailroom. Delete the old Mailroom site first.
