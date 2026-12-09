import frappe
from quickbooks_integration.api.inventory_cogs_sync import sync_inventory_cogs_valuation


def execute():
    """
    Migration Patch: Reconcile Multipro / QuickBooks Deposits, Payment Ledger & FX Alignments
    1. Issue 1 (ACC-JV-2026-22776 & ACC-JV-2026-22777):
       - Purges duplicate Payment Ledger Entry rows created during prior re-syncs.
       - Resyncs via inventory_cogs_sync so USD account currency columns reflect 0.00 USD
         on pure NGN FX translation lines (restoring true USD balances on CUST-2025-00016
         and SUP-2025-00017 while keeping NGN Balance Sheet 100% unchanged).
    2. Issue 2 (ACC-JV-2026-05795 / DEP-19126, NGN 2,000,000 FCMB Deposit):
       - Reassigns party from CMN0463 (MCPL IKORODU MFC) to CUST-2025-00009
         (OmniRetail Technologies Limited) across JV Account, GL Entry, and PLE.
    3. Issue 3 (ACC-JV-2026-05881, 05882, 05879, 05803):
       - Reassigns the 4 MULTIPRO CONS.P Bank Deposits from CMN0463 to CUST-2025-00008
         (Multipro Consumer Products Limited).
       - Links 05881 (3,895,000.00) -> 05593 and 05882 (12,525,397.50) -> 05592.
       - Allocates 05879 (2,780,312.50) against 05588 (749,406.50), 05587 (1,662,134.00),
         and 05586 (153,750.00), leaving 215,022.00 + 1,191,562.50 (05803) = 1,406,584.50
         as unallocated customer credit on CUST-2025-00008.
    - Fully idempotent; zero impact on native Movam operational entries.
    """
    company = "Movam Technologies Limited"
    print("\n--- Starting Reconcile Multipro & Deposits Migration Patch ---")

    # 1. Fix Issue 1: Clear stale PLEs and resync FOREX-ADJ / COGS-ADJ entries
    frappe.clear_cache()
    sync_inventory_cogs_valuation(company)
    print("  [ISSUE 1] Resynced FOREX-ADJ-2024 (22776) & FOREX-ADJ-2025 (22777) with clean PLEs and 0.00 USD FX lines.")

    # 2. Fix Issue 2: Reassign ACC-JV-2026-05795 (DEP-19126) from CMN0463 to CUST-2025-00009
    if frappe.db.exists("Journal Entry", "ACC-JV-2026-05795") and frappe.db.exists("Customer", "CUST-2025-00009"):
        reassign_party("ACC-JV-2026-05795", "CMN0463", "CUST-2025-00009")
        print("  [ISSUE 2] Reassigned ACC-JV-2026-05795 (DEP-19126, 2,000,000.00) -> CUST-2025-00009 (OmniRetail Technologies Limited).")

    # 3. Fix Issue 3: Reassign 4 MULTIPRO CONS.P deposits to CUST-2025-00008 and link to the 5 Invoice JVs
    if frappe.db.exists("Customer", "CUST-2025-00008"):
        for dep_jv in ["ACC-JV-2026-05881", "ACC-JV-2026-05882", "ACC-JV-2026-05879", "ACC-JV-2026-05803"]:
            if frappe.db.exists("Journal Entry", dep_jv):
                reassign_party(dep_jv, "CMN0463", "CUST-2025-00008")

        # Exact 1:1 allocations
        link_single_deposit_to_invoice("ACC-JV-2026-05881", "ACC-JV-2026-05593")
        link_single_deposit_to_invoice("ACC-JV-2026-05882", "ACC-JV-2026-05592")

        # Multi-invoice allocation of ACC-JV-2026-05879 (2,780,312.50)
        allocate_deposit_across_invoices(
            "ACC-JV-2026-05879",
            "CUST-2025-00008",
            [
                ("ACC-JV-2026-05588", 749406.50),
                ("ACC-JV-2026-05587", 1662134.00),
                ("ACC-JV-2026-05586", 153750.00),
                (None, 215022.00),
            ],
        )
        print("  [ISSUE 3] Reassigned & linked MULTIPRO CONS.P deposits to CUST-2025-00008 and cleared all 5 Invoice JVs.")

    frappe.db.commit()
    print("--- Reconcile Multipro & Deposits Migration Patch Completed Successfully ---\n")


def reassign_party(jv_name, old_party, new_party):
    frappe.db.sql("""
        UPDATE `tabJournal Entry Account`
        SET party = %s
        WHERE parent = %s AND party_type = 'Customer' AND party = %s
    """, (new_party, jv_name, old_party))

    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET party = %s
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND party_type = 'Customer' AND party = %s
    """, (new_party, jv_name, old_party))

    frappe.db.sql("""
        UPDATE `tabPayment Ledger Entry`
        SET party = %s
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND party_type = 'Customer' AND party = %s
    """, (new_party, jv_name, old_party))


def link_single_deposit_to_invoice(dep_jv, inv_jv):
    if not (frappe.db.exists("Journal Entry", dep_jv) and frappe.db.exists("Journal Entry", inv_jv)):
        return

    frappe.db.sql("""
        UPDATE `tabJournal Entry Account`
        SET reference_type = 'Journal Entry', reference_name = %s
        WHERE parent = %s AND account LIKE '1210%%' AND credit > 0
    """, (inv_jv, dep_jv))

    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET against_voucher_type = 'Journal Entry', against_voucher = %s
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND account LIKE '1210%%' AND credit > 0
    """, (inv_jv, dep_jv))

    frappe.db.sql("""
        UPDATE `tabPayment Ledger Entry`
        SET against_voucher_type = 'Journal Entry', against_voucher_no = %s
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND account LIKE '1210%%' AND delinked = 0
    """, (inv_jv, dep_jv))


def allocate_deposit_across_invoices(dep_jv, party, allocations):
    if not frappe.db.exists("Journal Entry", dep_jv):
        return

    existing_ar_rows = frappe.db.sql("""
        SELECT name, reference_name, credit
        FROM `tabJournal Entry Account`
        WHERE parent = %s AND account LIKE '1210%%' AND credit > 0
    """, (dep_jv,), as_dict=True)

    expected_refs = {inv: amt for inv, amt in allocations if inv}
    current_refs = {r.reference_name: r.credit for r in existing_ar_rows if r.reference_name}
    if current_refs == expected_refs:
        return

    template_jea = frappe.db.sql("""
        SELECT * FROM `tabJournal Entry Account`
        WHERE parent = %s AND account LIKE '1210%%' AND credit > 0
        LIMIT 1
    """, (dep_jv,), as_dict=True)
    if not template_jea:
        return
    template_jea = template_jea[0]

    template_ple = frappe.db.sql("""
        SELECT * FROM `tabPayment Ledger Entry`
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND account LIKE '1210%%' AND delinked = 0
        LIMIT 1
    """, (dep_jv,), as_dict=True)
    if not template_ple:
        return
    template_ple = template_ple[0]

    frappe.db.sql("""
        DELETE FROM `tabJournal Entry Account`
        WHERE parent = %s AND account LIKE '1210%%' AND credit > 0
    """, (dep_jv,))

    max_idx = frappe.db.sql("""
        SELECT COALESCE(MAX(idx), 0) FROM `tabJournal Entry Account` WHERE parent = %s
    """, (dep_jv,))[0][0]

    frappe.db.sql("""
        DELETE FROM `tabPayment Ledger Entry`
        WHERE voucher_type = 'Journal Entry' AND voucher_no = %s
          AND account LIKE '1210%%' AND delinked = 0
    """, (dep_jv,))

    for offset, (inv_jv, amt) in enumerate(allocations, 1):
        jea_doc = frappe.new_doc("Journal Entry Account")
        jea_data = {k: v for k, v in template_jea.items() if k not in ("name", "creation", "modified", "idx")}
        jea_data.update({
            "party_type": "Customer",
            "party": party,
            "debit": 0.0,
            "credit": amt,
            "debit_in_account_currency": 0.0,
            "credit_in_account_currency": amt,
            "reference_type": "Journal Entry" if inv_jv else None,
            "reference_name": inv_jv,
            "idx": max_idx + offset,
        })
        jea_doc.update(jea_data)
        jea_doc.insert(ignore_permissions=True)

        ple_doc = frappe.new_doc("Payment Ledger Entry")
        ple_data = {k: v for k, v in template_ple.items() if k not in ("name", "creation", "modified")}
        ple_data.update({
            "party_type": "Customer",
            "party": party,
            "amount": -amt,
            "amount_in_account_currency": -amt,
            "against_voucher_type": "Journal Entry",
            "against_voucher_no": inv_jv if inv_jv else dep_jv,
            "voucher_detail_no": jea_doc.name,
        })
        ple_doc.update(ple_data)
        ple_doc.insert(ignore_permissions=True)
