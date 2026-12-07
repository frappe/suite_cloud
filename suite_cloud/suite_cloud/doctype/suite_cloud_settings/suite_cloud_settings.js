// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Suite Cloud Settings', {
	setup(frm) {
		frm.set_query('default_region', () => ({ filters: { enabled: 1 } }))
	},

	central_url: forget_central_teams,
	central_api_key: forget_central_teams,
	central_api_secret: forget_central_teams,

	refresh(frm) {
		// Asked when the picker is used, not on every load: Central may be slow or unset.
		frm.fields_dict.central_team.$input.off('focus.central').on('focus.central', () => load_central_teams(frm))
		frm.add_custom_button(__('Test Mailroom Connection'), () => test_mailroom_connection(frm), __('Mailroom'))
		frm.add_custom_button(__('Test Flock Connection'), () => test_flock_connection(frm), __('Flock'))
		frm.add_custom_button(__('Test Central Connection'), () => test_central_connection(frm), __('Frappe Cloud'))
		frm.add_custom_button(
			__('Sync Regions'),
			() =>
				frm.call({ doc: frm.doc, method: 'sync_regions', freeze: true, freeze_message: __('Reading regions...') }).then((r) =>
					frappe.show_alert({ message: __('{0} regions synced.', [r.message]), indicator: 'green' }),
				),
			__('Frappe Cloud'),
		)
	},
})

function load_central_teams(frm) {
	const { central_url, central_api_key, central_api_secret } = frm.doc
	if (frm.central_teams_loaded || !central_url || !central_api_key || !central_api_secret) return
	frm.central_teams_loaded = true
	frm.call('get_central_teams').then(
		(r) => {
			const field = frm.fields_dict.central_team
			field.set_data(r.message || [])
			field.set_formatted_input(frm.doc.central_team) // the saved id now shows its title
			field.awesomplete?.evaluate()
		},
		() => (frm.central_teams_loaded = false),
	)
}

function forget_central_teams(frm) {
	frm.central_teams_loaded = false
}

function test_central_connection(frm) {
	frm.call({ doc: frm.doc, method: 'test_central_connection', freeze: true, freeze_message: __('Connecting...') }).then((r) =>
		frappe.msgprint({
			title: __('Central connection works'),
			indicator: 'green',
			message: `<pre>${frappe.utils.escape_html(JSON.stringify(r.message, null, 2))}</pre>`,
		}),
	)
}

function test_flock_connection(frm) {
	frm.call({ doc: frm.doc, method: 'test_flock_connection', freeze: true, freeze_message: __('Connecting...') }).then((r) =>
		frappe.msgprint({
			title: __('Flock connection works'),
			indicator: 'green',
			message: __('Flock knows this Suite Cloud as provisioner {0}.', [frappe.utils.escape_html(r.message.provisioner)]),
		}),
	)
}

function test_mailroom_connection(frm) {
	frm.call({ doc: frm.doc, method: 'test_mailroom_connection', freeze: true, freeze_message: __('Connecting...') }).then((r) => {
		const zone = r.message.tenant_mail_zone
		frappe.msgprint({
			title: __('Mailroom connection works'),
			indicator: zone ? 'green' : 'orange',
			message: zone
				? __('Hosted sites get their mail domain under {0}.', [frappe.utils.escape_html(zone)])
				: __('Set the Tenant Mail Zone in Mailroom Settings: hosted sites need it.'),
		})
		frm.reload_doc()
	})
}
