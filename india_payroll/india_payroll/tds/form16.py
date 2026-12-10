"""Form 16 generation: Part B from salary data, Part A from TRACES.

Part B (the salary/tax computation) is built from the employee's annual salary
figures and rendered by Sandbox. Part A (the TDS certificate from TRACES) can
only be requested after the Q4 return has been filed; it is an async TRACES
request that is polled to completion.
"""

import frappe
from frappe import _
from frappe.utils import add_to_date, flt, now_datetime

from india_payroll.india_payroll.tds.filing import (
	FAILURE_STATUSES,
	MAX_JOB_AGE_MINUTES,
	SUCCESS_STATUSES,
	_attach,
	_data,
	_download_result,
	_extract_from_zip,
)
from india_payroll.india_payroll.tds.sandbox_client import SandboxTDSClient
from india_payroll.india_payroll.tds.validators import normalize_financial_year

PART_B_ENDPOINT = "tds/reports/form-16-part-b"
# Part A comes from TRACES, whose documented contract is
# POST /tds/compliance/traces/deductors/forms/form16 with the deductor's TRACES
# credentials plus a challan-based security challenge. Those inputs are not
# modelled on Form 16 yet, so the endpoint stays overridable via site_config.
PART_A_ENDPOINT = "tds/compliance/traces/deductors/forms/form16"


def endpoint(part: str) -> str:
	default = PART_B_ENDPOINT if part == "b" else PART_A_ENDPOINT
	return frappe.conf.get(f"sandbox_tds_form16_part_{part}_endpoint") or default


# ----------------------------------------------------------- bulk creation
@frappe.whitelist()
def create_forms_for_return(return_name: str) -> None:
	"""Create a Form 16 record for each employee in a filed Q4 TDS Return."""
	ret = frappe.get_doc("TDS Return", return_name)
	ret.check_permission("write")
	if ret.quarter != "Q4":
		frappe.throw(_("Form 16 is generated from the Q4 return (which carries the annual annexure)."))

	frappe.enqueue(
		_create_forms,
		queue="long",
		enqueue_after_commit=True,
		job_id=f"form16-create-{return_name}",
		deduplicate=True,
		return_name=return_name,
	)


def _create_forms(return_name: str) -> dict:
	"""Background job: create the missing Form 16s, publishing "n of N" progress to the user who started it.
	The final counts go to that user as a message and onto the return's timeline (readable after the page is closed)."""
	from india_payroll.india_payroll.tds.sheet_json import _salary_annexure

	ret = frappe.get_doc("TDS Return", return_name)
	annexure = _salary_annexure(ret)
	existing = set(
		frappe.get_all(
			"Form 16",
			filters={
				"financial_year": ret.financial_year,
				"employee": ["in", [row["employee"] for row in annexure]],
			},
			pluck="employee",
		)
		if annexure
		else []
	)
	counts = {"created": 0, "skipped": 0, "failed": 0}
	total = len(annexure)
	for i, row in enumerate(annexure, 1):
		if row["employee"] in existing:
			counts["skipped"] += 1
		else:
			frappe.db.savepoint("form16_create")
			try:
				frappe.get_doc(
					{
						"doctype": "Form 16",
						"employee": row["employee"],
						"pan": row["pan"],
						"company": ret.company,
						"tan": ret.tan,
						"financial_year": ret.financial_year,
						"tds_return": ret.name,
						"gross_salary": flt(row["gross_salary"]),
						"total_taxable_income": flt(row["taxable_income"]),
						"total_tax_deducted": flt(row["total_tax"]),
					}
				).insert()
				counts["created"] += 1
			except Exception:
				# One bad row must not roll back the Form 16s already created.
				frappe.db.rollback(save_point="form16_create")
				frappe.log_error(title=f"Form 16 creation failed for {row['employee']} ({return_name})")
				counts["failed"] += 1
		frappe.publish_progress(
			i * 100 / total,
			title=_("Creating Form 16"),
			description=_("{0} of {1} done: {2} created, {3} failed").format(
				i, total, counts["created"], counts["failed"]
			),
		)

	summary = _("Form 16: {0} created, {1} skipped (already exist), {2} failed.").format(
		counts["created"], counts["skipped"], counts["failed"]
	)
	ret.add_comment("Info", summary)
	frappe.publish_realtime("msgprint", summary, after_commit=True)  # to the user who started the job
	return counts


# ------------------------------------------------------------------ enqueue
def enqueue_part_b(docname: str) -> str | None:
	job = frappe.enqueue(
		run_part_b,
		queue="long",
		timeout=600,
		enqueue_after_commit=True,
		job_id=f"form16-{docname}-b",
		deduplicate=True,
		docname=docname,
	)
	frappe.msgprint(_("Form 16 Part B generation started."), alert=True)
	return job.id if job else None


def enqueue_part_a(docname: str) -> str | None:
	doc = frappe.get_doc("Form 16", docname)
	if not (
		doc.tds_return
		and frappe.db.get_value("TDS Return", doc.tds_return, "filing_status") in ("Filed", "Accepted")
	):
		frappe.throw(_("Part A can only be requested after the linked Q4 return is filed."))
	job = frappe.enqueue(
		run_part_a,
		queue="long",
		timeout=600,
		enqueue_after_commit=True,
		job_id=f"form16-{docname}-a",
		deduplicate=True,
		docname=docname,
	)
	frappe.msgprint(_("Form 16 Part A requested from TRACES."), alert=True)
	return job.id if job else None


# -------------------------------------------------------------------- submit
def run_part_b(docname: str) -> None:
	doc = frappe.get_doc("Form 16", docname)
	client = SandboxTDSClient()
	resp = client.request(
		"POST",
		endpoint("b"),
		json_body={
			"tan": doc.tan,
			"pan": doc.pan,
			"financial_year": normalize_financial_year(doc.financial_year),
			"employee": doc.employee,
		},
		reference_doctype="Form 16",
		reference_name=doc.name,
	)
	job_id = _job_id(resp, "B")
	doc.db_set({"part_b_job_id": job_id, "part_b_status": "Requested"})


def run_part_a(docname: str) -> None:
	doc = frappe.get_doc("Form 16", docname)
	client = SandboxTDSClient()
	resp = client.request(
		"POST",
		endpoint("a"),
		json_body={
			"tan": doc.tan,
			"pan": doc.pan,
			"financial_year": normalize_financial_year(doc.financial_year),
		},
		reference_doctype="Form 16",
		reference_name=doc.name,
	)
	data = _data(resp)
	doc.db_set(
		{
			"part_a_job_id": _job_id(resp, "A"),
			"traces_request_id": data.get("request_id") or data.get("traces_request_id"),
			"part_a_status": "Requested",
		}
	)


def _job_id(resp: dict, part: str) -> str:
	job_id = _data(resp).get("job_id")
	if not job_id:
		frappe.throw(_("Sandbox did not return a job id for Form 16 Part {0}.").format(part))
	return job_id


def poll_form16_jobs() -> None:
	"""Scheduled: download Part A / Part B PDFs once Sandbox jobs complete."""
	# A job that never finishes would be polled forever. `modified` is set when the job is
	# requested and is left alone by polls that find it still running.
	cutoff = add_to_date(now_datetime(), minutes=-MAX_JOB_AGE_MINUTES)
	for part in ("a", "b"):
		status_field = f"part_{part}_status"
		job_field = f"part_{part}_job_id"
		frappe.db.set_value(
			"Form 16",
			{status_field: "Requested", "modified": ["<", cutoff]},
			status_field,
			"Failed",
		)
		names = frappe.get_all(
			"Form 16",
			filters={status_field: "Requested", job_field: ["is", "set"]},
			pluck="name",
		)
		for name in names:
			try:
				_poll_one(name, part)
				frappe.db.commit()  # nosemgrep: commit each Form 16 so one item's failure and rollback doesn't discard earlier iterations' progress
			except Exception:
				frappe.db.rollback()
				frappe.log_error(title=f"Form 16 Part {part.upper()} poll failed for {name}")


def _poll_one(docname: str, part: str) -> None:
	doc = frappe.get_doc("Form 16", docname)
	job_id = doc.get(f"part_{part}_job_id")
	client = SandboxTDSClient()
	resp = client.request(
		"GET",
		endpoint(part),
		params={"job_id": job_id},
		reference_doctype="Form 16",
		reference_name=doc.name,
	)
	data = _data(resp)
	status = str(data.get("status") or "").lower()

	if status in FAILURE_STATUSES:
		doc.db_set(f"part_{part}_status", "Failed")
		return
	if status not in SUCCESS_STATUSES:
		return

	content = _certificate_bytes(client, data, part)
	if not content:
		return
	filename, payload = _form16_artifact(content, doc.name, part)
	_attach(doc, f"part_{part}_file", filename, payload)
	doc.db_set(f"part_{part}_status", "Available")


def _form16_artifact(content: bytes, docname: str, part: str) -> tuple[str, bytes]:
	base = f"{docname}-part-{part.upper()}"
	pdf = _extract_from_zip(content, ".pdf")
	if pdf:
		return f"{base}.pdf", pdf
	if content[:5] == b"%PDF-":
		return f"{base}.pdf", content
	return f"{base}.zip", content


def _certificate_bytes(client: SandboxTDSClient, data: dict, part: str) -> bytes | None:
	"""TRACES returns certificates as a list of zip URLs; reports return a single file."""
	urls = data.get("certificate_zip_urls")
	if isinstance(urls, list) and urls:
		return client.fetch_file(urls[0])

	key = "form_16_part_b" if part == "b" else "form_16_part_a"
	return _download_result(client, data, key, required=False) or _download_result(
		client, data, "form_16", required=False
	)
