# Flock

[Flock](https://github.com/frappe/flock) is the media platform that runs Meet calls. It has its own deployment. Suite Cloud gives each Suite Tenant one Flock project through Flock's provisioning API, the way it gives each one a Mail Tenant in [Mailroom](mailroom.md).

## How they work together

1. When a hosted site is configured, Suite Cloud creates the tenant's Flock project. Flock names it by a version 4 UUID derived from the Suite Tenant's ID, and by the **Flock Environment**.
2. Suite Cloud saves the project and its secret on the Suite Tenant, in the **Meet** tab. Flock gives a secret only once. When an answer is lost, the next attempt replaces the secret instead.
3. The site still gets only the ID and secret of the Suite Tenant, through Pilot. It calls [`get_meet_settings`](api/tenant.md#get_meet_settings) and then calls Flock directly.

**While Flock is not available**, sites are still set up, without Meet. Every five minutes Suite Cloud creates the missing projects of tenants with a live site. Their sites get the settings when they next ask.

**Suite Cloud owns** the status of a project. Suspending, resuming or archiving a Suite Tenant does the same to its project, and so does turning **Enabled** off or on. Until Flock confirms it, Suite Cloud sends it again every five minutes, and **Flock Sync Error** shows why. A suspended project refuses every call from its site with `project_suspended`. Archiving revokes its secret for good.

## Connect to Flock

1. On Flock's control host, issue a provisioner token:

   ```sh
   ./scripts/control-bench.sh provision provisioner-issue --provisioner suite-cloud \
     --output-dir /private/dir --output-name suite-cloud.json
   ```

2. In **Suite Cloud Settings > Flock**, enter the **Flock URL** and the **Flock Provisioner Token**. Sites use this URL too, so they must be able to reach it. It must start with `https://`, except in developer mode.
3. Leave **Flock Environment** as `production`, unless another Suite Cloud, such as staging, shares the same Flock. It cannot change once tenants have projects.
4. Save, and click **Flock > Test Flock Connection**.

A tenant whose site Suite Cloud does not host needs **Create Flock Project** on its Suite Tenant.

**Rotate Flock Secret** replaces the secret of the project, and tells a hosted site to get the new one. Other sites get it when Flock refuses the old one, or when their credentials are checked again.
