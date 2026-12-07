// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Suite Tenant', {
	setup(frm) {
		frm.set_query('user', () => ({ query: 'suite_cloud.suite_cloud.doctype.suite_tenant.suite_tenant.owner_query' }))
	},

	refresh(frm) {
		if (frm.is_new()) return
		frm.add_custom_button(__('Rotate Secret'), () => rotate_secret(frm), __('Actions'))
		if (frm.doc.tenant_type === 'Suite Site' && frm.doc.status === 'Active') {
			frm.add_custom_button(__('Create Hosted Site'), () => create_hosted_site(frm), __('Actions'))
		}
		if (frm.doc.mail_tenant) {
			frm.add_custom_button(__('Rotate Mail Secret'), () => rotate_mail_secret(frm), __('Actions'))
		} else if (frm.doc.status === 'Active') {
			frm.add_custom_button(__('Create Mail Tenant'), () => create_mail_tenant(frm), __('Actions'))
		}
		if (frm.doc.flock_project) {
			frm.add_custom_button(__('Rotate Flock Secret'), () => rotate_flock_secret(frm), __('Actions'))
		} else if (frm.doc.status === 'Active') {
			frm.add_custom_button(__('Create Flock Project'), () => create_flock_project(frm), __('Actions'))
		}
	},
})

// The secret is stored encrypted and shown only here; the tenant sends it with its id.
function rotate_secret(frm) {
	frappe.confirm(__('Issue a new secret for {0}? The current one stops working at once.', [frm.doc.title]), () =>
		frm.call('rotate_secret').then((r) => {
			frappe.msgprint({
				title: __('New secret'),
				indicator: 'green',
				message: __('Tenant {0}<br>Secret {1}<br>Set both in the site config of the Suite site; the secret is not shown again.', [
					frappe.utils.escape_html(frm.doc.name),
					frappe.utils.escape_html(r.message),
				]),
			})
			frm.reload_doc()
		}),
	)
}

function create_mail_tenant(frm) {
	frm.call({ doc: frm.doc, method: 'create_mail_tenant', freeze: true, freeze_message: __('Creating the Mail Tenant...') }).then(() => frm.reload_doc())
}

function rotate_mail_secret(frm) {
	frappe.confirm(__('Issue a new mail secret for {0}? The current one stops working at once.', [frm.doc.title]), () =>
		frm
			.call({ doc: frm.doc, method: 'rotate_mail_secret', freeze: true, freeze_message: __('Issuing a new secret...') })
			.then(() => frappe.show_alert({ message: __('The mail secret was replaced.'), indicator: 'green' })),
	)
}

function create_flock_project(frm) {
	frm.call({ doc: frm.doc, method: 'create_flock_project', freeze: true, freeze_message: __('Creating the Flock project...') }).then(() => frm.reload_doc())
}

function rotate_flock_secret(frm) {
	frappe.confirm(__('Issue a new Flock secret for {0}? The current one stops working at once.', [frm.doc.title]), () =>
		frm
			.call({ doc: frm.doc, method: 'rotate_flock_secret', freeze: true, freeze_message: __('Issuing a new secret...') })
			.then(() => frappe.show_alert({ message: __('The Flock secret was replaced.'), indicator: 'green' })),
	)
}

// Claims a ready site of the region, or creates one; the label names the site and mail domains.
function create_hosted_site(frm) {
	frappe.prompt(
		[
			{ fieldname: 'label', fieldtype: 'Data', label: __('Label'), reqd: 1, description: __('e.g. acme, which names the site and mail domains under the zones in Suite Cloud Settings') },
			{ fieldname: 'region', fieldtype: 'Link', options: 'Region', label: __('Region'), get_query: () => ({ filters: { enabled: 1 } }) },
		],
		(values) =>
			frm.call({ doc: frm.doc, method: 'create_hosted_site', args: values, freeze: true, freeze_message: __('Claiming a site...') }).then((r) =>
				frappe.set_route('Form', 'Suite Site', r.message),
			),
		__('Create Hosted Site'),
		__('Create'),
	)
}
