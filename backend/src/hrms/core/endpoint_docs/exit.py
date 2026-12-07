"""Endpoint docs: Exit management."""

DOCS: dict[str, tuple[str, str]] = {
    "list_exits": (
        "List exit cases",
        """
Resignations on the exit board, with the five summary counts (open resignations, on notice,
clearance still pending, full-and-final pending, and exits completed this month).

Filter with `q` (name, employee number or reason), `department` (a department id) and `status`
(`SUBMITTED`, `NOTICE`, `CLEARANCE`, `FNF_PENDING`, `COMPLETED`). `format=csv` downloads the
same rows. Needs `people.read`. A scoped user sees only employments in scope.
""",
    ),
    "create_exit": (
        "Record a resignation",
        """
Opens an exit case and, when the employee is not already on notice, places them on notice
through the personnel-action path. Seeds the department, IT, admin, accounts and HR checklist
(work handover, laptop, email/access, ID card, keys, advance/loan, HR clearance). Needs
`people.write`.
""",
    ),
    "get_exit": (
        "Get an exit case",
        """
The resignation, clearance checklist, exit interview and full-and-final status. Needs
`people.read`.
""",
    ),
    "update_clearance": (
        "Update a clearance item",
        """
Sets one checklist row to `PENDING`, `CLEARED` or `EXCEPTION`, with remarks. The case status
moves between notice, clearance and full-and-final as the checklist changes. Needs
`people.write`.
""",
    ),
    "save_interview": (
        "Save the exit interview",
        """
Records why the employee is leaving, feedback, suggestions, whether they would recommend the
company, and whether they are eligible for rehire. Needs `people.write`.
""",
    ),
    "update_fnf": (
        "Update full-and-final status",
        """
Sets the settlement to `PENDING`, `IN_PROGRESS` or `COMPLETED`, with remarks. Needs
`people.write`.
""",
    ),
    "mark_exception": (
        "Approve a clearance exception",
        """
Records the reason an exit may be completed while a checklist item is still pending. Without
this reason, final separation is refused. Needs `people.write`.
""",
    ),
    "complete_exit": (
        "Complete the exit",
        """
Applies separation when every checklist item is cleared or an approved exception has a reason.
Refuses with 409 while any item is still `PENDING` and no exception reason is recorded. Needs
`people.write`.
""",
    ),
    "generate_letter": (
        "Generate a relieving or experience letter",
        """
Prints a PDF with the company brand, logo and signatory, and the employee's name, id,
designation, department, joining date and last working day. `kind` is `relieving` or
`experience`. The file is stored and returned. Needs `people.write`.
""",
    ),
    "upload_letter": (
        "Upload a signed letter",
        """
Stores a manually signed PDF (8 MB or less) as the relieving or experience letter. Needs
`people.write`.
""",
    ),
    "download_letter": (
        "Download a letter",
        """
Returns the stored relieving or experience letter PDF. Needs `people.read`.
""",
    ),
}
