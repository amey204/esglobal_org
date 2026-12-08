# esglobal_ecs_delivery

Delivery planning and proof of delivery for the catering company (Emirates
Catering Services). Company-specific by design: nothing happens unless the
company has **Delivery Planning & Proof of Delivery** ticked (Company form >
Delivery Planning tab) and the order is a catering order (`esg_cat_mode`).

## Flow

1. Order confirmed -> `ecs.delivery.baseline` per delivery point and meal
   (from the order's Delivery Points, else the quoted headcount) -> rolling
   `ecs.mandate` lines for the planning horizon. Events get one mandate on the
   event date.
2. Clients change next-day quantities at `/my/ecs/orders/<id>/mandates` (sale
   order access token) until the cut-off. The hourly cron confirms the rest at
   the baseline and rolls the horizon.
3. `ecs.production.plan` (one per company per day) adds up mandates, applies
   the allowance, computes pans from dish standards, explodes the dish
   product's BoM into raw materials, creates MOs and RFQs. Orders whose advance
   is not confirmed (`esg_advance_blocked`) are held out.
4. `ecs.delivery.note` per mandate: pack / dispatch / arrive time-stamps,
   dispatch and arrival temperatures, rejection with reason, signature.
   Supervisor countersignature sends the client a confirm-or-dispute link.
5. `ecs.delivery.adjustment` changes the bill only when approved.
6. `ecs.billing.sheet`: signed deliveries + approved adjustments + minimum
   headcount top-up, signed in the portal, invoiced against the order lines
   (`sale_line_ids`), so the order's invoiced quantities stay right.

## Rules

* Billable = delivered on signed notes + approved adjustments. A rejection on
  a note is an adjustment (negative), so it is never subtracted twice.
* Keep obsolete fields one release before deleting them (see esglobal_kyc
  TECKZILLA.md for why).
