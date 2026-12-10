# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# License: GNU General Public License v3. See license.txt

"""Form 16 bulk creation counts and progress. Mocks only, so it also runs without a site:
PYTHONPATH=. ~/frappe-bench/env/bin/python -m unittest india_payroll.india_payroll.tds.test_form16_counts
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from india_payroll.india_payroll.tds import form16, sheet_json


class TestForm16Counts(unittest.TestCase):
	def _run(self, employees, existing, failing=()):
		ret = frappe._dict(name="RET-1", company="C", tan="T", financial_year="FY", add_comment=MagicMock())
		annexure = [
			{"employee": e, "pan": "P", "gross_salary": 1, "taxable_income": 1, "total_tax": 1}
			for e in employees
		]

		def get_doc(arg, *a):
			if arg == "TDS Return":
				return ret
			doc = MagicMock()
			if arg["employee"] in failing:
				doc.insert.side_effect = frappe.ValidationError("bad row")
			return doc

		with (
			patch.object(form16.frappe, "get_doc", side_effect=get_doc),
			patch.object(form16.frappe, "get_all", return_value=list(existing)),
			patch.object(form16.frappe, "db", new=MagicMock()) as db,
			patch.object(form16.frappe, "log_error") as log_error,
			patch.object(form16.frappe, "publish_progress") as progress,
			patch.object(form16.frappe, "publish_realtime") as realtime,
			patch.object(sheet_json, "_salary_annexure", return_value=annexure),
			patch.object(form16, "_", side_effect=lambda msg: msg),  # no site: no translations
		):
			counts = form16._create_forms("RET-1")
		return counts, ret, db, log_error, progress, realtime

	def test_counts_created_skipped_and_failed(self):
		counts, ret, db, log_error, _progress, realtime = self._run(
			["E1", "E2", "E3", "E4"], ["E2"], failing=["E3"]
		)
		self.assertEqual(counts, {"created": 2, "skipped": 1, "failed": 1})
		db.rollback.assert_called_once_with(save_point="form16_create")
		log_error.assert_called_once()
		summary = "Form 16: 2 created, 1 skipped (already exist), 1 failed."
		ret.add_comment.assert_called_once_with("Info", summary)
		realtime.assert_called_once_with("msgprint", summary, after_commit=True)

	def test_progress_is_published_for_every_row(self):
		_counts, _ret, _db, _log, progress, _rt = self._run(["E1", "E2"], [], failing=["E2"])
		self.assertEqual([c.args[0] for c in progress.call_args_list], [50, 100])
		self.assertEqual(
			[c.kwargs["description"] for c in progress.call_args_list],
			["1 of 2 done: 1 created, 0 failed", "2 of 2 done: 1 created, 1 failed"],
		)

	def test_empty_annexure_reports_zero(self):
		counts, ret, _db, _log, progress, _rt = self._run([], [])
		self.assertEqual(counts, {"created": 0, "skipped": 0, "failed": 0})
		progress.assert_not_called()
		ret.add_comment.assert_called_once_with(
			"Info", "Form 16: 0 created, 0 skipped (already exist), 0 failed."
		)
