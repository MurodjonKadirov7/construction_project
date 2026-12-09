from markupsafe import Markup
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression
from odoo.tools import format_amount

COST_FIELDS = (
    "construction_material_cost",
    "construction_material_used",
    "construction_material_pending",
    "construction_service_cost",
    "construction_service_pending",
    "construction_total_cost",
    "construction_expected_cost",
)


class MrpProduction(models.Model):
    """Work package: one part of the build (roof, floor, electrical) is one manufacturing order.

    Cost = materials consumed (from the project location) + services linked to the package. The
    services are added to the finished package value through “Extra Unit Cost” when the MO is done.
    """

    _inherit = "mrp.production"

    construction_project_id = fields.Many2one(
        "construction.project",
        "Construction Project",
        index="btree_not_null",
        tracking=True,
        check_company=True,
        readonly=True,
    )
    construction_category_id = fields.Many2one(
        "construction.cost.category",
        "Cost Category",
        check_company=True,
        domain="[('type', '=', 'construction')]",
        help="The package cost goes to this cost category of the project budget.",
    )
    construction_purchase_line_ids = fields.One2many(
        "purchase.order.line",
        "construction_package_id",
        "Purchases Linked to the Package",
    )
    construction_share_ids = fields.One2many(
        "construction.service.share", "package_id", "Services Split by Percentage"
    )
    construction_currency_id = fields.Many2one(
        related="company_id.currency_id", string="Project Currency"
    )
    construction_material_cost = fields.Monetary(
        "Materials",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="Finished package: the actual value consumed. Package in progress: an estimate at the "
        "current cost.",
    )
    construction_material_used = fields.Monetary(
        "Materials: Consumed",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="Value of the materials actually consumed by the package.",
    )
    construction_material_pending = fields.Monetary(
        "Materials: Waiting",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="Materials in the package components that are not consumed yet (at the current cost).",
    )
    construction_service_cost = fields.Monetary(
        "Services: Done",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="The done part of the services linked to (or split to) the package, without taxes.",
    )
    construction_service_pending = fields.Monetary(
        "Services: Left to Do",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="Contracted but not yet done (not received) services, without taxes.",
    )
    construction_total_cost = fields.Monetary(
        "Package Cost",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="Spent so far: consumed materials (in progress: estimate of the components) and services done.",
    )
    construction_expected_cost = fields.Monetary(
        "Expected Total",
        currency_field="construction_currency_id",
        compute="_compute_construction_costs",
        help="About what the package will cost when finished: consumed and waiting materials + "
        "services done and left to do.",
    )
    construction_service_at_done = fields.Monetary(
        "Services Included when Finished",
        currency_field="construction_currency_id",
        readonly=True,
        copy=False,
        help="Services added to the finished package value when it was finished. Services received "
        "later are added to the package cost separately.",
    )

    @api.depends("name", "product_id", "construction_project_id")
    def _compute_display_name(self):
        """Work packages show the package name before the MO reference."""
        super()._compute_display_name()
        for production in self.filtered(lambda p: p.construction_project_id and p.product_id):
            production.display_name = f"{production.product_id.name} ({production.name})"

    def _search_display_name(self, operator, value):
        """Find a work package by its name too (e.g. "Roof"), not only by the MO reference."""
        # 18: domen ro'yxat ko'rinishida (odoo/models.py:1810, osv/expression.py:148)
        domain = super()._search_display_name(operator, value)
        if (
            operator in expression.NEGATIVE_TERM_OPERATORS
            or not isinstance(value, str)
            or not value
        ):
            return domain
        package = [
            ("construction_project_id", "!=", False),
            ("product_id.name", operator, value),
        ]
        return expression.OR([domain, package])

    def _construction_service_lines(self):
        """Confirmed non-stored purchase lines fully linked to the package."""
        self.ensure_one()
        return self.sudo().construction_purchase_line_ids.filtered(
            lambda l: (
                l.order_id.state in ("purchase", "done")
                and not l.display_type
                and l.product_id
                and not l.product_id.is_storable
            )
        )

    def _construction_service_shares(self):
        """Return ``[(purchase line, share 0..1)]``: fully linked and percentage-split services."""
        self.ensure_one()
        shares = [(line, 1.0) for line in self._construction_service_lines()]
        for share in self.sudo().construction_share_ids:
            line = share.line_id
            if line.order_id.state in ("purchase", "done") and not line.display_type:
                shares.append((line, share.percent / 100.0))
        return shares

    def _construction_service_amounts(self):
        """Return ``(done, contract)``, without taxes."""
        self.ensure_one()
        done = contract = 0.0
        for line, ratio in self._construction_service_shares():
            done += line.construction_received_amount * ratio
            contract += line.construction_contract_amount * ratio
        return done, contract

    @api.depends(
        "state",
        "move_raw_ids.stock_valuation_layer_ids.value",
        "move_raw_ids.state",
        "move_finished_ids.stock_valuation_layer_ids.value",
        "construction_purchase_line_ids.construction_received_amount",
        "construction_share_ids.percent",
        "construction_share_ids.line_id.construction_received_amount",
    )
    def _compute_construction_costs(self):
        for production in self:
            if not production.construction_project_id:
                production.update(dict.fromkeys(COST_FIELDS, 0.0))
                continue
            service, contract = production._construction_service_amounts()
            raw_moves = production.sudo().move_raw_ids.filtered(
                lambda m: m.state != "cancel"
            )
            done_moves = raw_moves.filtered(lambda m: m.state == "done")
            # 18 da chiqim qatlamlari manfiy - core kabi (mrp_account/models/mrp_production.py:54)
            used = -sum(done_moves.stock_valuation_layer_ids.mapped("value"))
            pending = sum(
                # mahsulot birligidagi miqdor x qism kompaniyasidagi tannarx
                m.product_qty
                * m.product_id.with_company(production.company_id).standard_price
                for m in raw_moves - done_moves
            )
            if production.state == "done":
                material = used
                finished = production.sudo().move_finished_ids.filtered(
                    lambda m: (
                        m.state == "done" and m.product_id == production.product_id
                    )
                )
                # Paket yopilgandan keyin qabul qilingan xizmatlar ham shu paket tannarxi
                late = service - production.construction_service_at_done
                total = (
                    (sum(finished.stock_valuation_layer_ids.mapped("value")) + late)
                    if finished
                    else material + service
                )
            else:
                material = used + pending
                total = material + service
            production.construction_material_cost = material
            production.construction_material_used = used
            production.construction_material_pending = pending
            production.construction_service_cost = service
            production.construction_service_pending = max(contract - service, 0.0)
            production.construction_total_cost = total
            production.construction_expected_cost = (
                used + pending + max(contract, service)
            )

    def button_mark_done(self):
        for production in self.filtered("construction_project_id"):
            location = production.construction_project_id.sudo().material_location_id
            if production.location_src_id != location:
                raise UserError(
                    self.env._(
                        "The components of “%(package)s” must be taken from the project location (%(location)s).",
                        package=production.display_name,
                        location=location.display_name,
                    )
                )
            service = production._construction_service_amounts()[0]
            quantity = production.qty_producing or production.product_qty or 1.0
            production.sudo().write(
                {
                    "extra_cost": service / quantity,
                    "construction_service_at_done": service,
                }
            )
        res = super().button_mark_done()
        for production in self.filtered(
            lambda p: p.construction_project_id and p.state == "done"
        ):
            currency = production.construction_currency_id
            production.message_post(
                body=Markup(
                    self.env._(
                        "Work package finished. Cost: <b>%(total)s</b> (materials %(materials)s, services %(services)s)."
                    )
                )
                % {
                    "total": format_amount(
                        self.env, production.construction_total_cost, currency
                    ),
                    "materials": format_amount(
                        self.env, production.construction_material_cost, currency
                    ),
                    "services": format_amount(
                        self.env, production.construction_service_cost, currency
                    ),
                }
            )
        return res

    def _construction_wizard(self, model, name):
        self.ensure_one()
        if self.state in ("done", "cancel"):
            raise UserError(self.env._("The work package is already closed."))
        return {
            "type": "ir.actions.act_window",
            "name": f"{name}: {self.product_id.display_name}",
            "res_model": model,
            "view_mode": "form",
            "target": "new",
            "context": {"default_production_id": self.id, "dialog_size": "extra-large"},
        }

    def action_construction_add_material(self):
        return self._construction_wizard(
            "construction.package.material.wizard", self.env._("Add Material")
        )

    def action_construction_add_service(self):
        return self._construction_wizard(
            "construction.package.service.wizard", self.env._("Add Service")
        )

    def action_construction_finish(self):
        return self._construction_wizard(
            "construction.package.finish.wizard", self.env._("Finish")
        )

    def action_open_construction_project(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "construction.project",
            "res_id": self.construction_project_id.id,
            "view_mode": "form",
            "views": [(False, "form")],
        }
