import frappe


def execute():
    """
    Migration Patch: Reclassify Loan Payable to Loan from 3rd Party
    - Targets Journal Entries posted against '224040 - Loan Payable - MTL' dated after 4 February 2025.
    - Reclassifies them to '222010 - Loan from 3rd party - MTL'.
    - Sets party_type = 'Supplier' and party = 'SUP-2025-00192' (Loan from Omniretail).
    - Updates both tabJournal Entry Account and tabGL Entry.
    - Updates against_account/against on counter-rows in the same vouchers for full ledger consistency.
    - Fully idempotent: entries on or before 2025-02-04 remain untouched.
    """
    source_account = "224040 - Loan Payable - MTL"
    target_account = "222010 - Loan from 3rd party - MTL"
    party_type = "Supplier"
    party = "SUP-2025-00192"
    cutoff_date = "2025-02-04"

    print("\n--- Starting Loan Payable Reclassification Patch ---")

    # Safety checks
    if not frappe.db.exists("Account", target_account):
        frappe.throw(f"Target account '{target_account}' does not exist.")
    if not frappe.db.exists(party_type, party):
        frappe.throw(f"Target party '{party}' of type '{party_type}' does not exist.")

    # Find qualifying Journal Entry Account rows
    qualifying_entries = frappe.db.sql("""
        SELECT 
            jea.name as row_name,
            jea.parent as jv_name,
            je.posting_date,
            jea.debit_in_account_currency as debit,
            jea.credit_in_account_currency as credit
        FROM `tabJournal Entry Account` jea
        JOIN `tabJournal Entry` je ON je.name = jea.parent
        WHERE jea.account = %s
          AND je.posting_date > %s
          AND je.docstatus = 1
        ORDER BY je.posting_date ASC
    """, (source_account, cutoff_date), as_dict=True)

    if not qualifying_entries:
        print("No qualifying entries found to reclassify (already up-to-date or no records match).")
        print("--- Loan Payable Reclassification Patch Completed (No-op) ---\n")
        return

    print(f"Found {len(qualifying_entries)} qualifying entries to reclassify:")
    for entry in qualifying_entries:
        print(f"  - {entry.jv_name} ({entry.posting_date}): Dr={entry.debit}, Cr={entry.credit}")

    jv_names = tuple(set(e.jv_name for e in qualifying_entries))
    row_names = tuple(set(e.row_name for e in qualifying_entries))

    # 1. Update tabJournal Entry Account (target rows)
    frappe.db.sql("""
        UPDATE `tabJournal Entry Account`
        SET 
            account = %s,
            party_type = %s,
            party = %s
        WHERE name IN %s
    """, (target_account, party_type, party, row_names))

    # 2. Update against_account on counter rows of these vouchers
    frappe.db.sql("""
        UPDATE `tabJournal Entry Account`
        SET against_account = %s
        WHERE parent IN %s AND against_account = %s
    """, (target_account, jv_names, source_account))

    # 3. Update tabGL Entry (target rows)
    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET 
            account = %s,
            party_type = %s,
            party = %s
        WHERE voucher_type = 'Journal Entry'
          AND voucher_no IN %s
          AND account = %s
    """, (target_account, party_type, party, jv_names, source_account))

    # 4. Update against on counter GL entries of these vouchers
    frappe.db.sql("""
        UPDATE `tabGL Entry`
        SET against = %s
        WHERE voucher_type = 'Journal Entry'
          AND voucher_no IN %s
          AND against = %s
    """, (target_account, jv_names, source_account))

    frappe.db.commit()

    print(f"Successfully reclassified {len(row_names)} row(s) in {len(jv_names)} Journal Entries.")
    print(f"Successfully updated corresponding GL Entries and counter-ledger references.")
    print("--- Loan Payable Reclassification Patch Completed Successfully ---\n")
