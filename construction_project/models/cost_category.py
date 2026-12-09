from odoo import api, fields, models
from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)

CATEGORY_TYPES = [
    ("material", "Material (goes to stock)"),
    ("equipment", "Equipment / fixed asset"),
    ("service", "Service"),
    ("construction", "Construction work"),
]

# (kod, turi, O'zbekiston schyotlari (tartib bo'yicha), boshqa reja uchun zaxira turlari, tartib)
DEFAULT_CATEGORIES = [
    ("material", "material", ("1010",), ("asset_current",), 10),
    ("construction", "construction", ("0810", "0800"), ("asset_non_current", "asset_fixed"), 20),
    ("equipment", "equipment", ("0820", "0800"), ("asset_fixed", "asset_non_current"), 30),
    ("it_equipment", "equipment", ("0820", "0800"), ("asset_fixed", "asset_non_current"), 40),
    ("design", "service", ("0810", "0800"), ("asset_non_current", "asset_fixed"), 50),
    ("advertising", "service", ("9410",), ("expense",), 60),
    ("permits", "service", ("9420",), ("expense",), 70),
    ("other", "service", ("9430",), ("expense",), 90),
]

# Standart toifalar nomi (foydalanuvchi tilida yaratiladi)
DEFAULT_CATEGORY_NAMES = {}
DEFAULT_CATEGORY_NAMES["material"] = _lt("Construction Materials")
DEFAULT_CATEGORY_NAMES["construction"] = _lt("Construction and Repair Work")
DEFAULT_CATEGORY_NAMES["equipment"] = _lt("Shop Fittings and Furniture")
DEFAULT_CATEGORY_NAMES["it_equipment"] = _lt("Cash Registers and IT Equipment")
DEFAULT_CATEGORY_NAMES["design"] = _lt("Design and Planning")
DEFAULT_CATEGORY_NAMES["advertising"] = _lt("Advertising and Signage")
DEFAULT_CATEGORY_NAMES["permits"] = _lt("Permits and Paperwork")
DEFAULT_CATEGORY_NAMES["other"] = _lt("Other Costs")


class ConstructionCostCategory(models.Model):
    _name = "construction.cost.category"
    _description = "Construction Cost Category"
    _order = "sequence, id"
    _check_company_auto = True

    name = fields.Char("Cost Category", required=True)
    code = fields.Char("Code", help="Technical code of the default categories.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    type = fields.Selection(
        CATEGORY_TYPES,
        "Type",
        required=True,
        default="service",
        help="Material - goes to the project stock when bought and becomes cost when a work "
        "package consumes it.\n"
        "Equipment - furniture, shelving, devices: project cost when received, not kept in the "
        "project stock.\n"
        "Service - cost as soon as it is received.\n"
        "Construction work - the cost of work packages: materials consumed + contractor services.",
    )
    company_id = fields.Many2one(
        "res.company",
        "Company",
        required=True,
        index=True,
        default=lambda self: self.env.company,
    )
    account_id = fields.Many2one(
        "account.account",
        "Account",
        check_company=True,
        groups="construction_project.group_construction_manager",
        help="For information: the account this category usually ends up in. Purchase, inventory and "
        "manufacturing entries are posted by Odoo from the product and product category accounts.",
    )
    description = fields.Char("Note")

    _sql_constraints = [
        (
            "code_company_uniq",
            "unique(code, company_id)",
            "A cost category with this code already exists.",
        ),
    ]

    @api.model
    def _find_account(self, company, uz_codes, fallback_types):
        Account = self.env["account.account"].sudo().with_company(company)
        base = [("company_ids", "in", company.id)]
        if company.chart_template == "uz":
            for code in uz_codes:
                account = Account.search(base + [("code", "=", code)], limit=1)
                if account:
                    return account
        for account_type in fallback_types:
            account = Account.search(
                base + [("account_type", "=", account_type)], limit=1
            )
            if account:
                return account
        return Account

    @api.model
    def _create_default_categories(self, company):
        """Create the default cost categories of the company. Existing ones are kept as they
        are; a category whose account is not found is created without an account."""
        existing = set(
            self.sudo()
            .with_context(active_test=False)
            .search([("company_id", "=", company.id), ("code", "!=", False)])
            .mapped("code")
        )
        vals_list = []
        for code, category_type, uz_codes, fallback, seq in DEFAULT_CATEGORIES:
            if code in existing:
                continue
            account = self._find_account(company, uz_codes, fallback)
            vals_list.append(
                {
                    "code": code,
                    "name": self.env._(DEFAULT_CATEGORY_NAMES[code]),
                    "type": category_type,
                    "account_id": account.id or False,
                    "sequence": seq,
                    "company_id": company.id,
                }
            )
        return self.sudo().create(vals_list)

    def action_create_defaults(self):
        self._create_default_categories(self.env.company)
        return {"type": "ir.actions.client", "tag": "reload"}
