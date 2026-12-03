"""Deterministic synthetic corpus and questions for retrieval evaluation.

No real customer data is used. Documents are generated into a temporary
directory by ``document_app.evaluation.corpus``.
"""

from __future__ import annotations

_ESCALATION_STEPS = "\n\n".join(
    (
        f"Escalation step {index}: the support agent records the case, confirms "
        "the order reference, and notes the customer's preferred contact method. "
        "Routine cases are reviewed within two business days."
    )
    for index in range(1, 61)
)

_DISTRACTORS = [
    {
        "key": "refund_faq",
        "filename": "refund_faq.txt",
        "title": "Refund FAQ",
        "kind": "txt",
        "content": (
            "# Refund FAQ\n\n"
            "## Returns\n\n"
            "Customers can return an item after contacting support. The support "
            "team confirms the order, checks the delivery date, and explains the "
            "available options. Refunds are reviewed case by case.\n\n"
            "## Escalation\n\n"
            "If a refund question is unresolved, a senior support agent reviews "
            "the purchase and the customer's notes. The agent may request more "
            "information about the delivery and the original payment method.\n\n"
            "## Timing\n\n"
            "Refund processing depends on the payment provider. Customers should "
            "keep the return receipt until the refund appears on their statement."
        ),
    },
    {
        "key": "vendor_terms",
        "filename": "vendor_terms.txt",
        "title": "Vendor Terms",
        "kind": "txt",
        "content": (
            "# Vendor Terms\n\n"
            "## Payment\n\n"
            "The vendor submits an invoice that references the purchase order. "
            "Payment terms are agreed in the contract and confirmed by the "
            "procurement office before the invoice is approved.\n\n"
            "## Renewal\n\n"
            "The agreement may renew automatically. Either party can discuss the "
            "renewal notice and pricing before the anniversary date. Written "
            "notice is preferred for any change to the agreement.\n\n"
            "## Records\n\n"
            "Both parties keep copies of the contract, purchase order, invoices, "
            "and renewal correspondence for audit purposes."
        ),
    },
    {
        "key": "travel_faq",
        "filename": "travel_faq.txt",
        "title": "Travel FAQ",
        "kind": "txt",
        "content": (
            "# Travel FAQ\n\n"
            "## Ground Transport\n\n"
            "Ground transport should be booked through the travel portal. Each "
            "region has a daily limit for local transport, and travellers should "
            "keep receipts for every trip. Public transport is preferred where "
            "practical.\n\n"
            "## Approvals\n\n"
            "An expensive trip may need approval before booking. The approver "
            "reviews the itinerary, the estimated cost, and the business reason. "
            "Submit the request early so the trip can be booked in time.\n\n"
            "## Expenses\n\n"
            "Expense claims must include receipts and the purpose of the trip."
        ),
    },
    {
        "key": "procurement_guide",
        "filename": "procurement_guide.txt",
        "title": "Procurement Guide",
        "kind": "txt",
        "content": (
            "# Procurement Guide\n\n"
            "## Purchase Orders\n\n"
            "A purchase order is required before a vendor supplies goods or "
            "services. The procurement team checks the contract, the vendor "
            "record, and the budget. Invoices must match the purchase order.\n\n"
            "## Vendor Management\n\n"
            "Vendors are reviewed before renewal. The review covers payment "
            "terms, delivery performance, and any notice required to change the "
            "agreement.\n\n"
            "## Contracts\n\n"
            "Contract identifiers are recorded in the procurement system. Keep "
            "the signed agreement and all renewal notices with the vendor file."
        ),
    },
    {
        "key": "expense_policy",
        "filename": "expense_policy.txt",
        "title": "Expense Policy",
        "kind": "txt",
        "content": (
            "# Expense Policy\n\n"
            "## Travel\n\n"
            "Employees book travel through the approved portal and keep all "
            "receipts. Economy travel is standard. Any expensive booking needs "
            "approval before the reservation is made.\n\n"
            "## Limits\n\n"
            "Each region publishes a daily limit for meals and local transport. "
            "Claims above the limit require a short business justification.\n\n"
            "## Reimbursement\n\n"
            "Submit expense claims within the current reporting period."
        ),
    },
]

DOCUMENTS = [
    {
        "key": "refund",
        "filename": "refund_policy.txt",
        "title": "Refund Policy",
        "kind": "txt",
        "content": (
            "# Refund Policy\n\n"
            "## Eligibility\n\n"
            "Customers may request a refund within 30 days of delivery. The item "
            "must be unused and the original packaging should be included. "
            "Digital licenses are refundable only before activation.\n\n"
            "## Escalation\n\n"
            f"{_ESCALATION_STEPS}\n\n"
            "The final escalation owner is Dana Whitfield, extension 4417. "
            "Contact Dana only after the standard review has completed."
        ),
    },
    {
        "key": "contract",
        "filename": "vendor_contract.pdf",
        "title": "Kestrel Vendor Agreement",
        "kind": "pdf",
        "pages": [
            [
                "Vendor Agreement - Kestrel Systems",
                "This agreement covers the supply of monitoring equipment.",
                "The contract identifier is Kestrel-7.",
                "All notices must be written and delivered to the procurement office.",
            ],
            [
                "Purchase Order",
                "The purchase order number is PO-2026-0042.",
                "Payment terms are Net 45 days from a valid invoice.",
                "Invoices must reference the purchase order number.",
                "The audit record number is 83740162.",
            ],
            [
                "Renewal",
                "The renewal notice period is 60 days before the anniversary date.",
                "Either party may decline renewal by written notice.",
                "Pricing is reviewed annually before the renewal date.",
            ],
        ],
    },
    {
        "key": "travel",
        "filename": "travel_handbook.docx",
        "title": "Travel Handbook",
        "kind": "docx",
        "blocks": [
            ("heading", 1, "Travel Policy"),
            ("para", "Employees should book travel through the approved portal."),
            ("para", "Economy class is standard for flights under six hours."),
            ("heading", 2, "Ground Transport"),
            ("para", "Use public transport where practical and keep receipts."),
            (
                "table",
                [
                    ["Region", "Daily limit"],
                    ["EMEA", "120 EUR"],
                    ["APAC", "150 USD"],
                    ["Americas", "180 USD"],
                ],
            ),
            ("heading", 2, "Approvals"),
            ("para", "Trips above 1,500 USD require director approval."),
            ("para", "Submit the approval request before booking."),
        ],
    },
    *_DISTRACTORS,
]

QUESTIONS = [
    {
        "id": "refund_paraphrase",
        "kind": "paraphrase",
        "question": "How long does a customer have to return a purchase for a refund?",
        "document": "refund_policy.txt",
        "marker": "30 days",
        "expected_section": "Refund Policy > Eligibility",
    },
    {
        "id": "refund_near_end",
        "kind": "near_end",
        "question": "Who owns the final escalation for unresolved refund cases?",
        "document": "refund_policy.txt",
        "marker": "Dana Whitfield",
        "expected_section": "Refund Policy > Escalation",
    },
    {
        "id": "contract_exact_po",
        "kind": "exact_identifier",
        "question": "What is the purchase order number for Kestrel Systems?",
        "document": "vendor_contract.pdf",
        "marker": "PO-2026-0042",
        "expected_page": 2,
    },
    {
        "id": "contract_exact_id",
        "kind": "exact_identifier",
        "question": "What is the contract identifier for Kestrel Systems?",
        "document": "vendor_contract.pdf",
        "marker": "Kestrel-7",
        "expected_page": 1,
    },
    {
        "id": "contract_paraphrase",
        "kind": "paraphrase",
        "question": "How much notice is required before the agreement renews?",
        "document": "vendor_contract.pdf",
        "marker": "60 days",
        "expected_page": 3,
    },
    {
        "id": "travel_table",
        "kind": "exact_identifier",
        "question": "What is the daily ground transport limit for EMEA?",
        "document": "travel_handbook.docx",
        "marker": "120 EUR",
        "expected_section": "Travel Policy > Ground Transport",
    },
    {
        "id": "travel_paraphrase",
        "kind": "paraphrase",
        "question": "Do I need approval for an expensive trip?",
        "document": "travel_handbook.docx",
        "marker": "director approval",
        "expected_section": "Travel Policy > Approvals",
    },
    {
        "id": "unanswerable_parental_leave",
        "kind": "unanswerable",
        "question": "How many weeks of parental leave do employees receive?",
        "document": None,
        "marker": None,
    },
    {
        "id": "unanswerable_parking",
        "kind": "unanswerable",
        "question": "Which office has the largest parking garage?",
        "document": None,
        "marker": None,
    },
]

# Synthetic company pilot patterns. Each marker is checked in the named source.
PILOT_QUESTIONS = [
    {"id": "pilot_exact_po", "category": "exact_identifier", "question": "Find PO-2026-0042",
     "evidence": [("vendor_contract.pdf", "PO-2026-0042")]},
    {"id": "pilot_exact_contract", "category": "exact_identifier", "question": "Open Kestrel-7",
     "evidence": [("vendor_contract.pdf", "Kestrel-7")]},
    {"id": "pilot_numeric_audit", "category": "exact_identifier", "question": "Find audit record 83740162",
     "evidence": [("vendor_contract.pdf", "83740162")]},
    {"id": "pilot_refund", "category": "natural_language", "question": "When may a customer ask for a refund?",
     "evidence": [("refund_policy.txt", "30 days")]},
    {"id": "pilot_approval", "category": "natural_language", "question": "Who approves an expensive trip?",
     "evidence": [("travel_handbook.docx", "director approval")]},
    {"id": "pilot_cross_policy", "category": "cross_document",
     "question": "Compare the refund deadline with the vendor renewal notice period",
     "evidence": [("refund_policy.txt", "30 days"), ("vendor_contract.pdf", "60 days")]},
    {"id": "pilot_cross_finance", "category": "cross_document",
     "question": "Which purchase order and travel approval rule apply?",
     "evidence": [("vendor_contract.pdf", "PO-2026-0042"), ("travel_handbook.docx", "director approval")]},
    {"id": "pilot_unknown", "category": "unanswerable", "question": "What is the office parking capacity?",
     "evidence": []},
]
