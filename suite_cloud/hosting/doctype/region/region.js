// Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
// For license information, please see license.txt

frappe.ui.form.on('Region', {
	refresh(frm) {
		// Asked when the picker is used, not on every load: Mailroom may be slow or unset.
		frm.fields_dict.mail_region.$input.off('focus.mailroom').on('focus.mailroom', () => load_mail_regions(frm))
		if (frm.doc.enabled && !frm.doc.proxy_zone) {
			frm.dashboard.add_comment(__('The proxy zone is learned from the first server set up in this region.'), 'blue', true)
		}
	},
})

function load_mail_regions(frm) {
	if (frm.mail_regions_loaded) return
	frm.mail_regions_loaded = true
	frappe.call('suite_cloud.hosting.doctype.region.region.get_mail_regions').then(
		(r) => {
			frm.fields_dict.mail_region.set_data(r.message || [])
			frm.fields_dict.mail_region.awesomplete?.evaluate()
		},
		() => (frm.mail_regions_loaded = false),
	)
}
