from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    construction_project_id = fields.Many2one(
        "construction.project",
        "Construction Project",
        index="btree_not_null",
        tracking=True,
        check_company=True,
        domain="[('state', 'in', ('draft', 'progress')), ('company_id', '=', company_id)]",
        help="Goods are received into the project location; equipment and services are posted with "
        "the project analytic account; the amount shows in the project vendor ledger.",
    )
    construction_received_percent = fields.Float(
        "Received (%)",
        compute="_compute_construction_received_percent",
        help="Share of the order amount already received (goods and services).",
    )
    construction_currency_id = fields.Many2one(
        related="company_id.currency_id", string="Project Currency"
    )
    construction_paid_amount = fields.Monetary(
        "Paid",
        compute="_compute_construction_received_percent",
        currency_field="construction_currency_id",
        help="Project payments, in company currency.",
    )

    @api.depends(
        "order_line.construction_received_total",
        "order_line.construction_contract_total",
    )
    def _compute_construction_received_percent(self):
        paid = {}
        if self.ids:
            paid = dict(
                self.env["construction.vendor.ledger"]
                .sudo()
                ._read_group(
                    [("purchase_id", "in", self.ids), ("is_payment", "=", True)],
                    ["purchase_id"],
                    ["paid:sum"],
                )
            )
        for order in self:
            received = sum(order.order_line.mapped("construction_received_total"))
            contract = sum(order.order_line.mapped("construction_contract_total"))
            order.construction_received_percent = (
                received / contract * 100.0 if contract else 0.0
            )
            order.construction_paid_amount = paid.get(order._origin, 0.0)

    def action_construction_receive(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Receive: %s", self.name),
            "res_model": "construction.receive.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_project_id": self.construction_project_id.id,
                "default_purchase_id": self.id,
                "dialog_size": "extra-large",
            },
        }

    def _construction_receipt(self):
        self.ensure_one()
        return (
            bool(self.construction_project_id)
            and self.picking_type_id.code == "incoming"
        )

    def _get_destination_location(self):
        self.ensure_one()
        if self._construction_receipt():
            self.construction_project_id._ensure_locations()
            return self.construction_project_id.sudo().material_location_id.id
        return super()._get_destination_location()

    def _get_final_location_record(self):
        self.ensure_one()
        if self._construction_receipt():
            self.construction_project_id._ensure_locations()
            return self.construction_project_id.sudo().material_location_id
        return super()._get_final_location_record()

    def _construction_check_lines(self):
        """Rules of a project purchase, checked before the order is confirmed."""
        for order in self.filtered("construction_project_id"):
            project = order.construction_project_id
            if project.state not in ("draft", "progress"):
                raise UserError(
                    self.env._("Project “%s” is closed or cancelled.", project.name)
                )
            for line in order.order_line.filtered(
                lambda l: not l.display_type and l.product_id
            ):
                product = line.product_id
                package = line.construction_package_id
                if package:
                    if package.construction_project_id != project:
                        raise UserError(
                            self.env._(
                                "Work package “%(package)s” does not belong to project “%(project)s”.",
                                package=package.display_name,
                                project=project.name,
                            )
                        )
                    if package.state in ("done", "cancel"):
                        raise UserError(
                            self.env._(
                                "Work package “%s” is already closed.",
                                package.display_name,
                            )
                        )
                for share in line.construction_share_ids:
                    if share.package_id.state in ("done", "cancel"):
                        raise UserError(
                            self.env._(
                                "Work package “%s” is already closed.",
                                share.package_id.display_name,
                            )
                        )
                if product.is_storable:
                    if product.cost_method not in ("average", "fifo"):
                        raise UserError(
                            self.env._(
                                "“%(product)s” is a stored product, but its category (“%(category)s”) uses the "
                                "standard price. Move the product to the “Project Materials” category so that "
                                "project materials are valued at their purchase price.",
                                product=product.display_name,
                                category=product.categ_id.display_name,
                            )
                        )
                elif (
                    not line.construction_category_id
                    and line._construction_free_ratio() > 0
                ):
                    raise UserError(
                        self.env._(
                            "Choose a cost category for line “%s” (for example “Construction and Repair Work”, "
                            "equipment or advertising) or link it to a work package. A service that will be "
                            "given to packages later waits in this category.",
                            line.name,
                        )
                    )

    def _construction_set_analytic(self):
        """Non-stored lines (equipment, services) are posted with the project analytic account.
        Materials get no analytic: they become cost when a work package consumes them."""
        for order in self.filtered("construction_project_id"):
            distribution = order.construction_project_id._analytic_distribution()
            if not distribution:
                continue
            lines = order.order_line.filtered(
                lambda l: (
                    not l.display_type and l.product_id and not l.product_id.is_storable
                )
            )
            lines.analytic_distribution = distribution

    def button_confirm(self):
        self._construction_check_lines()
        self._construction_set_analytic()
        res = super().button_confirm()
        self.filtered(
            "construction_project_id"
        ).construction_project_id.sudo()._mark_started()
        return res

    def write(self, vals):
        res = super().write(vals)
        if "construction_project_id" in vals:
            self._construction_set_analytic()
        return res


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    construction_project_id = fields.Many2one(
        related="order_id.construction_project_id", store=True, index="btree_not_null"
    )
    construction_package_id = fields.Many2one(
        "mrp.production",
        "Work Package",
        index="btree_not_null",
        check_company=True,
        domain="[('construction_project_id', '=', construction_project_id), ('state', 'not in', ('done', 'cancel'))]",
        help="Bought for this work package: goods are added to its components when received, a service "
        "is added to its cost.",
    )
    construction_category_id = fields.Many2one(
        "construction.cost.category",
        "Cost Category",
        compute="_compute_construction_category_id",
        store=True,
        readonly=False,
        precompute=True,
        domain="[('type', 'in', ('construction', 'equipment', 'service'))]",
        help="For equipment and services not linked to a work package: the project budget category it "
        "goes to.",
    )
    construction_share_ids = fields.One2many(
        "construction.service.share",
        "line_id",
        "Split between Work Packages",
        copy=True,
        help="When one service belongs to several work packages: the share of each package in percent. "
        "The amount done goes to the packages' cost in these percentages.",
    )
    construction_is_storable = fields.Boolean(
        related="product_id.is_storable", string="Stored"
    )
    construction_free_percent = fields.Float(
        "Not Given to Packages (%)",
        compute="_compute_construction_free_percent",
        digits=(5, 2),
        help="Share not given to any work package yet: give it with “Add Service” on the package.",
    )
    construction_package_text = fields.Char(
        "Work Packages", compute="_compute_construction_package_text"
    )
    # Loyiha hisob-kitobi kompaniya valyutasida: buyurtma boshqa valyutada bo'lsa, buyurtma kursi bilan
    construction_currency_id = fields.Many2one(
        related="company_id.currency_id", string="Project Currency"
    )
    construction_contract_amount = fields.Monetary(
        "Contract (tax excl.)",
        compute="_compute_construction_received",
        store=True,
        currency_field="construction_currency_id",
        help="Line amount without taxes, in company currency.",
    )
    construction_contract_total = fields.Monetary(
        "Contract (tax incl.)",
        compute="_compute_construction_received",
        store=True,
        currency_field="construction_currency_id",
        help="Line amount with taxes, in company currency.",
    )
    construction_received_amount = fields.Monetary(
        "Received (tax excl.)",
        compute="_compute_construction_received",
        store=True,
        currency_field="construction_currency_id",
        help="Value of the received quantity without taxes, in company currency: project cost.",
    )
    construction_received_total = fields.Monetary(
        "Received (tax incl.)",
        compute="_compute_construction_received",
        store=True,
        currency_field="construction_currency_id",
        help="Value of the received quantity with taxes, in company currency: vendor ledger.",
    )

    @api.depends("product_id", "order_id.construction_project_id")
    def _compute_construction_category_id(self):
        for line in self:
            project = line.order_id.construction_project_id
            if not project or not line.product_id or line.product_id.is_storable:
                line.construction_category_id = (
                    line.construction_category_id if project else False
                )
                continue
            category = line.product_id.product_tmpl_id.with_company(
                line.company_id
            ).construction_category_id
            line.construction_category_id = category or line.construction_category_id

    @api.depends(
        "qty_received",
        "product_qty",
        "price_subtotal",
        "price_total",
        "order_id.currency_rate",
    )
    def _compute_construction_received(self):
        for line in self:
            company_currency = (
                line.company_id.currency_id or self.env.company.currency_id
            )
            rate = line.order_id.currency_rate or 1.0
            subtotal = line.price_subtotal / rate
            total = line.price_total / rate
            ratio = line.qty_received / line.product_qty if line.product_qty else 0.0
            line.construction_contract_amount = company_currency.round(subtotal)
            line.construction_contract_total = company_currency.round(total)
            line.construction_received_amount = company_currency.round(subtotal * ratio)
            line.construction_received_total = company_currency.round(total * ratio)

    @api.depends(
        "construction_package_id",
        "construction_share_ids.package_id",
        "construction_share_ids.percent",
    )
    def _compute_construction_package_text(self):
        for line in self:
            if line.construction_share_ids:
                parts = [
                    f"{share.package_id.product_id.name or share.package_id.name} {share.percent:g}%"
                    for share in line.construction_share_ids
                ]
                free = line._construction_free_ratio() * 100.0
                if free > 0.005:
                    parts.append(self.env._("not given %s%%", f"{free:g}"))
                line.construction_package_text = ", ".join(parts)
            else:
                package = line.construction_package_id
                line.construction_package_text = (
                    package.product_id.name or package.name or False
                )

    @api.onchange("construction_share_ids")
    def _onchange_construction_share_ids(self):
        if self.construction_share_ids:
            self.construction_package_id = False

    @api.constrains("construction_package_id", "construction_share_ids", "product_id")
    def _check_construction_shares(self):
        for line in self.filtered("construction_share_ids"):
            if line.construction_package_id:
                raise ValidationError(
                    self.env._(
                        "“%s”: a line is linked either to one work package or split between several packages "
                        "by percentage, not both.",
                        line.name,
                    )
                )
            if line.product_id.is_storable:
                raise ValidationError(
                    self.env._(
                        "“%s” is a stored material: it is not split between packages by percentage - a package "
                        "takes the quantity it needs from the location (“Add Material”).",
                        line.product_id.display_name,
                    )
                )
            total = sum(line.construction_share_ids.mapped("percent"))
            if float_compare(total, 100.0, precision_digits=2) > 0:
                raise ValidationError(
                    self.env._(
                        "“%(line)s”: the package shares must not exceed 100%% in total (now %(total)s%%).",
                        line=line.name,
                        total=f"{total:g}",
                    )
                )

    def _construction_free_ratio(self):
        """Share of the line (0..1) not given to any work package yet: it waits in the cost category."""
        self.ensure_one()
        if self.construction_package_id:
            return 0.0
        return max(
            1.0 - sum(self.construction_share_ids.mapped("percent")) / 100.0, 0.0
        )

    @api.depends("construction_package_id", "construction_share_ids.percent")
    def _compute_construction_free_percent(self):
        for line in self:
            line.construction_free_percent = line._construction_free_ratio() * 100.0

    def _construction_package_shares(self):
        """Return ``[(work package, share 0..1)]``: which packages the line belongs to, and how much."""
        self.ensure_one()
        if self.construction_share_ids:
            return [
                (share.package_id, share.percent / 100.0)
                for share in self.construction_share_ids
            ]
        if self.construction_package_id:
            return [(self.construction_package_id, 1.0)]
        return []

    def action_construction_split(self):
        """Window to split a service between several work packages by percentage."""
        self.ensure_one()
        if not self.order_id.construction_project_id:
            raise UserError(self.env._("Choose the project on the order first."))
        if self.product_id.is_storable:
            raise UserError(
                self.env._(
                    "Stored materials are not split between packages by percentage."
                )
            )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._(
                "Split between Packages: %s", self.product_id.display_name
            ),
            "res_model": "purchase.order.line",
            "res_id": self.id,
            "view_mode": "form",
            "views": [
                (
                    self.env.ref(
                        "construction_project.purchase_order_line_form_construction_split"
                    ).id,
                    "form",
                )
            ],
            "target": "new",
        }

    def action_construction_open_order(self):
        self.ensure_one()
        return self.order_id.get_record_default_action()
