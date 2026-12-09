from odoo import api, fields, models


class AccountPayment(models.Model):
    """Project tag on bank and cash payments. It can be changed after posting (the change is
    tracked in the chatter) and does not affect the journal entry."""

    _inherit = "account.payment"

    construction_project_id = fields.Many2one(
        "construction.project",
        "Construction Project",
        index="btree_not_null",
        tracking=True,
        check_company=True,
        domain="[('state', 'in', ('draft', 'progress')), ('company_id', '=', company_id)]",
        help="The project this payment is for. It can be changed after posting.",
    )
    construction_purchase_id = fields.Many2one(
        "purchase.order",
        "Project Purchase",
        index="btree_not_null",
        tracking=True,
        check_company=True,
        domain="[('construction_project_id', '=', construction_project_id), ('partner_id', '=', partner_id), "
        "('state', 'in', ('purchase', 'done'))]",
        help="Optional: the project purchase order this payment (or advance) is for.",
    )

    @api.onchange("construction_project_id", "partner_id")
    def _onchange_construction_purchase(self):
        order = self.construction_purchase_id
        if order and (
            order.construction_project_id != self.construction_project_id
            or order.partner_id != self.partner_id
        ):
            self.construction_purchase_id = False
