# Copyright (c) 2026, sammish and contributors
# For license information, please see license.txt

from frappe.tests.utils import FrappeTestCase

# Our fixtures create the UAE masters; ERPNext's generic Customer test records trip a
# MariaDB-version bug in the Loyalty Program lookup, so skip dependency auto-creation.
test_ignore = ['Customer', 'Sales Invoice', 'Company', 'Supplier']


class TestUAEAdditionalSellerIDs(FrappeTestCase):
	pass
