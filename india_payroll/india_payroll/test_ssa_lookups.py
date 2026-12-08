# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# License: GNU General Public License v3. See license.txt

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from india_payroll.india_payroll import utils
from india_payroll.india_payroll.report.employee_provident_fund_register import (
	employee_provident_fund_register as epf_register,
)


class TestSlipSSAValues(FrappeTestCase):
	def test_assignment_is_fetched_once_per_slip(self):
		doc = frappe._dict(employee="E1", company="C", salary_structure="S", end_date="2026-06-30")
		row = frappe._dict(employment_state="Karnataka", epf_applicable=1)
		with patch.object(utils, "get_effective_ssa_values", return_value=row) as fetch:
			self.assertEqual(
				utils.get_slip_ssa_values(doc, ["employment_state"]).employment_state, "Karnataka"
			)
			self.assertEqual(utils.get_slip_ssa_values(doc, ["epf_applicable", "vpf_mode"]).epf_applicable, 1)
			self.assertIsNone(utils.get_slip_ssa_values(doc, ["vpf_mode"]).vpf_mode)
		fetch.assert_called_once_with("E1", "C", "S", "2026-06-30", "*")

	def test_changed_period_refetches(self):
		doc = frappe._dict(employee="E1", company="C", salary_structure="S", end_date="2026-06-30")
		with patch.object(utils, "get_effective_ssa_values", return_value=frappe._dict()) as fetch:
			utils.get_slip_ssa_values(doc, ["epf_applicable"])
			doc.end_date = "2026-07-31"
			utils.get_slip_ssa_values(doc, ["epf_applicable"])
		self.assertEqual(fetch.call_count, 2)


class TestEffectiveSSAMap(FrappeTestCase):
	def test_picks_the_assignment_effective_on_each_slip(self):
		# newest first, as the query orders them
		rows = [
			frappe._dict(employee="E1", company="C", salary_structure="S", from_date="2026-07-01", flag=2),
			frappe._dict(employee="E1", company="C", salary_structure="S", from_date="2026-04-01", flag=1),
			frappe._dict(employee="E2", company="C", salary_structure="S", from_date="2026-04-01", flag=3),
		]
		slips = [
			frappe._dict(employee="E1", company="C", salary_structure="S", start_date="2026-06-01"),
			frappe._dict(employee="E1", company="C", salary_structure="S", start_date="2026-07-01"),
			frappe._dict(employee="E1", company="C", salary_structure="OTHER", start_date="2026-07-01"),
			frappe._dict(employee="E2", company="C", salary_structure="S", start_date="2026-03-01"),
		]
		with patch.object(utils.frappe, "get_all", return_value=rows) as get_all:
			ssa_for = utils.get_effective_ssa_map(slips, ["flag"])
			flags = [ssa_for(s).get("flag") for s in slips]

		get_all.assert_called_once()
		self.assertEqual(flags, [1, 2, None, None])


class TestEPFRegisterPeriod(FrappeTestCase):
	def test_register_without_a_period_is_refused(self):
		for filters in ({"company": "_Test Company"}, {"company": "_Test Company", "year": "2026"}):
			self.assertRaises(frappe.ValidationError, epf_register.execute, frappe._dict(filters))
