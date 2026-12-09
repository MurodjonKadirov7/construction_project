from odoo import fields, models
from odoo.exceptions import UserError


class ConstructionPackageWizard(models.TransientModel):
    """New work package: the manager only types its name - the app creates the product and the MO."""

    _name = "construction.package.wizard"
    _description = "New Work Package"

    project_id = fields.Many2one(
        "construction.project", "Project", required=True, readonly=True
    )
    company_id = fields.Many2one(related="project_id.company_id")
    name = fields.Char(
        "Package Name",
        required=True,
        help="For example: Roof, Floor, Electrical, Facade",
    )
    category_id = fields.Many2one(
        "construction.cost.category",
        "Cost Category",
        required=True,
        domain="[('type', '=', 'construction'), ('company_id', '=', company_id)]",
        default=lambda self: self.env["construction.cost.category"].search(
            [("type", "=", "construction"), ("company_id", "=", self.env.company.id)],
            limit=1,
        ),
    )
    date_start = fields.Datetime("Start", default=fields.Datetime.now, required=True)

    def action_create(self):
        self.ensure_one()
        project = self.project_id
        project._check_open()
        project._ensure_locations()
        company = project.company_id
        picking_type = (
            self.env["stock.picking.type"]
            .sudo()
            .search(
                [("code", "=", "mrp_operation"), ("company_id", "=", company.id)],
                limit=1,
            )
        )
        if not picking_type:
            raise UserError(
                self.env._(
                    "The company has no manufacturing operation type (Manufacturing)."
                )
            )
        category = self.env.ref("construction_project.product_category_package")
        product = (
            self.env["product.product"]
            .sudo()
            .create(
                {
                    "name": f"{project.code or project.name} · {self.name}",
                    "type": "consu",
                    "is_storable": True,
                    "categ_id": category.id,
                    "sale_ok": False,
                    "purchase_ok": False,
                    "company_id": company.id,
                }
            )
        )
        production = self.env["mrp.production"].create(
            {
                "product_id": product.id,
                "product_qty": 1.0,
                "product_uom_id": product.uom_id.id,
                "picking_type_id": picking_type.id,
                "location_src_id": project.sudo().material_location_id.id,
                "location_dest_id": project.sudo().package_location_id.id,
                "date_start": self.date_start,
                "origin": project.name,
                "company_id": company.id,
                "construction_project_id": project.id,
                "construction_category_id": self.category_id.id,
            }
        )
        # Darhol tasdiqlanadi: xariddan qo'shilgan komponentlar avtomatik tasdiqlanib, band qilinadi
        production.action_confirm()
        project.sudo()._mark_started()
        return {
            "type": "ir.actions.act_window",
            "res_model": "mrp.production",
            "res_id": production.id,
            "view_mode": "form",
            "views": [(False, "form")],
        }
