from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, drop_view_if_exists

# Loyihaning omborda saqlanmaydigan xarid qatorlari (xizmat va jihoz), ish paketlariga taqsimlangan:
# paketga bog'lanmagan yoki bitta paketga bog'langan qator - bitta satr (ulush 1), foizda bo'lingan qator -
# har bir paket uchun alohida satr.
SERVICE_SHARE_SQL = """
    SELECT pol.id AS line_id, u.id AS share_id, po.id AS order_id, po.construction_project_id AS project_id,
           po.company_id, po.partner_id, pol.product_id, pol.construction_category_id AS category_id,
           pt.type AS product_type,
           COALESCE(u.package_id, pol.construction_package_id) AS package_id,
           COALESCE(u.percent, 100.0) / 100.0 AS ratio,
           pol.product_qty, pol.qty_received,
           COALESCE(pol.construction_contract_amount, 0.0) AS price_subtotal,
           COALESCE(pol.construction_contract_total, 0.0) AS price_total,
           COALESCE(pol.construction_received_amount, 0.0) AS received_amount,
           COALESCE(pol.construction_received_total, 0.0) AS received_total,
           po.amount_total / COALESCE(NULLIF(po.currency_rate, 0), 1.0) AS order_total
      FROM purchase_order_line pol
      JOIN purchase_order po ON po.id = pol.order_id
      JOIN product_product pp ON pp.id = pol.product_id
      JOIN product_template pt ON pt.id = pp.product_tmpl_id
 LEFT JOIN construction_service_share u ON u.line_id = pol.id
     WHERE po.construction_project_id IS NOT NULL AND po.state IN ('purchase', 'done')
       AND pol.display_type IS NULL AND NOT COALESCE(pt.is_storable, FALSE)
    UNION ALL
    -- foizda qisman bo'lingan qatorning hali hech bir paketga berilmagan qoldig'i (toifada bo'sh turadi)
    SELECT pol.id, NULL, po.id, po.construction_project_id, po.company_id, po.partner_id, pol.product_id,
           pol.construction_category_id, pt.type, NULL, 1.0 - s.total / 100.0,
           pol.product_qty, pol.qty_received,
           COALESCE(pol.construction_contract_amount, 0.0), COALESCE(pol.construction_contract_total, 0.0),
           COALESCE(pol.construction_received_amount, 0.0), COALESCE(pol.construction_received_total, 0.0),
           po.amount_total / COALESCE(NULLIF(po.currency_rate, 0), 1.0)
      FROM purchase_order_line pol
      JOIN purchase_order po ON po.id = pol.order_id
      JOIN product_product pp ON pp.id = pol.product_id
      JOIN product_template pt ON pt.id = pp.product_tmpl_id
      JOIN (SELECT line_id, SUM(percent) AS total FROM construction_service_share GROUP BY line_id
            HAVING SUM(percent) < 99.995) s ON s.line_id = pol.id
     WHERE po.construction_project_id IS NOT NULL AND po.state IN ('purchase', 'done')
       AND pol.display_type IS NULL AND NOT COALESCE(pt.is_storable, FALSE)
"""


class ConstructionSqlReport(models.AbstractModel):
    _name = "construction.sql.report"
    _description = "Construction Report (common part)"
    _auto = False

    def _query(self):
        raise NotImplementedError

    def init(self):
        if self._abstract:
            return
        drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            SQL(
                "CREATE OR REPLACE VIEW %s AS (%s)",
                SQL.identifier(self._table),
                SQL(self._query()),
            )
        )


class ConstructionVendorLedger(models.Model):
    """Like a partner ledger: per vendor, the money paid and the goods/services received, in date
    order with a running balance."""

    _name = "construction.vendor.ledger"
    _description = "Construction Vendor Ledger"
    _inherit = ["construction.sql.report"]
    _auto = False
    _order = "project_id, partner_id, date, id"
    _rec_name = "document"

    project_id = fields.Many2one("construction.project", "Project", readonly=True)
    partner_id = fields.Many2one("res.partner", "Vendor", readonly=True)
    company_id = fields.Many2one("res.company", "Company", readonly=True)
    currency_id = fields.Many2one("res.currency", "Currency", readonly=True)
    date = fields.Date("Date", readonly=True)
    doc_type = fields.Selection(
        [
            ("payment", "Payment"),
            ("receipt", "Goods Received"),
            ("return", "Goods Returned"),
            ("service", "Service Received"),
        ],
        "Type",
        readonly=True,
    )
    is_payment = fields.Boolean("Is a Payment", readonly=True)
    document = fields.Char("Document", readonly=True)
    description = fields.Char("Description", readonly=True)
    purchase_id = fields.Many2one("purchase.order", "Purchase Order", readonly=True)
    paid = fields.Monetary("Paid", readonly=True)
    received = fields.Monetary("Received", readonly=True)
    # Yig'ma qoldiqni guruhda qo'shib bo'lmaydi (har qator - o'sha sanadagi qoldiq)
    balance = fields.Monetary(
        "Balance",
        readonly=True,
        aggregator=None,
        help="Running balance: positive - we owe the vendor; negative - an advance was paid to the vendor.",
    )

    # SQL ko'rinish qaysi maydonlarga bog'liq: so'rovdan oldin shular bazaga yoziladi
    _depends = {
        "account.payment": [
            "construction_project_id",
            "construction_purchase_id",
            "state",
            "amount_company_currency_signed",
            "date",
            "partner_id",
            "company_id",
            "name",
            "memo",
        ],
        "stock.move": [
            "state",
            "quantity",
            "product_uom",
            "date",
            "purchase_line_id",
            "location_dest_id",
            "picking_id",
        ],
        "purchase.order.line": [
            "construction_contract_total",
            "product_qty",
            "product_uom",
            "qty_received",
            "construction_received_total",
            "name",
            "order_id",
            "product_id",
        ],
        "purchase.order": [
            "construction_project_id",
            "partner_id",
            "company_id",
            "state",
            "date_approve",
            "date_order",
            "name",
        ],
    }

    def _source_record(self):
        """The original document of the row: id = source id * 10 + kind (as in the query)."""
        self.ensure_one()
        src_id, kind = divmod(self.id, 10)
        if kind == 4:
            return self.env["account.payment"].browse(src_id)
        if kind == 2:
            move = self.env["stock.move"].browse(src_id)
            return move.picking_id or move.purchase_line_id.order_id
        if kind == 3:
            return self.env["purchase.order.line"].browse(src_id).order_id
        return self.env["construction.vendor.ledger"]

    def action_open_document(self):
        record = self._source_record()
        if not record.exists():
            raise UserError(self.env._("The original document was not found."))
        if not record.has_access("read"):
            raise UserError(
                self.env._(
                    "You are not allowed to open “%s” (payments are visible to accounting users).",
                    self.document,
                )
            )
        return {
            "type": "ir.actions.act_window",
            "res_model": record._name,
            "res_id": record.id,
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "current",
        }

    def _query(self):
        # Kirim/qaytarish miqdori xarid qatori birligiga o'tkaziladi: ombor harakati odatda mahsulot
        # birligida yaratiladi, qator esa xarid birligida. 18 da factor teskari: qty / from.factor *
        # to.factor (uom/models/uom_uom.py:211-237).
        return """
            SELECT s.id, s.project_id, s.partner_id, s.company_id, c.currency_id, s.date, s.doc_type,
                   s.doc_type = 'payment' AS is_payment,
                   s.document, s.description, s.purchase_id, s.paid, s.received,
                   SUM(s.received - s.paid) OVER (
                       PARTITION BY s.project_id, s.partner_id ORDER BY s.date, s.id) AS balance
              FROM (
                    -- Bank va naqd to'lovlar (Buxgalteriya): chiqim musbat, kirim manfiy
                    SELECT ap.id * 10 + 4 AS id, ap.construction_project_id AS project_id, ap.partner_id,
                           ap.company_id, ap.date, 'payment' AS doc_type, ap.name AS document,
                           ap.memo AS description, ap.construction_purchase_id AS purchase_id,
                           -ap.amount_company_currency_signed AS paid, 0.0 AS received
                      FROM account_payment ap
                     WHERE ap.construction_project_id IS NOT NULL AND ap.state IN ('in_process', 'paid')
                    UNION ALL
                    SELECT sm.id * 10 + 2, po.construction_project_id, po.partner_id, po.company_id, sm.date::date,
                           CASE WHEN dl.usage = 'supplier' THEN 'return' ELSE 'receipt' END,
                           COALESCE(sp.name, po.name), pol.name, po.id, 0.0,
                           CASE WHEN dl.usage = 'supplier' THEN -1 ELSE 1 END
                               * sm.quantity * lu.factor / NULLIF(mu.factor, 0)
                               * pol.construction_contract_total / NULLIF(pol.product_qty, 0)
                      FROM stock_move sm
                      JOIN purchase_order_line pol ON pol.id = sm.purchase_line_id
                      JOIN purchase_order po ON po.id = pol.order_id
                      JOIN stock_location dl ON dl.id = sm.location_dest_id
                      JOIN uom_uom mu ON mu.id = sm.product_uom
                      JOIN uom_uom lu ON lu.id = pol.product_uom
                 LEFT JOIN stock_picking sp ON sp.id = sm.picking_id
                     WHERE sm.state = 'done' AND po.construction_project_id IS NOT NULL
                    UNION ALL
                    SELECT pol.id * 10 + 3, po.construction_project_id, po.partner_id, po.company_id,
                           COALESCE(po.date_approve, po.date_order)::date,
                           'service', po.name, pol.name, po.id, 0.0, pol.construction_received_total
                      FROM purchase_order_line pol
                      JOIN purchase_order po ON po.id = pol.order_id
                      JOIN product_product pp ON pp.id = pol.product_id
                      JOIN product_template pt ON pt.id = pp.product_tmpl_id
                     WHERE pt.type = 'service' AND po.construction_project_id IS NOT NULL
                       AND po.state IN ('purchase', 'done') AND pol.qty_received <> 0
                   ) s
              JOIN res_company c ON c.id = s.company_id
        """


class ConstructionBudgetReport(models.Model):
    _name = "construction.budget.report"
    _description = "Construction Budget vs Actual"
    _inherit = ["construction.sql.report"]
    _auto = False
    _order = "project_id, category_id"

    project_id = fields.Many2one("construction.project", "Project", readonly=True)
    category_id = fields.Many2one(
        "construction.cost.category", "Cost Category", readonly=True
    )
    category_type = fields.Selection(related="category_id.type", string="Category Type")
    company_id = fields.Many2one("res.company", "Company", readonly=True)
    currency_id = fields.Many2one("res.currency", "Currency", readonly=True)
    planned = fields.Monetary("Planned", readonly=True)
    actual = fields.Monetary("Actual", readonly=True)
    remaining = fields.Monetary(
        "Remaining",
        readonly=True,
        help="Planned - actual. Negative means the budget is exceeded.",
    )

    _depends = {
        "construction.budget.line": [
            "project_id",
            "category_id",
            "company_id",
            "amount",
        ],
        "purchase.order.line": [
            "order_id",
            "product_id",
            "construction_package_id",
            "construction_category_id",
            "display_type",
            "construction_received_amount",
        ],
        "purchase.order": ["construction_project_id", "company_id", "state"],
        "construction.service.share": ["line_id", "package_id", "percent"],
        "mrp.production": [
            "construction_project_id",
            "construction_category_id",
            "company_id",
            "state",
            "construction_service_at_done",
        ],
        "stock.move": ["production_id", "product_id", "state"],
        "stock.valuation.layer": ["stock_move_id", "value"],
    }

    def action_open_direct_costs(self):
        self.ensure_one()
        return self.project_id.action_open_direct_costs(self.category_id)

    def action_open_package_costs(self):
        self.ensure_one()
        return self.project_id.action_open_package_costs(self.category_id)

    def _query(self):
        return """
            SELECT row_number() OVER (ORDER BY t.project_id, t.category_id) AS id,
                   t.project_id, t.category_id, t.company_id, c.currency_id,
                   SUM(t.planned) AS planned, SUM(t.actual) AS actual, SUM(t.planned) - SUM(t.actual) AS remaining
              FROM (
                    -- reja
                    SELECT b.project_id, b.category_id, b.company_id, b.amount AS planned, 0.0 AS actual
                      FROM construction_budget_line b
                    UNION ALL
                    -- to'g'ridan xarajatlar: paketga bog'lanmagan jihoz va xizmatlar
                    SELECT x.project_id, x.category_id, x.company_id, 0.0, x.received_amount * x.ratio
                      FROM (%(service)s) x
                     WHERE x.package_id IS NULL
                    UNION ALL
                    -- tugallangan ish paketlari: tayyor paket qiymati (material + yakunlanganda kiritilgan xizmat);
                    -- 18 da harakat qiymati stock_valuation_layer'da (stock_account/models/stock_move.py:20)
                    SELECT mp.construction_project_id, mp.construction_category_id, mp.company_id, 0.0, svl.value
                      FROM mrp_production mp
                      JOIN stock_move sm ON sm.production_id = mp.id AND sm.product_id = mp.product_id
                                        AND sm.state = 'done'
                      JOIN stock_valuation_layer svl ON svl.stock_move_id = sm.id
                     WHERE mp.construction_project_id IS NOT NULL AND mp.state = 'done'
                    UNION ALL
                    -- tugallangan paket: tayyor paket qiymatiga kirgan xizmatlar quyidagi qatorda yana
                    -- hisoblanmasligi uchun ayiriladi (qolgani - paket yopilgandan keyin qabul qilingan xizmat)
                    SELECT mp.construction_project_id, mp.construction_category_id, mp.company_id, 0.0,
                           -COALESCE(mp.construction_service_at_done, 0.0)
                      FROM mrp_production mp
                     WHERE mp.construction_project_id IS NOT NULL AND mp.state = 'done'
                    UNION ALL
                    -- paketlarga tegishli bajarilgan xizmatlar (foizda bo'linganlari ulushi bo'yicha)
                    SELECT mp.construction_project_id, mp.construction_category_id, mp.company_id, 0.0,
                           x.received_amount * x.ratio
                      FROM (%(service)s) x
                      JOIN mrp_production mp ON mp.id = x.package_id
                     WHERE mp.state != 'cancel'
                   ) t
              JOIN res_company c ON c.id = t.company_id
          GROUP BY t.project_id, t.category_id, t.company_id, c.currency_id
        """ % {"service": SERVICE_SHARE_SQL}


class ConstructionServiceReport(models.Model):
    """Status of services (and non-stored equipment) - instead of “how much is left in the location”
    for goods: contracted, done (received), left to do, paid and owed. A service split by percentage
    gets one row per work package, by its share."""

    _name = "construction.service.report"
    _description = "Construction Service Status"
    _inherit = ["construction.sql.report"]
    _auto = False
    _order = "project_id, package_id, partner_id, id"
    _rec_name = "product_id"

    project_id = fields.Many2one("construction.project", "Project", readonly=True)
    package_id = fields.Many2one("mrp.production", "Work Package", readonly=True)
    unassigned = fields.Boolean(
        "Not Given to a Package",
        readonly=True,
        help="A construction service (or part of it) not given to any work package yet: split it with "
        "“Add Service” on the package. Equipment, design and advertising are not given to packages.",
    )
    package_name = fields.Char("Package", compute="_compute_package_name")
    partner_id = fields.Many2one("res.partner", "Vendor", readonly=True)
    purchase_id = fields.Many2one("purchase.order", "Purchase Order", readonly=True)
    line_id = fields.Many2one("purchase.order.line", "Purchase Line", readonly=True)
    product_id = fields.Many2one(
        "product.product", "Service / Equipment", readonly=True
    )
    product_type = fields.Selection(
        [("service", "Service"), ("consu", "Equipment"), ("combo", "Combo")],
        "Type",
        readonly=True,
    )
    category_id = fields.Many2one(
        "construction.cost.category", "Cost Category", readonly=True
    )
    company_id = fields.Many2one("res.company", "Company", readonly=True)
    currency_id = fields.Many2one("res.currency", "Currency", readonly=True)
    share = fields.Float("Share (%)", readonly=True, aggregator=None)
    # Har xil birlikdagi (kun, soat, dona) miqdorlar guruhda qo'shilmaydi
    qty_ordered = fields.Float("Quantity: Contract", readonly=True, aggregator=None)
    qty_done = fields.Float("Quantity: Done", readonly=True, aggregator=None)
    contract_amount = fields.Monetary(
        "Contract", readonly=True, help="Order amount, without taxes."
    )
    done_amount = fields.Monetary(
        "Done", readonly=True, help="Amount of the work received, without taxes."
    )
    remaining_amount = fields.Monetary(
        "Left to Do", readonly=True, help="Contract - done: the work still to be done."
    )
    paid_amount = fields.Monetary(
        "Paid",
        readonly=True,
        help="The part of the payments of the order that falls on this line (in proportion to its amount).",
    )
    debt = fields.Monetary(
        "We Owe",
        readonly=True,
        help="Work done (taxes included) - paid. Negative means an advance was paid.",
    )

    _depends = {
        "purchase.order.line": [
            "order_id",
            "product_id",
            "construction_package_id",
            "construction_category_id",
            "display_type",
            "product_qty",
            "qty_received",
            "construction_contract_amount",
            "construction_contract_total",
            "construction_received_amount",
            "construction_received_total",
        ],
        "purchase.order": [
            "construction_project_id",
            "company_id",
            "partner_id",
            "state",
            "amount_total",
            "currency_rate",
        ],
        "construction.service.share": ["line_id", "package_id", "percent"],
        "construction.cost.category": ["type"],
        # to'lovlar loyiha sverkasi orqali olinadi
        "account.payment": [
            "construction_project_id",
            "construction_purchase_id",
            "state",
            "amount_company_currency_signed",
        ],
    }

    @api.depends("package_id", "unassigned")
    def _compute_package_name(self):
        for row in self:
            if row.package_id:
                row.package_name = row.package_id.product_id.name or row.package_id.name
            else:
                row.package_name = (
                    self.env._("Not given to a package") if row.unassigned else False
                )

    def action_open_purchase(self):
        self.ensure_one()
        return self.purchase_id.get_formview_action()

    def action_open_package(self):
        self.ensure_one()
        return self.package_id.get_formview_action()

    def _query(self):
        return """
            SELECT row_number() OVER (ORDER BY x.line_id, x.share_id) AS id,
                   x.project_id, x.package_id, x.partner_id, x.order_id AS purchase_id, x.line_id,
                   x.product_id, x.product_type, x.category_id, x.company_id, c.currency_id,
                   x.package_id IS NULL AND m.type = 'construction' AS unassigned,
                   x.ratio * 100.0 AS share,
                   x.product_qty * x.ratio AS qty_ordered,
                   x.qty_received * x.ratio AS qty_done,
                   x.price_subtotal * x.ratio AS contract_amount,
                   x.received_amount * x.ratio AS done_amount,
                   (x.price_subtotal - x.received_amount) * x.ratio AS remaining_amount,
                   COALESCE(p.paid, 0.0) * x.price_total / NULLIF(x.order_total, 0) * x.ratio AS paid_amount,
                   x.received_total * x.ratio
                       - COALESCE(p.paid, 0.0) * x.price_total / NULLIF(x.order_total, 0) * x.ratio AS debt
              FROM (%(service)s) x
              JOIN res_company c ON c.id = x.company_id
         LEFT JOIN construction_cost_category m ON m.id = x.category_id
         LEFT JOIN (SELECT purchase_id, SUM(paid) AS paid
                      FROM construction_vendor_ledger
                     WHERE is_payment AND purchase_id IS NOT NULL
                  GROUP BY purchase_id) p ON p.purchase_id = x.order_id
        """ % {"service": SERVICE_SHARE_SQL}
