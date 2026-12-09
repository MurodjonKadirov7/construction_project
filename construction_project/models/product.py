from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    construction_category_id = fields.Many2one(
        "construction.cost.category",
        "Construction Cost Category",
        company_dependent=True,
        domain="[('type', 'in', ('construction', 'equipment', 'service'))]",
        help="Cost category set automatically on project purchase lines of this product (equipment "
        "and services). Not needed for stored materials.",
    )
