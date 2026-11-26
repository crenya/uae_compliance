"""Generate the Frappe 16 desk files of UAE Compliance (desktop tile, Dock, Sidebars).

SPEC is the source of truth: edit it, run from the repo root (apps/uae_compliance/):
    python3 scripts/gen_desk.py
then `bench --site <site> migrate`. Needs Frappe 16.5x or later."""

import datetime
import json
import os
import re
from urllib.parse import quote

SPEC = {
	'app': 'uae_compliance',
	'app_title': 'UAE Compliance',
	'logo': '/assets/uae_compliance/images/uae_compliance_logo.svg',
	'tiles': [{'label': 'UAE Compliance', 'link': 'auto'}],
	'rail': [
		{
			'title': 'UAE E-Invoicing',
			'module': 'UAE Compliance',
			'icon': 'receipt',
			'items': [
				('dashboard', 'Overall Integration Dashboard', 'UAE E-Invoicing Overview', 'layout-dashboard'),
				('doctype', 'E-Invoicing Settings', 'UAE E-Invoicing Settings', 'settings'),
				('doctype', 'Sales Invoice', 'Sales Invoice', 'file-text'),
				('doctype', 'Purchase Invoice', 'Purchase Invoice', 'file-input'),
				('doctype', 'E-Invoices', 'UAE Sales Invoice Additional Fields', 'file-check'),
				('doctype', 'Incoming E-Invoices', 'UAE Incoming E-Invoice', 'inbox'),
				('doctype', 'Customer', 'Customer', 'users'),
				('doctype', 'Supplier', 'Supplier', 'truck'),
				('page', 'E-Invoicing Sync', 'uae-e-invoicing-sync', 'refresh-cw'),
				(
					'section',
					'Logs',
					'scroll-text',
					[
						('doctype', 'Integration Log', 'UAE Integration Log'),
						('doctype', 'Webhook Log', 'UAE Webhook Log'),
					],
				),
			],
		},
		{
			'title': 'UAE E-Invoicing Reports',
			'module': 'UAE Compliance',
			'icon': 'chart-column',
			'items': [
				('report', 'Integration Summary', 'UAE E-Invoice Integration Summary', 'sheet'),
				('report', 'Integration Details', 'UAE E-Invoice Integration Details', 'sheet'),
				('report', 'Readiness', 'UAE E-Invoicing Readiness', 'list-checks'),
			],
		},
		{
			'title': 'UAE E-Invoicing Setup',
			'module': 'UAE Compliance',
			'icon': 'settings',
			'items': [
				('doctype', 'E-Invoicing Settings', 'UAE E-Invoicing Settings', 'settings'),
				('doctype', 'Company', 'Company', 'building-2'),
				('doctype', 'Address', 'Address', 'map-pin'),
				('doctype', 'Item', 'Item', 'package'),
				('doctype', 'Item Tax Template', 'Item Tax Template', 'percent'),
			],
		},
	],
}

NOW = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')
ROOT = SPEC['app']


def scrub(s):
	return s.replace(' ', '_').replace('-', '_').lower()


def slug(s):
	return re.sub(r'\s+', '-', s.lower().replace('&', ' and ').strip())


FLAGS = {
	'added': 0,
	'child': 0,
	'collapsible': 1,
	'hidden': 0,
	'indent': 0,
	'is_default_module': 0,
	'keep_closed': 0,
	'open_in_new_tab': 0,
	'show_arrow': 0,
}
TYPES = {
	'doctype': 'DocType',
	'report': 'Report',
	'workspace': 'Workspace',
	'page': 'Page',
	'dashboard': 'Dashboard',
}


def meta(doctype, name):
	return {
		'app': SPEC['app'],
		'creation': NOW,
		'modified': NOW,
		'docstatus': 0,
		'idx': 0,
		'doctype': doctype,
		'name': name,
		'owner': 'Administrator',
		'modified_by': 'Administrator',
		'standard': 1,
	}


def dump(path, doc):
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with open(path, 'w') as f:
		f.write(json.dumps(doc, indent=1, sort_keys=True) + '\n')
	print('wrote', path)


def link(kind, label, target, icon=None, child=0):
	row = {**FLAGS, 'type': 'Link', 'label': label, 'child': child}
	if kind == 'url':
		row.update(link_type='URL', url=target)
	else:
		row.update(link_type=TYPES[kind], link_to=target)
	if icon:
		row['icon'] = icon
	return row


def rows(items):
	out = []
	for it in items:
		if it[0] == 'section':
			_, label, icon, children = it
			out.append(
				{
					**FLAGS,
					'type': 'Section Break',
					'label': label,
					'icon': icon,
					'link_type': 'DocType',
					'indent': 1,
					'keep_closed': 1,
				}
			)
			out += [link(*c, child=1) for c in children]
		else:
			out.append(link(*it))
	return [
		{'doctype': 'Sidebar Item', 'parentfield': 'items', 'parenttype': 'Sidebar', 'idx': i, **r}
		for i, r in enumerate(out, 1)
	]


def landing_route(rail):
	"""Where the tile opens: the first sidebar's first link, as the desk resolves it."""
	kind, _label, target = next(it for it in rail['items'] if it[0] != 'section')[:3]
	if kind == 'dashboard':
		return '/desk/dashboard-view/' + quote(target)
	if kind == 'report':
		return '/desk/query-report/' + quote(target)
	if kind == 'url':
		return target
	return '/desk/' + slug(target)


def main():
	bad = [r['title'] for r in SPEC['rail'] if re.search(r'[/?#%\\]', r['title'])]
	assert not bad, f'unroutable characters in titles: {bad}'
	assert len({slug(r['title']) for r in SPEC['rail']}) == len(SPEC['rail']), 'duplicate slugs'

	for r in SPEC['rail']:
		doc = meta('Sidebar', r['title'])
		doc.update(title=r['title'], module=r['module'], header_icon=r['icon'], items=rows(r['items']))
		s = scrub(r['title'])
		dump(f"{ROOT}/{scrub(r['module'])}/sidebar/{s}/{s}.json", doc)

	dock = meta('Dock', SPEC['app'])
	dock.update(
		user='',
		items=[
			{
				'added': 0,
				'hidden': 0,
				'icon': r['icon'],
				'link_type': 'Sidebar',
				'link_to': r['title'],
				'title': r['title'],
			}
			for r in SPEC['rail']
		],
	)
	dump(f"{ROOT}/dock/{SPEC['app']}/{SPEC['app']}.json", dock)

	first_url = landing_route(SPEC['rail'][0])
	for n, t in enumerate(SPEC['tiles']):
		tile = meta('Desktop Icon', t['label'])
		tile.update(
			label=t['label'],
			icon_type='App',
			link_type='External',
			hidden=0,
			idx=20 + n,
			link=first_url if t['link'] == 'auto' else t['link'],
			logo_url=t.get('logo', SPEC['logo']),
			roles=[],
		)
		dump(f"{ROOT}/desktop_icon/{scrub(t['label'])}.json", tile)

	print(f'\nadd_to_apps_screen route: {first_url}')


if __name__ == '__main__':
	main()
