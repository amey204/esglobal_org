# BOQ and margin flow

## Opportunity

1. Add service products on the opportunity's Service Required page.
2. Open **BOQ & Margin** and choose one of those services in **Profit calculator**.
3. Edit that service's component rows in the inline **Service item (BOQ)** table. No separate detail window is needed.
4. Component cost and markup changes recalculate the service cost, client rate, margin, and requirement rate automatically. The quotation created from the opportunity receives the BOQ snapshot.

## Quotation / sale order

1. Open the quotation's **BOQ & Margin** page. Its service pricing summary is display-only.
2. Choose a service in **Profit calculator**. Its BOQ components appear directly below the summary in an editable table.
3. Editing component quantity, cost, markup, or price recalculates the service's BOQ rate and margin and synchronizes the corresponding generated quotation line while the quotation is in **Quotation** or **Quotation Sent** state. For bundle presentation, the customer-facing bundle rate is recomputed from all BOQ service totals.
4. Set a target margin or client rate in the rate panel to update the draft quotation rate. The component breakdown remains internal and is not printed for the customer.
5. Product master prices and BOMs stay unchanged unless a Sales Manager explicitly uses **Save as Product Rate**.

The opportunity's **Quotation History** smart button counts and opens its linked draft, sent, confirmed, and cancelled quotations. Odoo normally moves a confirmed quotation out of the Quotations count and into the Orders button; this custom history keeps the original document visible from the opportunity after confirmation. The existing **Orders** button still shows confirmed order value. The link is the native `sale.order.opportunity_id`, set by the New Quotation action; no separate copy or inferred customer-name link is used. To test, create a quotation from an opportunity, save it, confirm it, return to the opportunity, and open **Quotation History**. The same document should remain visible, while **Orders** shows the confirmed amount. With multiple revisions, check that the history list includes both drafts and confirmed orders without an automatic Draft filter.

## Customer commercial offer in the portal

The customer-facing quotation preview uses the template selected on the quotation's **Company** under **Settings → Users & Companies → Companies → Commercial Offer**. Choose **Standard Odoo quotation**, **Manpower commercial proposal**, **Catering services proposal**, or **Air import logistics quotation**. The company form shows only the configuration fields for the selected custom template. The manpower profile is initially populated for **E S GLOBAL MANPOWER LLC**; the catering profile is initially populated for **EMIRATES CATERING SERVICES LLC**; the logistics profile is initially selected for **ES GLOBAL LOGISTICS LLC OPC**. The one-time seeds do not overwrite company edits on later upgrades. Other companies remain on the standard Odoo quotation until a template is selected and configured for them.

The portal offer reads quotation-specific data live: quotation number and date, customer/contact, service location, service or meal lines, quantities, units, rates, payment term, salesperson, taxes and totals; manpower-specific values are shown on the manpower template. It does not copy BOQ component lines or internal costs to the customer. Company introduction, reusable terms, validity, bank profile and signatory are company settings because they are not values owned by an individual quotation. The native Odoo online acceptance/signature controls remain available on the portal page.

The three custom proposal layouts already show their own customer-facing lines and totals, so the standard sale-order detail block is not shown again beneath them. The portal keeps a hidden `sales_order_table` element with the order ID and access token because Odoo's `sale_management` interaction reads those attributes during page setup. The table has no visible rows; customer acceptance and signature controls remain in the portal page.

The PDF created when a customer signs uses Odoo's normal `sale.action_report_saleorder` attachment flow. For a company using the Manpower, Catering or Air Import portal template, that PDF now renders the same company-specific proposal body as the portal, followed by any revision record and the customer's signature/name/date. It does not append Odoo's generic sale-order lines and totals a second time. Standard-template companies continue to use the native sale-order PDF. The Manpower rate table displays commercial rates and a separate totals block, keeping totals out of the overtime-rate column. Each report reads current quotation lines and company settings; the sample customer, amounts and bank values in the source documents are never embedded in the template.

The custom PDF uses a dedicated print body without the repeated standard Odoo report header. Portal layout and acceptance controls remain unchanged. Its print spacing is compact; the Manpower proposal starts with customer and rates, then places terms, payment information, credentials and acceptance on the following page. Blank lines in configurable company service and credential lists are collapsed for print only. The customer portal retains the company-entered spacing. A logo that cannot be resolved in the PDF is omitted from that print body; the company name remains prominent. The report uses the quotation's company template, so each configured company receives its own presentation.

For catering, use one quotation line per priced menu or meal (for example, breakfast, lunch, dinner, or an executive menu). Add quotation section headings such as **Staff Menu** or **Executive Menu** to group lines in the customer proposal. Put each customer’s agreed headcount/meal quantity, unit of measure, price, and any applicable packaging charge on that quotation. The Dabur and KRF example rates and customer details are intentionally not seeded into the company profile because they differ per customer. Include menu detail in product descriptions or quotation line descriptions; attach a customer-approved menu to the quotation when needed.

## Manual verification

On a non-production quotation, select an existing BOQ service and confirm its components appear inline. Change a component cost, markup, quantity, and price in turn; verify the service summary and the matching generated quotation line update without an Apply or Recalculate button. Check margin status, try a target margin and direct client rate, and confirm that a confirmed order is not changed by later BOQ edits. Verify the client quotation/portal output contains service lines only and no internal BOQ components. Repeat on an opportunity and confirm the resulting quotation receives its BOQ snapshot.

For portal-offer validation, prepare a manpower quotation under **E S GLOBAL MANPOWER LLC** and a catering quotation under **EMIRATES CATERING SERVICES LLC**. Verify each displays its selected company layout and live order values; edit a draft quantity, rate, tax, or payment term and preview again. Confirm no internal BOQ data appears and native Odoo acceptance/signature remains available. Preview a quotation for a company set to **Standard Odoo quotation** and confirm it uses the standard layout.

For signed-PDF validation, use a non-production quotation for each configured template company. Preview the portal, record the visible quotation number, customer, lines, rates, totals and terms, then accept and sign as the customer. Open the PDF attached to the sale-order chatter and compare those values with the portal proposal. Confirm the signature, signer name and date appear, and that no second generic sale-order table or internal BOQ lines appear. Repeat for a Standard-template company to confirm its native PDF remains. Also print an unsigned draft quotation: the same company proposal should appear without a signature. On any changed template, upgrade `custom_crm_sales` so its QWeb view is loaded before testing.

For layout review, download **Print → Quotation / Order** for a Manpower quotation and inspect every PDF page. Check that the company and quotation headings appear once, tables fit within the page, the rate summary is aligned, and no section heading or card border is stranded at a page break. Repeat the PDF render for Catering and Air Import companies. Existing chatter PDFs are historical attachments; only newly rendered reports and newly signed attachments use the updated layout.
# Company-specific portal quotation templates

The customer portal quotation layout is selected on **Settings → Users & Companies → Companies → Commercial Offer** using `Customer portal offer template`. The logistics company uses **Air import logistics quotation**. The `ES GLOBAL LOGISTICS LLC OPC` company is selected by the one-time seed method; all editable profile fields remain on the company record.

## Air import quotation data

The logistics portal layout follows the supplied AIR IMPORT quotation structure. It reads the quote number/date, customer, attention contact, email, phone, payment term, salesperson, product/service lines, unit prices, quantities, tax and totals from the selected `sale.order` and its `sale.order.line` records. The validity date is the native quotation validity field (`sale.order.validity_date`).

Shipment-specific values are entered on the quotation's **Shipment Details** page and stored on `sale.order`: enquiry reference, carrier, logistics service, commodity, transport and shipment mode, volume, shipment/chargeable weight, package count, origin and destination, exit/entry ports, estimated transit, collection/delivery and Incoterms. The page appears only when the quotation company uses the Air import template. Blank shipment values are omitted from the customer preview.

Reusable wording belongs to the company, not the customer quotation: configure the optional logistics introduction and terms/exclusions on the company's Commercial Offer page. Terms are rendered one line per clause. The implementation does not seed customer identity, shipment particulars, sample quotation amounts, or legal terms from the example PDF; a company administrator must enter approved reusable terms before sending live quotations.

## Manual logistics quotation check

1. Open **Settings → Users & Companies → Companies → ES GLOBAL LOGISTICS LLC OPC → Commercial Offer**. Confirm the template is **Air import logistics quotation** and review the optional introduction, terms, validity, payment and signatory configuration.
2. Create a sale quotation for that company and select the customer and contact. Add the actual logistics charges as ordinary sale order lines, with the correct product, quantity, UoM, unit price and tax.
3. Open **Shipment Details** and enter only the actual shipment's enquiry reference, carrier, commodity, route, ports, mode, weights, volume, packages, collection/delivery, transit and Incoterms. Set the quotation's native validity date on the usual quotation fields.
4. Save, then open the customer portal preview. Verify the company branding and quotation header, customer/contact values, line values and totals match the saved quotation; verify shipment fields match the shipment page and blank fields do not print.
5. Check that the terms shown are approved company wording and the customer can still use Odoo's normal quotation approval/signature controls. Confirm the portal does not expose internal BOQ cost or margin information.
6. Repeat with a company using **Standard Odoo quotation** and with the existing manpower and catering profiles to confirm their existing layouts remain selected and unchanged.

## Staging deployment after adding fields

The proposal templates add stored fields to `res.company` and `sale.order`. Deploying Python files alone loads those fields into Odoo's registry but does not create their database columns. If staging reports `UndefinedColumn: column res_company.esg_portal_offer_template does not exist`, open that staging build's Odoo.sh **Shell** after the code is present and run:

```sh
odoo-bin -u custom_crm_sales --stop-after-init
odoosh-restart http
```

Wait for the command to finish successfully, then reload the staging site and review `~/logs/odoo.log` for `Module custom_crm_sales loaded` and any subsequent `UndefinedColumn` errors. The portal quotation should then render against the updated schema. If a later error names a field from another custom addon, upgrade that owning addon separately; do not add database columns by hand. The module version and licence are intentionally unchanged, so this manual upgrade is required for staging deployments that have not already updated `custom_crm_sales`.


## Shipping PDA quotation and sale-order Pro Forma

**E S GLOBAL SHIPPING LLC** uses the **Shipping PDA and pro forma** company template. The quotation's portal preview, printed quotation, and newly generated signed chatter PDF use the PDA layout. **Print → Pro Forma Invoice** on the same sale order uses the separate shipping pro forma invoice layout. Other company templates retain their existing reports. Both shipping reports use `sale.order` and `sale.order.line`; they do not create an `account.move` or copy the sample PDF's amounts.

Configure the shipping company under **Settings → Users & Companies → Companies → Commercial Offer**. Select the shipping template and review the optional AED offer bank account, USD bank account, PDA remarks, and pro forma note. The one-time seed selects this template for the exact shipping company name and uses an existing AED or USD bank only when exactly one is available. Enter approved company terms and check each bank account and currency before sending a quotation. The report omits a bank block when no account is configured.

On the sale order, use **Shipping PDA Details** for vessel, attention, port/country, operation, duration, GT, NT, LOA, arrival/departure, pro forma date, and voyage-specific notes. Use ordinary order lines for actual charges, quantities, UoM, prices, taxes and section headings such as Marine, Cargo, Agency or Other. The PDF reads its totals and tax from these lines. The linked service job number prints only after a job exists. A blank field remains blank; no vessel, job, signature, TRN or bank number is invented.

The reports convert amounts into AED and optionally USD. The **AED per USD rate** on Shipping PDA Details can record a commercially agreed rate for this quotation; otherwise an applicable Odoo currency rate on the quotation date is used. Without a USD rate, the USD columns and rate line are omitted. If the quotation currency requires conversion to AED and no applicable rate exists, printing asks the user to configure a rate.

### Manual shipping check

1. Upgrade `custom_crm_sales` in the target database and restart its Odoo service to load the Python fields and QWeb templates. Check the upgrade log for view or schema errors.
2. Open **E S GLOBAL SHIPPING LLC → Commercial Offer**. Confirm **Shipping PDA and pro forma**, the actual AED/USD bank accounts, and approved optional wording. Confirm another company still has its own selected template.
3. Create a shipping sale quotation with a real customer. Set its currency, date, payment term and charge lines. Add section lines if the PDA needs grouped subtotals. Set actual tax on each taxable line. Enter the vessel and voyage facts in **Shipping PDA Details**. Set an agreed AED per USD rate or configure an Odoo rate valid on the quotation date.
4. Save and open the portal preview. Compare customer, vessel, port, each charge, quantity, AED amount, section subtotal, total PDA, exchange rate and bank details with the sale order. Confirm the normal customer acceptance controls remain available and no second generic sale order table appears.
5. Use **Print → Quotation / Order** and compare its PDA data with the preview. Then use **Print → Pro Forma Invoice** and compare its line tax, untaxed total, tax total, AED/USD total, TRN, and job reference with the saved order. Confirm missing optional details remain blank and the page does not claim a signature that is not recorded.
6. On a non-production quotation, accept and sign through the portal. Open the newly attached chatter PDF and confirm its PDA data and recorded signature match the portal. Previously attached PDFs are historical snapshots and are not rewritten.
7. Repeat a quotation print and Pro Forma print for a different company. Confirm the shipping layouts are not selected there. Check a shipping quotation without a USD rate: its AED amounts should remain accurate and its USD column should be absent.

### Retest on 2 November 2026

On a disposable copy of `esgl_29oct`, server-side tests rendered the shipping portal PDA, the quotation PDF, and the sale-order Pro Forma PDF with and without an agreed AED/USD rate. They checked section subtotals, sale-order tax and total reconciliation, vessel/port fields, configurable AED bank text, the signed-report block, and the native Pro Forma path for a manpower-company order. The PDF pages were visually inspected. The test also confirmed that a confirmed order with pending dynamic approval correctly blocks adding new delivery-related lines; grouped-charge editing was tested on a draft copy. The live `custom_crm_sales` upgrade completed after this retest. Browser acceptance/signing and delivery of a chatter attachment still require a manual portal session; the server-side signed report was rendered with test signature data only.
