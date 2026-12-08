# custom_crm_sales

CRM lead capture through to sales order for ES Global: service requirements,
BOQ costing, the deal rate panel, and the lead-to-opportunity-to-quotation
flow.

## What lives where

- `crm_lead.py` -- the opportunity: deal-level build-up, markup or target rate,
  client rate, margin policy band, quotation context.
- `service_requirements.py` -- scope items (`esg.crm.service.requirement`) and
  the product/service-type catalogue. `esg_margin_percent` is the uplift a user
  types, starting at 0; `esg_margin_on_price_percent` is derived and is what
  the policy and approval bands read. Do not confuse them: one is an input.
- `esg_boq_line.py` / `esg_boq_component_line.py` -- the costing lines behind a
  scope item, and the components behind those.
- `esg_quotation_boq_line.py` -- the same shape, snapshotted onto the order.
- `esg_service_bom_line.py` -- the product-level BOM and the build-up that
  gives a product its Sales Price.
- `crm_stage_flow.py` -- stage on conversion, and approval to reverse it.

## Pricing, as ES Global defined it

- With a BOQ: components -> overhead -> markup -> Sales Price, at PRODUCT level.
- Without a BOQ: base rate -> overhead -> markup -> Sales Price.
- On an opportunity LINE, Margin % is an additional uplift on the product
  price. 1,000 at 10% quotes at 1,100. It starts at 0.
- At DEAL level: the lines add up, then a cost build-up %, then markup or a
  target client rate. The build-up and markup are split across the lines so a
  line-by-line quotation sums to the same client rate.
- A service BOM is the cost of ONE unit, so the line quantity multiplies it.
- **A figure someone types outranks a derived one.** A rate typed on a line
  survives loading a BOM; loading a BOM shows what sits behind a rate, it does
  not reprice the line. `action_apply_components_to_rate` is the deliberate
  act. Five separate defects in Nov 2026 were all this rule being broken.
- A product with a BOM is priced from it, so saving a deal's breakdown back to
  a product sets the BOM, and the price follows. A deal cannot set a product's
  master price directly.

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
