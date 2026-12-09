from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero

# Miqdorlarni solishtirish aniqligi
QTY_DIGITS = 3
# Tasdiqlangan xarid buyurtmalari holatlari ('done' 19 da yo'q, 18 bilan bir xil kod uchun qoldirilgan)
PO_CONFIRMED = ("purchase", "done")


class ConstructionProject(models.Model):
    _name = "construction.project"
    _description = "Construction Project"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_start desc, id desc"
    _check_company_auto = True

    name = fields.Char("Project", required=True, tracking=True)
    code = fields.Char("Short Code", help="For example: CHL-01")
    company_id = fields.Many2one(
        "res.company",
        "Company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        related="company_id.currency_id", store=True, string="Currency"
    )
    user_id = fields.Many2one(
        "res.users",
        "Project Manager",
        default=lambda self: self.env.user,
        domain=[("share", "=", False)],
        tracking=True,
    )
    address = fields.Char("Site / Address")
    date_start = fields.Date(
        "Start Date", default=fields.Date.context_today, tracking=True
    )
    date_end = fields.Date("Planned End Date", tracking=True)
    date_closed = fields.Date("Closed On", readonly=True, copy=False)
    state = fields.Selection(
        [
            ("draft", "Planned"),
            ("progress", "In Progress"),
            ("done", "Closed"),
            ("cancel", "Cancelled"),
        ],
        "Status",
        required=True,
        default="draft",
        copy=False,
        tracking=True,
    )
    color = fields.Integer()
    note = fields.Html("Notes")
    analytic_account_id = fields.Many2one(
        "account.analytic.account",
        "Analytic Account",
        readonly=True,
        copy=False,
        groups="account.group_account_readonly",
        help="Created automatically with the project. Equipment and service purchases are posted "
        "with this analytic account.",
    )
    location_id = fields.Many2one(
        "stock.location",
        "Project Location",
        readonly=True,
        copy=False,
        help="The project's place in the warehouse; it holds “Materials” and “Built Packages”.",
    )
    material_location_id = fields.Many2one(
        "stock.location",
        "Materials Location",
        readonly=True,
        copy=False,
        help="Goods bought for the project are received here and work packages consume them from here.",
    )
    package_location_id = fields.Many2one(
        "stock.location", "Built Packages Location", readonly=True, copy=False
    )

    budget_line_ids = fields.One2many(
        "construction.budget.line", "project_id", "Budget Lines", copy=True
    )
    purchase_ids = fields.One2many(
        "purchase.order", "construction_project_id", "Purchase Orders"
    )
    production_ids = fields.One2many(
        "mrp.production", "construction_project_id", "Work Packages"
    )
    payment_ids = fields.One2many(
        "account.payment", "construction_project_id", "Payments"
    )
    payment_line_ids = fields.Many2many(
        "construction.vendor.ledger",
        string="Project Payments",
        compute="_compute_payment_line_ids",
        help="Bank and cash payments marked with this project.",
    )

    # --- Byudjet va tannarx ---
    budget_total = fields.Monetary(
        "Budget", compute="_compute_totals", compute_sudo=True
    )
    actual_total = fields.Monetary(
        "Actual Cost",
        compute="_compute_totals",
        compute_sudo=True,
        help="Finished work packages + services received for packages in progress + direct costs "
        "(equipment, design, advertising...). Unused materials are not included.",
    )
    budget_left = fields.Monetary(
        "Budget Left", compute="_compute_totals", compute_sudo=True
    )
    budget_percent = fields.Float(
        "Budget Used (%)", compute="_compute_totals", compute_sudo=True
    )
    unbudgeted_total = fields.Monetary(
        "Unbudgeted Cost",
        compute="_compute_totals",
        compute_sudo=True,
        help="Actual cost in cost categories that have no budget line.",
    )
    package_done_cost = fields.Monetary(
        "Finished Packages", compute="_compute_totals", compute_sudo=True
    )
    package_wip_cost = fields.Monetary(
        "Packages in Progress",
        compute="_compute_totals",
        compute_sudo=True,
        help="Services received for work packages that are not finished yet. Materials become cost "
        "when the package is finished.",
    )
    direct_cost = fields.Monetary(
        "Direct Costs",
        compute="_compute_totals",
        compute_sudo=True,
        help="Equipment and services not linked to a work package (design, advertising, permits...).",
    )
    # --- Material nazorati ---
    material_received = fields.Monetary(
        "Materials Received", compute="_compute_totals", compute_sudo=True
    )
    material_used = fields.Monetary(
        "Materials Consumed", compute="_compute_totals", compute_sudo=True
    )
    material_on_hand = fields.Monetary(
        "Materials on Hand", compute="_compute_totals", compute_sudo=True
    )
    # --- Hisob-kitob (sverka) ---
    ordered_total = fields.Monetary(
        "Ordered",
        compute="_compute_totals",
        compute_sudo=True,
        help="Total of the confirmed purchase orders (taxes included).",
    )
    received_total = fields.Monetary(
        "Received",
        compute="_compute_totals",
        compute_sudo=True,
        help="Value of the goods and services actually received (taxes included).",
    )
    paid_total = fields.Monetary("Paid", compute="_compute_totals", compute_sudo=True)
    debt_total = fields.Monetary(
        "We Owe",
        compute="_compute_totals",
        compute_sudo=True,
        help="Vendors who delivered goods or services that are not fully paid.",
    )
    advance_total = fields.Monetary(
        "Advances Paid",
        compute="_compute_totals",
        compute_sudo=True,
        help="Vendors who were paid but have not delivered the goods or services yet.",
    )

    material_quant_ids = fields.Many2many(
        "stock.quant",
        string="Materials in the Location",
        compute="_compute_material_quant_ids",
    )

    purchase_count = fields.Integer(compute="_compute_counts")
    production_count = fields.Integer(compute="_compute_counts")
    payment_count = fields.Integer(compute="_compute_payment_line_ids")
    service_report_ids = fields.Many2many(
        "construction.service.report",
        string="Services",
        compute="_compute_service_report_ids",
        help="Status of services and equipment: contracted, done, left to do, paid, owed.",
    )

    # ------------------------------------------------------------------
    # Hisob-kitob
    # ------------------------------------------------------------------
    def _purchase_lines(self):
        """Confirmed purchase order lines of the project."""
        self.ensure_one()
        if not self._origin.id:
            return self.env["purchase.order.line"]
        return (
            self.env["purchase.order.line"]
            .sudo()
            .search(
                [
                    ("order_id.construction_project_id", "=", self._origin.id),
                    ("order_id.state", "in", PO_CONFIRMED),
                    ("display_type", "=", False),
                ]
            )
        )

    def _cost_by_category(self):
        """Return ``({cost category: cost}, cost parts)``.

        * finished work package - value of the finished product move (materials + services);
        * package in progress - services received so far;
        * direct cost - non-stored purchases not given to a work package.
        """
        self.ensure_one()
        by_category = defaultdict(float)
        parts = {"done": 0.0, "wip": 0.0, "direct": 0.0}
        for line in self._purchase_lines():
            if line.product_id.is_storable:
                continue
            # paketga berilmagan ulush (paketga berilgani paket tannarxida hisoblanadi)
            amount = line.construction_received_amount * line._construction_free_ratio()
            if not amount:
                continue
            by_category[line.construction_category_id] += amount
            parts["direct"] += amount
        for production in self.sudo().production_ids:
            if production.state == "cancel":
                continue
            if production.state == "done":
                cost = production.construction_total_cost
                parts["done"] += cost
            else:
                cost = production.construction_service_cost
                parts["wip"] += cost
            by_category[production.construction_category_id] += cost
        return by_category, parts

    def _actual_by_category(self):
        return self._cost_by_category()[0]

    def _material_figures(self):
        """Return ``(received, consumed, on hand)`` material values."""
        self.ensure_one()
        location = self.sudo().material_location_id
        if not location:
            return 0.0, 0.0, 0.0
        Move = self.env["stock.move"].sudo()
        # Faqat omborda saqlanadigan materiallar: lokatsiyaga kelgan jihozlar (stellaj, POS) material emas
        storable = [("state", "=", "done"), ("product_id.is_storable", "=", True)]

        def svl_value(moves):
            # 18 da qiymat stock.valuation.layer'da: kirim musbat, chiqim manfiy
            # (stock_account/models/product.py:273-283)
            return sum(moves.stock_valuation_layer_ids.mapped("value"))

        received = svl_value(
            Move.search(
                storable
                + [
                    ("location_dest_id", "=", location.id),
                    ("location_id.usage", "not in", ("internal", "transit")),
                ]
            )
        )
        returned = -svl_value(
            Move.search(
                storable
                + [
                    ("location_id", "=", location.id),
                    ("location_dest_id.usage", "=", "supplier"),
                ]
            )
        )
        used = -svl_value(
            Move.search(
                storable
                + [
                    ("location_id", "=", location.id),
                    ("raw_material_production_id", "!=", False),
                ]
            )
        )
        on_hand = sum(
            # tannarx kompaniyaga bog'liq: loyiha kompaniyasi bo'yicha olinadi
            quant.quantity * quant.product_id.with_company(self.company_id).standard_price
            for quant in self.env["stock.quant"]
            .sudo()
            .search([("location_id", "child_of", location.id)])
        )
        return received - returned, used, on_hand

    def _partner_balances(self):
        """Return ``{partner: [received, paid]}``."""
        self.ensure_one()
        result = defaultdict(lambda: [0.0, 0.0])
        if self._origin.id:
            for partner, received, paid in (
                self.env["construction.vendor.ledger"]
                .sudo()
                ._read_group(
                    [("project_id", "=", self._origin.id)],
                    ["partner_id"],
                    ["received:sum", "paid:sum"],
                )
            ):
                result[partner][0] += received
                result[partner][1] += paid
        return result

    @api.depends(
        "budget_line_ids.amount",
        "purchase_ids.state",
        "production_ids.state",
        "payment_ids.state",
        "payment_ids.amount",
    )
    def _compute_totals(self):
        for rec in self:
            by_category, parts = rec._cost_by_category()
            budget_total = sum(rec.budget_line_ids.mapped("amount"))
            actual_total = sum(by_category.values())
            budgeted = set(rec.budget_line_ids.category_id.ids)
            rec.budget_total = budget_total
            rec.actual_total = actual_total
            rec.budget_left = budget_total - actual_total
            rec.budget_percent = (
                (actual_total / budget_total * 100.0) if budget_total else 0.0
            )
            rec.unbudgeted_total = sum(
                amount
                for category, amount in by_category.items()
                if category.id not in budgeted
            )
            rec.package_done_cost = parts["done"]
            rec.package_wip_cost = parts["wip"]
            rec.direct_cost = parts["direct"]

            rec.material_received, rec.material_used, rec.material_on_hand = (
                rec._material_figures()
            )

            rec.ordered_total = sum(
                rec._purchase_lines().mapped("construction_contract_total")
            )
            totals = list(rec._partner_balances().values())
            balances = [received - paid for received, paid in totals]
            rec.received_total = sum(received for received, __ in totals)
            rec.paid_total = sum(paid for __, paid in totals)
            rec.debt_total = sum(b for b in balances if b > 0)
            rec.advance_total = -sum(b for b in balances if b < 0)

    def _compute_material_quant_ids(self):
        Quant = self.env["stock.quant"]
        for rec in self:
            location = rec.sudo().material_location_id
            rec.material_quant_ids = (
                Quant.search(
                    [("location_id", "child_of", location.id), ("quantity", "!=", 0)]
                )
                if location
                else Quant
            )

    def _compute_service_report_ids(self):
        Report = self.env["construction.service.report"]
        for rec in self:
            rec.service_report_ids = (
                Report.search([("project_id", "=", rec._origin.id)])
                if rec._origin.id
                else Report
            )

    def _compute_payment_line_ids(self):
        Ledger = self.env["construction.vendor.ledger"]
        for rec in self:
            lines = (
                Ledger.search(
                    [("project_id", "=", rec._origin.id), ("is_payment", "=", True)],
                    order="date desc, id desc",
                )
                if rec._origin.id
                else Ledger
            )
            rec.payment_line_ids = lines
            rec.payment_count = len(lines)

    def _compute_counts(self):
        for field, model in (
            ("purchase_count", "purchase.order"),
            ("production_count", "mrp.production"),
        ):
            counts = dict(
                self.env[model]._read_group(
                    [("construction_project_id", "in", self.ids)],
                    ["construction_project_id"],
                    ["__count"],
                )
            )
            for rec in self:
                rec[field] = counts.get(rec, 0)

    # ------------------------------------------------------------------
    # Analitika, lokatsiyalar, mahsulot toifalari
    # ------------------------------------------------------------------
    @api.model
    def _analytic_plan(self):
        plan = self.env.ref(
            "construction_project.analytic_plan_construction", raise_if_not_found=False
        )
        if not plan:
            plan = (
                self.env["account.analytic.plan"]
                .sudo()
                .create({"name": self.env._("Construction Projects")})
            )
        return plan

    def _ensure_analytic_account(self):
        plan = self._analytic_plan()
        for rec in self.sudo():
            if rec.analytic_account_id:
                continue
            rec.analytic_account_id = (
                self.env["account.analytic.account"]
                .sudo()
                .create(
                    {
                        "name": rec.name,
                        "code": rec.code or False,
                        "plan_id": plan.id,
                        "company_id": rec.company_id.id,
                    }
                )
            )

    def _analytic_distribution(self):
        self.ensure_one()
        analytic = self.sudo().analytic_account_id
        return {str(analytic.id): 100} if analytic else False

    @api.model
    def _locations_root(self, company):
        """The company's “Construction Projects” location: under the warehouse view location, outside
        Stock, so that sales and other operations do not reserve project materials. Without a
        warehouse it goes under “Physical Locations”, where Odoo 18 puts warehouse view locations."""
        Location = self.env["stock.location"].sudo()
        warehouse = (
            self.env["stock.warehouse"]
            .sudo()
            .search([("company_id", "=", company.id)], limit=1)
        )
        # Ombor yo'q bo'lsa - core ombor view lokatsiyasini qo'yadigan joy (stock/models/stock_warehouse.py:125)
        parent = warehouse.view_location_id or self.env.ref(
            "stock.stock_location_locations"
        )
        root = Location.search(
            [
                ("is_construction_root", "=", True),
                ("location_id", "=", parent.id or False),
                ("company_id", "=", company.id),
            ],
            limit=1,
        )
        if not root:
            root = Location.create(
                {
                    "name": self.env._("Construction Projects"),
                    "usage": "view",
                    "location_id": parent.id or False,
                    "company_id": company.id,
                    "is_construction_root": True,
                }
            )
        return root

    def _ensure_locations(self):
        Location = self.env["stock.location"].sudo()
        for rec in self.sudo():
            if rec.material_location_id:
                continue
            company = rec.company_id
            view = Location.create(
                {
                    "name": rec.code or rec.name,
                    "usage": "view",
                    "location_id": self._locations_root(company).id,
                    "company_id": company.id,
                }
            )
            material = Location.create(
                {
                    "name": self.env._("Materials"),
                    "usage": "internal",
                    "location_id": view.id,
                    "company_id": company.id,
                    "is_construction_material": True,
                }
            )
            package = Location.create(
                {
                    "name": self.env._("Built Packages"),
                    "usage": "internal",
                    "location_id": view.id,
                    "company_id": company.id,
                }
            )
            rec.write(
                {
                    "location_id": view.id,
                    "material_location_id": material.id,
                    "package_location_id": package.id,
                }
            )

    @api.model
    def _setup_product_categories(self):
        """Material and work package categories use average cost (AVCO): stock is valued at the
        purchase price and a package costs the materials it consumed plus its services."""
        categories = (
            self.env.ref(
                "construction_project.product_category_material",
                raise_if_not_found=False,
            )
            or self.env["product.category"]
        )
        package_category = self.env.ref(
            "construction_project.product_category_package", raise_if_not_found=False
        )
        categories |= package_category or self.env["product.category"]
        for company in self.env["res.company"].sudo().search([]):
            for category in categories:
                category = category.sudo().with_company(company)
                if category.property_cost_method not in ("average", "fifo"):
                    category.property_cost_method = "average"
            if package_category and company.chart_template == "uz":
                account = (
                    self.env["account.account"]
                    .sudo()
                    .with_company(company)
                    .search(
                        [
                            ("company_ids", "in", company.id),
                            ("code", "in", ("0810", "0800")),
                        ],
                        order="code desc",
                        limit=1,
                    )
                )
                category = package_category.sudo().with_company(company)
                if account and not category.property_stock_valuation_account_id:
                    category.property_stock_valuation_account_id = account

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._ensure_analytic_account()
        records._ensure_locations()
        return records

    def write(self, vals):
        res = super().write(vals)
        if "name" in vals or "code" in vals:
            for rec in self.sudo():
                if rec.analytic_account_id:
                    rec.analytic_account_id.write(
                        {"name": rec.name, "code": rec.code or False}
                    )
                if rec.location_id:
                    rec.location_id.name = rec.code or rec.name
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_without_documents(self):
        for rec in self:
            if rec.purchase_ids or rec.production_ids or rec.payment_ids:
                raise UserError(
                    self.env._(
                        "Project “%s” has documents and cannot be deleted. An administrator can cancel it.",
                        rec.name,
                    )
                )

    # ------------------------------------------------------------------
    # Holatlar
    # ------------------------------------------------------------------
    def _mark_started(self):
        self.filtered(lambda r: r.state == "draft").write({"state": "progress"})

    def action_start(self):
        self._mark_started()
        return True

    def _check_open(self):
        for rec in self:
            if rec.state not in ("draft", "progress"):
                raise UserError(
                    self.env._("Project “%s” is closed or cancelled.", rec.name)
                )

    def _check_manager(self):
        if not self.env.user.has_group(
            "construction_project.group_construction_manager"
        ):
            raise AccessError(
                self.env._("Only a construction project administrator can do this.")
            )

    def action_open_close_wizard(self):
        self.ensure_one()
        self._check_manager()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Close Project"),
            "res_model": "construction.project.close.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_project_id": self.id},
        }

    def action_reopen(self):
        self._check_manager()
        self.filtered(lambda r: r.state in ("done", "cancel")).write(
            {"state": "progress", "date_closed": False}
        )
        return True

    def action_cancel(self):
        self._check_manager()
        for rec in self:
            if (
                any(order.state in PO_CONFIRMED for order in rec.purchase_ids)
                or any(production.state == "done" for production in rec.production_ids)
                or rec.payment_line_ids
            ):
                raise UserError(
                    self.env._(
                        "Project “%s” has confirmed documents. Cancel them first or finish the project "
                        "with “Close Project”.",
                        rec.name,
                    )
                )
        self.write({"state": "cancel"})
        return True

    # ------------------------------------------------------------------
    # Tugmalar
    # ------------------------------------------------------------------
    def _action(self, xmlid, domain=None, context=None, name=None):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(xmlid)
        action["domain"] = (
            domain
            if domain is not None
            else [("construction_project_id", "=", self.id)]
        )
        action["context"] = (
            context
            if context is not None
            else {"default_construction_project_id": self.id}
        )
        if name:
            action["name"] = name
        return action

    def action_open_purchases(self):
        return self._action(
            "construction_project.construction_purchase_action",
            name=self.env._("Purchases: %s", self.name),
        )

    def _wizard(self, model, name, context=None):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "form",
            "target": "new",
            "context": {"default_project_id": self.id, **(context or {})},
        }

    def action_new_purchase(self):
        self._check_open()
        return self._wizard(
            "construction.purchase.wizard",
            self.env._("New Purchase Order"),
            context={"dialog_size": "extra-large"},
        )

    def action_receive(self):
        self._check_open()
        if not self.env["construction.receive.wizard"]._pending_lines(self):
            raise UserError(
                self.env._(
                    "Nothing is waiting to be received: all confirmed purchase orders are fully received."
                )
            )
        return self._wizard(
            "construction.receive.wizard",
            self.env._("Receive"),
            context={"dialog_size": "extra-large"},
        )

    def action_open_productions(self):
        return self._action(
            "construction_project.construction_production_action",
            name=self.env._("Work Packages: %s", self.name),
        )

    def action_new_package(self):
        self._check_open()
        return self._wizard(
            "construction.package.wizard", self.env._("New Work Package")
        )

    def action_open_payments(self):
        return self._action(
            "construction_project.construction_payment_action",
            context={},
            domain=[("project_id", "=", self.id), ("is_payment", "=", True)],
            name=self.env._("Payments: %s", self.name),
        )

    def action_open_materials(self):
        return self._action(
            "construction_project.construction_material_quant_action",
            domain=[("location_id", "child_of", self.material_location_id.id)],
            context={},
            name=self.env._("Materials: %s", self.name),
        )

    def action_open_ledger(self):
        return self._action(
            "construction_project.construction_vendor_ledger_action",
            domain=[("project_id", "=", self.id)],
            context={"search_default_group_partner": 1},
            name=self.env._("Vendor Ledger: %s", self.name),
        )

    def action_open_budget_report(self):
        return self._action(
            "construction_project.construction_budget_report_action",
            domain=[("project_id", "=", self.id)],
            context={},
            name=self.env._("Budget vs Actual: %s", self.name),
        )

    # --- Raqamlardan ro'yxatga o'tish (drill-down) ---
    def action_open_direct_costs(self, category=None):
        """Direct costs: services and equipment not given to a work package (optionally of one
        cost category)."""
        domain = [("project_id", "=", self.id), ("package_id", "=", False)]
        if category:
            domain.append(("category_id", "=", category.id))
        name = self.env._("Direct Costs: %s", self.name)
        if category:
            name = f"{name} / {category.name}"
        return self._action(
            "construction_project.construction_service_report_action",
            domain=domain,
            context={},
            name=name,
        )

    def action_open_package_costs(self, category=None, states=None):
        domain = [("construction_project_id", "=", self.id), ("state", "!=", "cancel")]
        if category:
            domain.append(("construction_category_id", "=", category.id))
        if states:
            domain.append(("state", "in", states))
        name = self.env._("Work Packages: %s", self.name)
        if category:
            name = f"{name} / {category.name}"
        return self._action(
            "construction_project.construction_production_action",
            domain=domain,
            context={"create": False},
            name=name,
        )

    def action_open_packages_done(self):
        return self.action_open_package_costs(states=["done"])

    def action_open_packages_wip(self):
        return self.action_open_package_costs(
            states=["draft", "confirmed", "progress", "to_close"]
        )

    def action_open_ordered(self):
        return self._action(
            "construction_project.construction_purchase_action",
            domain=[
                ("construction_project_id", "=", self.id),
                ("state", "in", PO_CONFIRMED),
            ],
            name=self.env._("Confirmed Purchases: %s", self.name),
        )

    def action_open_received(self):
        return self._action(
            "construction_project.construction_vendor_ledger_action",
            domain=[("project_id", "=", self.id)],
            context={
                "search_default_filter_received": 1,
                "search_default_group_partner": 1,
            },
            name=self.env._("Received: %s", self.name),
        )

    def action_open_material_moves(self, kind="received"):
        """Moves of the project materials location: goods received or consumed by work packages."""
        self.ensure_one()
        location = self.material_location_id
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "stock.stock_move_line_action"
        )
        if kind == "used":
            action["domain"] = [
                ("location_id", "child_of", location.id),
                ("state", "=", "done"),
                ("move_id.raw_material_production_id", "!=", False),
            ]
            action["name"] = self.env._("Materials Consumed: %s", self.name)
        else:
            action["domain"] = [
                ("location_dest_id", "child_of", location.id),
                ("state", "=", "done"),
                ("location_id.usage", "not in", ("internal", "transit")),
            ]
            action["name"] = self.env._("Materials Received: %s", self.name)
        action["context"] = {"create": False}
        return action

    def action_open_material_used(self):
        return self.action_open_material_moves("used")

    def action_print_statement(self):
        self.ensure_one()
        return self._wizard(
            "construction.statement.wizard", self.env._("Reconciliation Statement")
        )

    def _has_material_on_hand(self):
        self.ensure_one()
        location = self.sudo().material_location_id
        if not location:
            return False
        return any(
            not float_is_zero(quant.quantity, precision_digits=QTY_DIGITS)
            for quant in self.env["stock.quant"]
            .sudo()
            .search([("location_id", "child_of", location.id)])
        )
