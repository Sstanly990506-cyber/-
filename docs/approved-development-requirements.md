# Approved development requirements (implementation is staged)

These are development requirements, not permission to deploy or modify live data. Preserve existing records and behavior until an isolated acceptance test proves a change. Use synthetic data and mock external services.

| Scope | Requirement | Acceptance boundary |
| --- | --- | --- |
| 07, 10 | Role-based permissions and fresh verification for high-risk actions | Server enforcement, unauthorized and stale-session tests; role mapping and recovery reviewed |
| 18, 30, 37, 43, 44, 48, 50 | Preserve historical customer and order data, review uncertain matches, retain existing prices, audit state changes, reusable templates and warning-only exceptional quotes | No automatic historical rewrites; manual review of uncertain merges; test active and inactive customer behavior |
| 51, 53, 54 | Inventory movement history, item-specific unit conversion, low-stock reminders without automatic purchasing | Atomic history with stock changes; explicit movement types and conversion factors; no fabricated historical balances |
| 56, 58, 60, 61, 64 | Partial payments, refunds, reversal rather than deletion of confirmed entries, period close/reopen audit, anomaly warnings, statement version history | Ledger reconciliation and version checks; additive migration; no automatic legacy balance rewriting |
| 91, 92 | Trip history and extensible vehicle/site architecture | Preserve the current single-site workflow; avoid requiring new fields for existing orders |
| 27, 110, 111 | Preserve financial records according to applicable retention requirements; operation logs target at least one year; alert administrators on backup failure; daily 30, weekly 12, monthly 12 backup retention | Dry-run retention and isolated restore; deletion and external alerts require separate production approval |

Not authorized: changes to AI or external-service budgets/privacy settings (76, 77, 88); production changes, live migration, backup activation, secret rotation or deployment. No paid provider calls are implied by this document.

## First implementation increment

Inventory history uses existing audit records, written with the same version-guarded transaction as normal inventory saves, imports and deletes. This is a foundation, not the complete stock ledger: explicit receive/issue/count/reason workflows, unit conversion, read-only history view, immutable ledger permissions, legacy full-state writes and retention are still to be designed/tested. No historical movement is backfilled.

## Additional increments

- Customer deactivation: newly assigning an exact name that resolves only to inactive customers is rejected by the order API; a unique active match is guarded by its customer version during the transaction. Existing order/customer links are retained. Unmatched names and ambiguous active matches retain the legacy behavior; no historical remapping or full-state write policy is introduced.
- Backup retention: run `python tools/plan_backup_retention.py manifest.txt` against a complete filename inventory. The tool uses Taipei calendar days, Monday-based weeks and calendar months, retains the newest recognized backup even if outside every window, and preserves unknown or future names for manual review. It performs no I/O against backup storage and cannot delete anything. Filename presence is not proof of successful restore. Actual deletion and notification configuration remain unapproved.

- Fresh administrator confirmation: account creation, permission updates, finance-password changes, operational-data clearing and backup restoration require the currently signed-in administrator's password in the same request, using the shared login backoff. The UI uses a masked transient dialog; no password is stored. Read-only backup preview/download and ordinary settings edits keep their existing behavior. Other high-risk operations and a more granular permission matrix remain separate tasks.

- Inventory movement increment: explicit receive/issue/count/adjust operations require a reason and current item version. Conversion is item-specific, configured as units per base unit, never inferred. The history API is scoped to one item and inventory access; ordinary record APIs cannot overwrite/delete structured stock history. The inventory UI exposes a movement dialog, history and conversion settings. Low-stock crossings create an in-app notification in the same transaction, never external messages or purchases. Legacy whole-state imports, backup/restore and system-wide clearing remain separate privileged maintenance paths, so the audit store is not a tamper-proof ledger.

- Payment history foundation: the server records new cumulative changes and explicit partial payments/refunds atomically with receivables/payables in a private financeMovements entity. Ordinary record APIs cannot read or edit it; the finance-unlocked history route is scoped to one account record. Prior cumulative balances are not backfilled as historical payments. Payment history is retained even after a full refund, and direct deletion is blocked. Reports still use the existing cumulative balance and invoice-date attribution; a true cash-date ledger, specific-entry reversals, monthly closing and UI integration need further work. Legacy backups without the new category restore it as empty with the existing pre-restore recovery archive. No live data was migrated.

- Finance UI increment: finance-unlocked users can search saved receivables/payables (including settled records), record a partial payment/refund with a reason, and query paginated movement history. A successful or uncertain write disables further submission until the user queries the latest record. Overpayment is warning-only. A refund reduces the cumulative paid amount, not the original invoice amount; specific-entry reversal and period close are not implemented by this increment.

- Specific-entry correction: payments, refunds and settlement movements may be reversed once by adding a linked inverse movement, never deleting the original. A deterministic reversal ID and row-version guards enforce atomic single reversal. Legacy cumulative adjustments are not assumed to be individually identifiable cash transactions. Explicit receivable movements reject ambiguous duplicate receipt links under the same transaction lock. Reversal is an accounting correction, not a real bank transfer; monthly close and cash-date reports remain separate.
