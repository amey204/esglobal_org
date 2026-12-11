from . import res_company
from . import res_config_settings
from . import esg_service_bom_line
from . import esg_boq_line
from . import esg_vendor_rfq
from . import esg_vendor_price_pick
from . import esg_charge_basis
from . import esg_boq_governance
from . import esg_boq_approval
from . import esg_cost_nature
from . import esg_boq_sourcing
from . import esg_boq_component_line
from . import crm_manpower_requirement

from . import sale_order

from . import quotation_manpower
from . import esg_quotation_boq_line

from . import sale_revision

from . import sales_dashboard
from . import sale_portal_revision
from . import sale_order_lost

from . import crm_lead
from . import crm_stage_flow
# Superseded by the pricing rework, deliberately still imported. The deal-level
# build-up now happens on the service lines, so nothing new uses these five
# fields or their button -- but the view arch saved in the database still names
# them, and Odoo validates stored views against the models while the module
# upgrades. Dropping the import left the file on disk and the model unloaded,
# so every name in it became undefined: the upgrade failed, rolled back, and
# the new arch that would stop referencing them was never reached. Safe to
# delete, file and all, one version after a build has run with no stored view
# naming them.
from . import opportunity_buildup
from . import enquiry_prequote



from . import esg_service_line
from . import service_catalog

from . import service_requirements
from . import quotation_header
from . import approval_settings
from . import esg_standalone_service

from . import job_linkage

from . import esg_advance
from . import esg_lifecycle
from . import esg_intercompany

from . import artifact_layout

from . import esg_stage_automation

from . import esg_meal_type
from . import esg_catering

from . import esg_confirmation_gate

from . import esg_quote_readiness

from . import esg_catering_sign

from . import esg_quote_layout
from . import esg_quote_share
from . import esg_change_requests
from . import esg_approval_type
from . import esg_discount_band
from . import esg_signature_evidence
from . import esg_menu_proposal
from . import esg_menu_planner
from . import esg_menu_cycle_share
from . import esg_dish_custom
from . import esg_menu_rotation_cost
from . import esg_link_activity
from . import esg_menu_proposal_course
from . import esg_event_brief
from . import esg_menu_rotation
from . import esg_menu_slot
from . import esg_offer_format
from . import esg_offer_document
from . import esg_industry
from . import esg_lead_origin
from . import esg_vessel_lead
from . import esg_multi_service
from . import esg_product_margin
from . import esg_check_requirements
from . import esg_enquiry_checks
