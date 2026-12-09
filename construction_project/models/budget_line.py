from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ConstructionBudgetLine(models.Model):
    _name = "construction.budget.line"
    _description = "Construction Project Budget Line"
    _order = "project_id, sequence, id"
    _check_company_auto = True

    project_id = fields.Many2one(
        "construction.project", "Project", required=True, index=True, ondelete="cascade"
    )
    company_id = fields.Many2one(
        related="project_id.company_id", store=True, index=True
    )
    currency_id = fields.Many2one(related="project_id.currency_id", store=True)
    sequence = fields.Integer(default=10)
    category_id = fields.Many2one(
        "construction.cost.category",
        "Cost Category",
        required=True,
        check_company=True,
        domain="[('type', '!=', 'material'), ('company_id', '=', company_id)]",
        help="Material categories are not budgeted: materials become the actual cost of the "
        "construction work category when a work package consumes them.",
    )
    amount = fields.Monetary("Planned")
    actual = fields.Monetary("Actual", compute="_compute_actual", compute_sudo=True)
    remaining = fields.Monetary(
        "Remaining", compute="_compute_actual", compute_sudo=True
    )
    percent = fields.Float("Used (%)", compute="_compute_actual", compute_sudo=True)

    _sql_constraints = [
        (
            "project_category_uniq",
            "unique(project_id, category_id)",
            "This cost category is already in the project budget.",
        ),
    ]

    @api.depends("amount", "category_id", "project_id")
    def _compute_actual(self):
        cache = {}
        for line in self:
            project = line.project_id
            if project not in cache:
                cache[project] = project._actual_by_category() if project else {}
            actual = cache[project].get(line.category_id._origin, 0.0)
            line.actual = actual
            line.remaining = line.amount - actual
            line.percent = (actual / line.amount * 100.0) if line.amount else 0.0

    def action_open_direct_costs(self):
        self.ensure_one()
        return self.project_id.action_open_direct_costs(self.category_id)

    def action_open_package_costs(self):
        self.ensure_one()
        return self.project_id.action_open_package_costs(self.category_id)

    @api.constrains("category_id")
    def _check_category_type(self):
        for line in self:
            if line.category_id.type == "material":
                raise ValidationError(
                    self.env._(
                        "“%s” is a material category: do not put it in the budget. Materials are counted "
                        "in the construction work category.",
                        line.category_id.name,
                    )
                )
