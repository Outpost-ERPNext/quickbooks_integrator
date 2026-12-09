import frappe


def execute():
    """
    Migration Patch: Deduplicate Supplier Bill Payment Ledger Entries (All 175 Suppliers / 1,039 JVs)
    - bill_sync.py previously deleted tabJournal Entry Account and tabGL Entry via raw SQL
      without deleting tabPayment Ledger Entry before calling je.make_gl_entries(), creating
      2x-3x duplicate active PLE rows across 1,039 QB Bills JVs (175 suppliers).
    - This patch safely removes only the duplicate active PLE rows while preserving 1x PLE
      per Supplier Journal Entry Account row (matching tabGL Entry).
    - Zero impact on tabGL Entry, P&L, Balance Sheet, or native Movam operational entries.
    - Fully idempotent.
    """
    print("\n--- Starting Deduplicate Supplier Bill PLEs Migration Patch ---")

    dups = frappe.db.sql("""
        SELECT p.voucher_no,
               COUNT(DISTINCT p.name) as ple_cnt,
               (SELECT COUNT(*) FROM `tabJournal Entry Account` ja
                WHERE ja.parent = p.voucher_no AND ja.party_type = 'Supplier') as jea_cnt
        FROM `tabPayment Ledger Entry` p
        JOIN `tabJournal Entry` j ON j.name = p.voucher_no
        WHERE p.voucher_type = 'Journal Entry'
          AND p.party_type = 'Supplier'
          AND p.delinked = 0
          AND j._user_tags LIKE '%%QB Bills%%'
        GROUP BY p.voucher_no
        HAVING ple_cnt > 1 AND jea_cnt = 1
    """, as_dict=True)

    deleted_rows = 0
    fixed_jvs = 0

    for d in dups:
        # Keep the newest PLE (created by the final re-sync), delete all older duplicates
        # (only where against_voucher_no == voucher_no to never touch reconciled rows)
        ples = frappe.db.sql("""
            SELECT name, against_voucher_no
            FROM `tabPayment Ledger Entry`
            WHERE voucher_type = 'Journal Entry'
              AND voucher_no = %s
              AND party_type = 'Supplier'
              AND delinked = 0
            ORDER BY creation DESC, name DESC
        """, (d.voucher_no,), as_dict=True)

        if len(ples) <= 1:
            continue

        # Prefer keeping a row that is already linked if any, otherwise keep the newest
        keep = next((p.name for p in ples if p.against_voucher_no != d.voucher_no), ples[0].name)
        to_delete = [p.name for p in ples if p.name != keep and p.against_voucher_no == d.voucher_no]

        if to_delete:
            frappe.db.sql("""
                DELETE FROM `tabPayment Ledger Entry`
                WHERE name IN %(names)s
            """, {"names": tuple(to_delete)})
            deleted_rows += len(to_delete)
            fixed_jvs += 1

    frappe.db.commit()
    print(f"  [FIXED] Deduplicated {fixed_jvs} QB Bills JVs; deleted {deleted_rows} duplicate PLE rows.")
    print("--- Deduplicate Supplier Bill PLEs Migration Patch Completed Successfully ---\n")
