# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# License: GNU General Public License v3. See license.txt

import frappe
from frappe.utils import getdate


def get_effective_ssa_values(
	employee: str,
	company: str,
	salary_structure: str,
	on_date,
	fields: list[str],
) -> "frappe._dict":
	row = frappe.db.get_value(
		"Salary Structure Assignment",
		filters={
			"employee": employee,
			"company": company,
			"salary_structure": salary_structure,
			"from_date": ("<=", on_date),
			"docstatus": 1,
		},
		fieldname=fields,
		order_by="from_date desc",
		as_dict=True,
	)
	return row or frappe._dict()


def get_effective_ssa_map(slips: list, fields: list[str]):
	"""Like get_effective_ssa_values for many slips, in one query.

	Returns a function slip -> the assignment effective on the slip's start_date.
	"""
	assignments = {}
	if slips:
		for ssa in frappe.get_all(
			"Salary Structure Assignment",
			filters={
				"employee": ("in", list({s.employee for s in slips})),
				"from_date": ("<=", max(s.start_date for s in slips)),
				"docstatus": 1,
			},
			fields=["employee", "company", "salary_structure", "from_date", *fields],
			order_by="from_date desc",
		):
			assignments.setdefault((ssa.employee, ssa.company, ssa.salary_structure), []).append(ssa)

	def ssa_for(slip) -> "frappe._dict":
		for ssa in assignments.get((slip.employee, slip.company, slip.salary_structure), []):
			if getdate(ssa.from_date) <= getdate(slip.start_date):
				return ssa
		return frappe._dict()

	return ssa_for


def get_slip_ssa_values(doc, fields: list[str]) -> "frappe._dict":
	# Every statutory step reads the same assignment, and net pay is recalculated several
	# times per slip, so the row is fetched once per slip and reused.
	key = (doc.employee, doc.company, doc.salary_structure, doc.end_date)
	cached = doc.get("_india_payroll_ssa")
	if not cached or cached[0] != key:
		cached = (key, get_effective_ssa_values(*key, "*"))
		doc._india_payroll_ssa = cached
	return frappe._dict({field: cached[1].get(field) for field in fields})


def get_slips_with_deduction(slip_names: list[str], components: list[str]) -> set[str]:
	"""Names of the given slips that actually carry one of `components` as a deduction.

	A statutory deduction row is only ever written with a positive amount, so its
	presence is the slip's own record that the liability was incurred for that
	period — independent of how Payroll Settings is configured today.
	"""
	if not slip_names or not components:
		return set()

	rows = frappe.get_all(
		"Salary Detail",
		filters={
			"parenttype": "Salary Slip",
			"parent": ("in", slip_names),
			"parentfield": "deductions",
			"salary_component": ("in", components),
			"amount": (">", 0),
		},
		pluck="parent",
	)
	return set(rows)
