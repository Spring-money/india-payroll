# India Payroll — Frappe v15 backport

Branch `version-15-backport`, forked from upstream `frappe/india-payroll` `version-16` @ `2f033e4` (v16.0.4).
Target bench: frappe 15.120.0, erpnext 15.121.0, hrms 15.64.0, Python 3.11.

## Changes vs upstream

| File | Change | Why |
|---|---|---|
| `pyproject.toml` | `requires-python >=3.10`, ruff `py311`, frappe/erpnext/hrms deps `>=15,<16` | Upstream pins Python 3.14 / v16 |
| `india_payroll/hooks.py` | Removed `add_to_workspace_dock` | v16-only hook |
| `india_payroll/workspace_sidebar/`, `india_payroll/desktop_icon/` | Deleted | v16-only doctypes (Workspace Sidebar, Desktop Icon) |
| `india_payroll/compat.py` | New: `calculate_base_tax_from_tax_slabs`, `calculate_other_charges` | Not present in hrms v15 `income_tax_slab.py` |
| `india_payroll/india_payroll/income_tax_utils.py` | Import from `india_payroll.compat` | Uses the shim above |

| `india_payroll/overrides/salary_slip.py`, `hooks.py` | New `IndiaPayrollSalarySlip` via `override_doctype_class` | hrms v15 `calculate_net_pay` has no `apply_regional_deductions` call; the override is the v15.64 body plus that call (India companies only), after deductions and before `set_net_pay` |
| `india_payroll/india_payroll/salary_slip.py` | Skip `set_slip_employer_contributions` when Salary Slip has no `employer_contributions` table | v15 has no Employer Contributions table |

## Known gaps (not yet ported)

hrms v15 has no hook point for these `regional_overrides`, so they are still **inert** on v15:

- `SalaryStructureAssignment.apply_regional_ctc_components` → employer contributions in CTC. v15 has no "Employer Contribution" component type or table to write them to.
- `income_tax_slab.apply_surcharge_with_marginal_relief` → surcharge with marginal relief. Only applies above ₹50L taxable income.

Also note: hrms v15 `hrms.hr.utils.calculate_tax_with_marginal_relief` is a regional stub that nothing overrides for India, so 87A marginal relief just above the new-regime rebate limit is not applied.

Tests import `hrms.tests.utils.HRMSTestSuite` (v16-only) and will not run on v15 as-is.
