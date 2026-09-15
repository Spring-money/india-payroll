# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# License: GNU General Public License v3. See license.txt

"""v15 backport: Salary Slip with the regional deduction hook point.

hrms v16 calls ``apply_regional_deductions`` inside ``SalarySlip.calculate_net_pay``, after
deductions are calculated and before ``set_net_pay``. hrms v15 has no such call, so the
``regional_overrides`` entry in hooks.py never runs. This class restores that call site.
"""

from frappe.utils import flt

import erpnext

from hrms.payroll.doctype.payroll_period.payroll_period import get_period_factor
from hrms.payroll.doctype.salary_slip.salary_slip import SalarySlip
from hrms.payroll.doctype.salary_slip.salary_slip_loan_utils import set_loan_repayment

from india_payroll.india_payroll.salary_slip import apply_regional_deductions


class IndiaPayrollSalarySlip(SalarySlip):
	def calculate_net_pay(self, skip_tax_breakup_computation: bool = False):
		# Body of hrms 15.64 SalarySlip.calculate_net_pay, plus apply_regional_deductions
		def set_gross_pay_and_base_gross_pay():
			self.gross_pay = self.get_component_totals("earnings", depends_on_payment_days=1)
			self.base_gross_pay = flt(
				flt(self.gross_pay) * flt(self.exchange_rate), self.precision("base_gross_pay")
			)

		if self.salary_structure:
			self.calculate_component_amounts("earnings")

		# get remaining numbers of sub-period (period for which one salary is processed)
		if self.payroll_period:
			self.remaining_sub_periods = get_period_factor(
				self.employee,
				self.start_date,
				self.end_date,
				self.payroll_frequency,
				self.payroll_period,
				joining_date=self.joining_date,
				relieving_date=self.relieving_date,
			)[1]

		set_gross_pay_and_base_gross_pay()

		if self.salary_structure:
			self.calculate_component_amounts("deductions")

		set_loan_repayment(self)

		# v16 call site: PT / ESI / LWF / EPF rows, recomputed into totals by set_net_pay below
		if erpnext.get_region(self.company) == "India":
			apply_regional_deductions(self)

		self.set_precision_for_component_amounts()
		self.set_net_pay()
		if not skip_tax_breakup_computation:
			self.compute_income_tax_breakup()
