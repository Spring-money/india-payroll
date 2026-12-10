# Copyright (c) 2026, Frappe Technologies Pvt. Ltd. and contributors
# License: GNU General Public License v3. See license.txt

from unittest.mock import MagicMock, patch

import frappe
from erpnext.setup.doctype.employee.test_employee import make_employee
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime
from hrms.tests.utils import HRMSTestSuite

from india_payroll.india_payroll.tds import filing, form16, sheet_json
from india_payroll.india_payroll.tds.sandbox_client import SandboxTDSClient


class TestForm16Jobs(HRMSTestSuite):
	def setUp(self):
		self.fy = frappe.get_all("Fiscal Year", pluck="name", limit=1)[0]
		self.employees = [
			make_employee(f"form16-job-{i}@indiapayroll.com", company="_Test Company") for i in range(2)
		]

	def _form16(self, employee, **kwargs):
		return frappe.get_doc(
			{
				"doctype": "Form 16",
				"employee": employee,
				"company": "_Test Company",
				"financial_year": self.fy,
				**kwargs,
			}
		).insert()

	def test_stale_request_is_failed_instead_of_polled_forever(self):
		stale = self._form16(self.employees[0], part_b_status="Requested", part_b_job_id="job-old")
		fresh = self._form16(self.employees[1], part_b_status="Requested", part_b_job_id="job-new")
		frappe.db.set_value(
			"Form 16",
			stale.name,
			"modified",
			add_to_date(now_datetime(), minutes=-(filing.MAX_JOB_AGE_MINUTES + 5)),
			update_modified=False,
		)

		with patch.object(form16, "_poll_one") as poll_one, patch.object(form16.frappe.db, "commit"):
			form16.poll_form16_jobs()

		self.assertEqual(frappe.db.get_value("Form 16", stale.name, "part_b_status"), "Failed")
		self.assertEqual(frappe.db.get_value("Form 16", fresh.name, "part_b_status"), "Requested")
		polled = [call.args[0] for call in poll_one.call_args_list]
		self.assertIn(fresh.name, polled)
		self.assertNotIn(stale.name, polled)

	def test_create_forms_skips_employees_that_already_have_one(self):
		self._form16(self.employees[0])
		ret = frappe._dict(
			name=None,
			company="_Test Company",
			tan="ABCD12345E",
			financial_year=self.fy,
			add_comment=MagicMock(),
		)
		annexure = [
			{"employee": e, "pan": "ABCPK1234E", "gross_salary": 1, "taxable_income": 1, "total_tax": 1}
			for e in self.employees
		]
		real_get_doc = frappe.get_doc

		def get_doc(*args, **kwargs):
			return ret if args[:1] == ("TDS Return",) else real_get_doc(*args, **kwargs)

		with (
			patch.object(form16.frappe, "get_doc", side_effect=get_doc),
			patch.object(sheet_json, "_salary_annexure", return_value=annexure),
		):
			created = form16._create_forms("TDS-RET-X")

		self.assertEqual(created, {"created": 1, "skipped": 1, "failed": 0})
		self.assertTrue(
			frappe.db.exists("Form 16", {"employee": self.employees[1], "financial_year": self.fy})
		)


class TestJobDedupe(FrappeTestCase):
	def test_filing_step_is_queued_once_per_return(self):
		doc = frappe._dict(check_permission=lambda perm: None)
		with (
			patch.object(filing.frappe, "get_doc", return_value=doc),
			patch.object(filing, "_check_precondition"),
			patch.object(filing, "is_scheduler_inactive", return_value=False),
			patch.object(filing.frappe, "enqueue") as enqueue,
		):
			filing.enqueue_step("TDS-RET-X", "validate")
			filing.enqueue_step("TDS-RET-X", "generate_txt")

		ids = {call.kwargs["job_id"] for call in enqueue.call_args_list}
		self.assertEqual(ids, {"tds-return-TDS-RET-X"})
		self.assertTrue(all(call.kwargs["deduplicate"] for call in enqueue.call_args_list))

	def test_form16_jobs_are_deduplicated(self):
		ret = frappe._dict(quarter="Q4", check_permission=lambda perm: None)
		with (
			patch.object(form16.frappe, "get_doc", return_value=ret),
			patch.object(form16.frappe, "enqueue") as enqueue,
		):
			form16.enqueue_part_b("F16-X")
			form16.create_forms_for_return("TDS-RET-X")

		ids = [call.kwargs["job_id"] for call in enqueue.call_args_list]
		self.assertEqual(ids, ["form16-F16-X-b", "form16-create-TDS-RET-X"])
		self.assertTrue(all(call.kwargs["deduplicate"] for call in enqueue.call_args_list))


class TestPollWrites(FrappeTestCase):
	def test_running_job_updates_only_the_log_row(self):
		doc = MagicMock(docstatus=0)
		doc.name = "TDS-RET-X"
		doc.get_open_job.return_value = {"request_type": "Validate", "job_id": "job-1", "row": "row-1"}
		client = MagicMock()
		client.request.return_value = {"data": {"status": "processing"}}

		with (
			patch.object(filing.frappe, "get_doc", return_value=doc),
			patch.object(filing, "SandboxTDSClient", return_value=client),
			patch.object(filing, "_job_age_seconds", return_value=60),
			patch.object(filing.frappe.db, "set_value") as set_value,
		):
			filing.poll_return("TDS-RET-X")

		set_value.assert_called_once_with("TDS Return Action", "row-1", "status", "processing")
		doc.save.assert_not_called()

	def test_only_running_polls_skip_the_integration_log(self):
		client = SandboxTDSClient.__new__(SandboxTDSClient)
		client.mock = 0
		client.api_secret = None
		cases = (
			("GET", {"job_id": "job-1"}, "processing", False),
			("GET", {"job_id": "job-1"}, "succeeded", True),
			("GET", {"job_id": "job-1"}, "failed", True),
			("POST", None, "created", True),
		)
		for method, params, status, logged in cases:
			body = {"code": 200, "data": {"status": status}}
			client._session = MagicMock()
			client._session.request.return_value = MagicMock(status_code=200, json=lambda body=body: body)
			with patch.object(SandboxTDSClient, "_log_request") as log:
				client._raw_request(method, "https://api.example/tds", params=params)
			self.assertEqual(log.called, logged, (method, status))

	def test_failed_poll_is_always_logged(self):
		client = SandboxTDSClient.__new__(SandboxTDSClient)
		client.mock = 0
		client.api_secret = None
		client._session = MagicMock()
		client._session.request.return_value = MagicMock(
			status_code=500, json=lambda: {"code": 500, "message": "boom", "data": {"status": "processing"}}
		)
		with patch.object(SandboxTDSClient, "_log_request") as log:
			with self.assertRaises(frappe.ValidationError):
				client._raw_request("GET", "https://api.example/tds", params={"job_id": "job-1"})
		self.assertTrue(log.called)


class TestSheetQueries(FrappeTestCase):
	def test_challan_keys_one_query_including_other_quarters(self):
		doc = frappe._dict(
			deductees=[
				frappe._dict(challan="CH-1"),
				frappe._dict(challan="CH-1"),
				frappe._dict(challan="CH-LAST-Q"),
				frappe._dict(challan=None),
			]
		)
		rows = [
			frappe._dict(name="CH-1", challan_serial_no="1", bsr_code="B1"),
			frappe._dict(name="CH-LAST-Q", challan_serial_no="2", bsr_code="B2"),
		]
		with patch.object(sheet_json.frappe, "get_all", return_value=rows) as get_all:
			keys = sheet_json._challan_keys(doc)

		get_all.assert_called_once()
		self.assertEqual(sorted(get_all.call_args.kwargs["filters"]["name"][1]), ["CH-1", "CH-LAST-Q"])
		self.assertEqual(keys, {"CH-1": ("1", "B1"), "CH-LAST-Q": ("2", "B2")})

	def test_deleted_challan_counts_as_unlinked(self):
		doc = frappe._dict(deductees=[frappe._dict(challan="CH-GONE", tax_deducted=100)])
		with patch.object(sheet_json.frappe, "get_all", return_value=[]):
			allocated = sheet_json._allocations(doc)
		self.assertEqual(allocated[(None, None)]["rows"], 1)

	def test_salary_annexure_uses_each_employees_latest_slip(self):
		doc = frappe._dict(
			company="_Test Company",
			financial_year="FY",
			deductees=[frappe._dict(employee=e) for e in ("E1", "E1", "E2", "E3")],
		)
		# newest first, as the query orders them
		slips = [
			frappe._dict(
				employee="E1",
				employee_name="One",
				annual_taxable_amount=900,
				total_income_tax=90,
				gross_year_to_date=1000,
			),
			frappe._dict(
				employee="E2",
				employee_name="Two",
				annual_taxable_amount=400,
				total_income_tax=40,
				gross_year_to_date=500,
			),
			frappe._dict(
				employee="E1",
				employee_name="One",
				annual_taxable_amount=100,
				total_income_tax=10,
				gross_year_to_date=100,
			),
		]

		def get_all(doctype, **kwargs):
			return slips if doctype == "Salary Slip" else [("E1", " abcpk1234e "), ("E2", None)]

		with (
			patch.object(sheet_json.frappe.db, "get_value", return_value=("2026-04-01", "2027-03-31")),
			patch.object(sheet_json.frappe, "get_all", side_effect=get_all) as queries,
		):
			annexure = {row["employee"]: row for row in sheet_json._salary_annexure(doc)}

		self.assertEqual(queries.call_count, 2)
		self.assertEqual(set(annexure), {"E1", "E2"})
		self.assertEqual(annexure["E1"]["taxable_income"], 900)
		self.assertEqual(annexure["E1"]["pan"], "ABCPK1234E")
		self.assertEqual(annexure["E2"]["name"], "Two")
		self.assertEqual(annexure["E2"]["pan"], "")
