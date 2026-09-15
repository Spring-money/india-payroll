"""v15 compatibility shims.

Frappe HR v16 split `calculate_tax_by_tax_slab` into smaller functions in
`hrms.payroll.doctype.income_tax_slab.income_tax_slab`. Frappe HR v15 does not have them,
so they are re-implemented here (logic copied from hrms version-16). On v16+ the upstream
functions are used directly.
"""

import frappe
from frappe import _
from frappe.utils import cstr, flt

try:
	from hrms.payroll.doctype.income_tax_slab.income_tax_slab import (
		calculate_base_tax_from_tax_slabs,
		calculate_other_charges,
		eval_tax_slab_condition,
	)
except ImportError:
	from hrms.payroll.doctype.salary_slip.salary_slip import eval_tax_slab_condition

	def calculate_base_tax_from_tax_slabs(annual_taxable_earning, tax_slab, eval_globals, eval_locals):
		tax_amount = 0
		eval_locals.update({"annual_taxable_earning": annual_taxable_earning})

		for slab in tax_slab.slabs:
			cond = cstr(slab.condition).strip()
			if cond and not eval_tax_slab_condition(cond, eval_globals, eval_locals):
				continue
			if not slab.to_amount and annual_taxable_earning >= slab.from_amount:
				tax_amount += (annual_taxable_earning - slab.from_amount + 1) * slab.percent_deduction * 0.01
				continue
			if annual_taxable_earning >= slab.from_amount and annual_taxable_earning < slab.to_amount:
				tax_amount += (annual_taxable_earning - slab.from_amount + 1) * slab.percent_deduction * 0.01
			elif annual_taxable_earning >= slab.from_amount and annual_taxable_earning >= slab.to_amount:
				tax_amount += (slab.to_amount - slab.from_amount + 1) * slab.percent_deduction * 0.01
		return tax_amount

	def calculate_other_charges(tax_amount, annual_taxable_earning, tax_slab):
		total_other_taxes_and_charges = 0
		for d in tax_slab.other_taxes_and_charges:
			if flt(d.min_taxable_income) and flt(d.min_taxable_income) > annual_taxable_earning:
				continue

			if flt(d.max_taxable_income) and flt(d.max_taxable_income) < annual_taxable_earning:
				continue
			other_taxes_and_charges = tax_amount * flt(d.percent) / 100
			tax_amount += other_taxes_and_charges
			total_other_taxes_and_charges += other_taxes_and_charges

		return tax_amount, total_other_taxes_and_charges
