# Copyright todoo.uz. License LGPL-3.
{
    "name": "Construction Project Costing | Project Budget, Job Costing and Vendor Ledger",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Construction project costing: one project for purchases, inventory and manufacturing; "
    "project budget vs actual by cost category, job costing of work packages (materials + "
    "contractor services), vendor ledger with debts and advances, reconciliation statement, "
    "project materials location and project closing checks",
    "description": """
Construction Project Costing
============================
Everything that belongs to a project such as opening a new shop or branch is
collected in one place:

* **Purchases** - standard Purchase orders with a project: goods are received
  into the project's own materials location; equipment and services get the
  project's analytic account.
* **Work packages** - every part of the build (roof, floor, electrical) is one
  manufacturing order. Materials bought for a package are added to its
  components automatically; contractor services are added to its cost, also
  when one service is split between several packages by percentage.
* **Payments** - standard bank and cash payments carry the project and,
  optionally, the purchase order they pay.
* **Vendor ledger** - for every vendor and contractor: money paid against goods
  and services received, with a running balance (our debt or their advance) and
  a printable reconciliation statement.
* **Budget vs actual** - planned amounts by cost category against the actual
  cost.

A material bought for the project is stock and only appears in the vendor
ledger; it becomes project cost once, when a work package consumes it. A
project cannot be closed while materials are left in its location.
""",
    "author": "todoo.uz",
    "website": "https://todoo.uz",
    "support": "info@todoo.uz",
    "license": "LGPL-3",
    "images": ["static/description/banner.png"],
    "depends": ["account", "mail", "product", "purchase_stock", "mrp_account"],
    "data": [
        "security/construction_project_security.xml",
        "security/ir.model.access.csv",
        "data/construction_project_data.xml",
        "views/cost_category_views.xml",
        "views/construction_project_views.xml",
        "views/account_payment_views.xml",
        "views/purchase_order_views.xml",
        "views/mrp_production_views.xml",
        "views/product_views.xml",
        "views/report_views.xml",
        "wizard/package_wizard_views.xml",
        "wizard/operation_wizard_views.xml",
        "wizard/statement_wizard_views.xml",
        "wizard/close_wizard_views.xml",
        "report/statement_report.xml",
        "views/construction_menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "application": True,
    "installable": True,
}
