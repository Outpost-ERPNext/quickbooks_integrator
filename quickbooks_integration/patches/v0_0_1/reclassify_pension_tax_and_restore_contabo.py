import frappe


def execute():
    """
    Migration Patch: Reclassify QBO Pension & Tax Ledgers + Restore Contabo Reconciliation
    1. Moves QuickBooks-migrated entries (cost_center LIKE 'QuickBooks%%'):
       - 229130 - Provision for Pension - MTL -> 226020 - Pension Contribution Payable - MTL
       - 230010 - Corporate Income Tax Payable - MTL -> 229170 - Provision for Income Tax - MTL
       (Zero impact on native Movam operational entries.)
    2. Re-reconciles any remaining unreconciled invoices & payments for SUP-2025-00019 (Contabo Services)
       using ERPNext Payment Reconciliation (FIFO).
    - Fully idempotent.
    """
    company = "Movam Technologies Limited"
    print("\n--- Starting Reclassify Pension/Tax & Restore Contabo Migration Patch ---")

    # 1. Reclassify QuickBooks-migrated entries on 229130 -> 226020 and 230010 -> 229170
    reclassify_qbo_account(
        "229130 - Provision for Pension - MTL",
        "226020 - Pension Contribution Payable - MTL",
        company,
    )
    reclassify_qbo_account(
        "230010 - Corporate Income Tax Payable - MTL",
        "229170 - Provision for Income Tax - MTL",
        company,
    )

    # 2. Restore Contabo Services (SUP-2025-00019) Payment Reconciliation (FIFO)
    restore_contabo_reconciliation(company)

    frappe.db.commit()
    print("--- Reclassify Pension/Tax & Restore Contabo Patch Completed Successfully ---\n")


def reclassify_qbo_account(old_acc, new_acc, company):
    if not (frappe.db.exists("Account", old_acc) and frappe.db.exists("Account", new_acc)):
        print(f"  [SKIP] Missing account {old_acc} or {new_acc}")
        return

    frappe.db.sql("""
        UPDATE `tabJournal Entry Account` ja
        JOIN `tabJournal Entry` j ON ja.parent = j.name
        SET ja.account = %s
        WHERE ja.account = %s
          AND j.company = %s
          AND ja.cost_center LIKE 'QuickBooks%%'
    """, (new_acc, old_acc, company))

    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET account = %s
        WHERE account = %s
          AND company = %s
          AND cost_center LIKE 'QuickBooks%%'
    """, (new_acc, old_acc, company))

    frappe.db.sql("""
        UPDATE `tabPayment Ledger Entry`
        SET account = %s
        WHERE account = %s
          AND company = %s
          AND cost_center LIKE 'QuickBooks%%'
    """, (new_acc, old_acc, company))

    print(f"  [RECLASSIFIED] {old_acc} -> {new_acc} (QuickBooks entries)")


def restore_contabo_reconciliation(company):
    if not frappe.db.exists("Supplier", "SUP-2025-00019"):
        return

    frappe.db.sql("""
        UPDATE `tabPayment Ledger Entry`
        SET against_voucher_type = voucher_type,
            against_voucher_no = voucher_no
        WHERE party_type = 'Supplier'
          AND party = 'SUP-2025-00019'
          AND company = %s
          AND posting_date <= '2025-06-30'
          AND delinked = 0
          AND against_voucher_no != voucher_no
    """, (company,))

    frappe.db.sql("""
        UPDATE `tabJournal Entry Account` ja
        JOIN `tabJournal Entry` j ON ja.parent = j.name
        SET ja.reference_type = NULL,
            ja.reference_name = NULL
        WHERE ja.party_type = 'Supplier'
          AND ja.party = 'SUP-2025-00019'
          AND j.company = %s
          AND j.posting_date <= '2025-06-30'
          AND ja.reference_name IS NOT NULL
    """, (company,))

    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET against_voucher_type = NULL,
            against_voucher = NULL
        WHERE party_type = 'Supplier'
          AND party = 'SUP-2025-00019'
          AND company = %s
          AND posting_date <= '2025-06-30'
          AND is_cancelled = 0
          AND against_voucher IS NOT NULL
    """, (company,))

    print("  [CONTABO] Unreconciled QBO-era entries (<= 2025-06-30) for SUP-2025-00019.")
