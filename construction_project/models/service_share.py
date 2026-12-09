from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ConstructionServiceShare(models.Model):
    """One service (or equipment) split between several work packages by percentage.

    For example, one contractor did both the roof and the floor: roof 60%, floor 40%. The amount done
    goes to the packages' cost in these percentages. The total must not exceed 100.
    """

    _name = "construction.service.share"
    _description = "Service Share of a Work Package"
    _order = "line_id, percent desc, id"

    line_id = fields.Many2one(
        "purchase.order.line",
        "Purchase Line",
        required=True,
        ondelete="cascade",
        index=True,
    )
    project_id = fields.Many2one(
        related="line_id.order_id.construction_project_id", string="Project"
    )
    company_id = fields.Many2one(
        related="line_id.company_id", string="Company", store=True
    )
    package_id = fields.Many2one(
        "mrp.production",
        "Work Package",
        required=True,
        index=True,
        ondelete="restrict",
        domain="[('construction_project_id', '=', project_id), ('state', '!=', 'cancel')]",
    )
    percent = fields.Float("Share (%)", digits=(5, 2), required=True, default=100.0)
    partner_id = fields.Many2one(related="line_id.order_id.partner_id", string="Vendor")
    product_id = fields.Many2one(related="line_id.product_id", string="Service")
    currency_id = fields.Many2one(related="line_id.construction_currency_id")
    contract_amount = fields.Monetary(
        "Contract",
        compute="_compute_amounts",
        help="This package's share, without taxes.",
    )
    done_amount = fields.Monetary("Done", compute="_compute_amounts")
    remaining_amount = fields.Monetary("Left to Do", compute="_compute_amounts")

    @api.depends(
        "percent",
        "line_id.construction_contract_amount",
        "line_id.construction_received_amount",
    )
    def _compute_amounts(self):
        for share in self:
            ratio = share.percent / 100.0
            share.contract_amount = share.line_id.construction_contract_amount * ratio
            share.done_amount = share.line_id.construction_received_amount * ratio
            share.remaining_amount = share.contract_amount - share.done_amount

    def action_open_order(self):
        self.ensure_one()
        return self.line_id.order_id.get_formview_action()

    _sql_constraints = [
        (
            "percent_range",
            "CHECK(percent > 0 AND percent <= 100)",
            "A share must be greater than 0 and at most 100.",
        ),
        (
            "unique_package",
            "UNIQUE(line_id, package_id)",
            "A work package appears only once on a line.",
        ),
    ]

    @api.constrains("package_id", "line_id")
    def _check_package_project(self):
        for share in self:
            project = share.line_id.order_id.construction_project_id
            if share.package_id.construction_project_id != project:
                raise ValidationError(
                    self.env._(
                        "Work package “%(package)s” does not belong to project “%(project)s”.",
                        package=share.package_id.display_name,
                        project=project.name or "-",
                    )
                )
