# dynamic_approval_workflow

Multi-level approval workflows across sales, purchase, accounting, inventory
and more.

## ES Global's configuration

Approvals on `sale.order` are keyed on `esg_trigger_basis: amount_band` with
`esg_amount_field: amount_untaxed`, and split by whether the deal is below its
minimum margin (`esg_require_below_margin` / `esg_below_margin_min`).

The bands, for ESGL (company id 4):

| Value | Margin OK | Below minimum |
|---|---|---|
| 0-100k | Keith Dias | Roy, then Keith |
| 100k-500k | Keith, then Roy | Roy, Keith, Roy |
| 500k+ | Roy, then Sumanth | Roy, Roy, Sumanth |

A margin floor of 100% is unreachable -- margin is measured on the selling
price -- so it flags every deal below minimum and routes all of them through
the below-margin chain. The manpower service type carried exactly that until
Nov 2026. If every deal suddenly needs approval, check the floor first.

`dyn_approval_state`: draft / pending / changes_required / approved / rejected.

## Rules that cost a day to learn

### Never remove a name a saved view still uses

A view's arch lives in the database, not only in the XML. It is replaced when
the module's data files load -- which happens at the END of an upgrade. Odoo
validates stored views against the models EARLY in that upgrade. So if you
delete a field, a button method, or a model while the saved arch still names
it:

  1. validation fails, because the name does not resolve
  2. the upgrade fails and rolls back
  3. the new arch -- the one that would stop referencing it -- never loads
  4. the module stays on the previous version, and step 1 repeats forever

It cannot recover on its own. On 5 Nov 2026 this locked Staging at
19.0.1.127.0 while builds carried 139, for several hours, through three
separate names: `esg_extra_cost`, `esg_boq_rate_matches_lines` with its button
`action_esg_apply_markup_to_lines`, and the whole `opportunity_buildup` model,
whose import had been dropped while the file stayed on disk.

**So: when a field, button or model becomes obsolete, keep it for one release.**
Leave it defined and unused, with a comment saying why and when it can go.
`crm_lead.py` has examples (`esg_boq_add_product_id`, `esg_boq_rate_matches_lines`).
Delete it only after a build has run against the new arch.

Removing a model file is the same trap wearing a disguise: dropping its line
from `models/__init__.py` leaves every name in it undefined, with no error at
import time to warn you.

### Read `installed_version`, not the build badge

odoo.sh reports an upgrade failure as **"At least one test failed when loading
the modules"**. That sentence is not reliable -- it appears when no test ever
ran. The real signal is the module's installed version on the build:

    https://<build-url>/web/dataset/call_kw   ->  ir.module.module
    search_read [('name','=','custom_crm_sales')] ['installed_version','state']

If it is lower than the manifest version in the branch, the UPGRADE failed and
tests are irrelevant. Check this FIRST on any failed staging build. Hours went
into fixing tests that were never running.

### A failed staging build's log cannot be read

odoo.sh mints log tokens only for a branch's CURRENT build, and a failed build
never becomes current. The LOGS tab keeps showing the last good build. There is
no per-build log link. So:

  - dev branches keep their failed builds, so their logs ARE readable
  - for Staging, use `installed_version` above, or the Odoo error view on the
    build instance, which stays up and serving even when the build is marked
    failed

### Staging runs against real data; dev branches run against demo data

A staging build upgrades a copy of production. A development branch builds a
fresh database with demo data. Tests that assert figures they do not create --
a service type's margin floor, a company's overhead default, which service
types exist -- pass on one and fail on the other while the code is correct.
Tests should create everything they assert on, or derive the expectation from
the record in front of them. `tests/common.py` in custom_crm_sales has
`EsgSeededDataCase` for the ones that genuinely need the seeded catalogue.

### Never press Rebuild on a staging branch

It drops the database and restores it from production, destroying the
configuration on it. Pushing already triggers an upgrade build, which keeps the
data. There is no case where Rebuild is the thing you want here.

### One push at a time

odoo.sh drops a build when another operation is already running
("Operation ignored. Another operation is in progress."). A dropped build looks
exactly like a failed one in the UI. Push, then wait for the result -- roughly
8 minutes -- before pushing again. A build that passed was lost this way.

### A stored computed field is not recomputed when its compute changes

Only a dependency change triggers recompute. If the meaning of a stored field
changes, write a migration under `migrations/<version>/`. Otherwise every
existing row keeps the old value. `migrations/19.0.1.126.0/` is an example: a
margin that had been computed from cost became a figure people type, and every
existing row still held the computed one.

### Stored and non-stored fields cannot share a compute method

Odoo refuses the registry when one method writes both: reading the non-stored
one would recompute and write the stored ones. Split them. See
`_compute_esg_boq_counts` and `_compute_esg_boq_rollup` in
`service_requirements.py`.

### Branch and commit conventions

Work goes straight to `Staging`; no feature branches or pull requests unless
asked. Bump `version` in `__manifest__.py` on every push, or odoo.sh will not
upgrade the module.
