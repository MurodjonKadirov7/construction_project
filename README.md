# Construction Project Costing

A free Odoo 18 module for projects such as opening a new shop or branch:
purchases, inventory and manufacturing under one project, with the budget
against the actual cost, the cost of every part of the build and a vendor
ledger of debts and advances.

![Construction Project Costing](construction_project/static/description/banner.png)

## How it works

- **Money and value are separate.** A payment is what you gave, a receipt of
  goods or services is what you got. Paid more than received is an advance with
  the vendor; received more than paid is a debt.
- **Materials** bought for the project are received into the project's own
  location, outside the main stock. They become project cost only when a work
  package consumes them, at the average purchase price.
- **Work packages** (roof, floor, electrical) are manufacturing orders: cost =
  materials used + contractor services. Goods bought for a package join its
  components when received.
- **Services** go to one work package, are split between packages by
  percentage, or are a direct cost of a cost category (design, signage...).
- **Budget vs actual** by cost category: finished packages + services done for
  packages in progress + direct costs.
- **Vendor ledger** per vendor with a running balance and a printable
  reconciliation statement. Payments are standard bank and cash payments
  tagged with the project.
- **Closing** is blocked while work packages are unfinished, documents are in
  draft or material is left in the project location.

Requirements and languages:

- Odoo 18 Community and Enterprise. Depends on `account`, `mail`,
  `product`, `purchase_stock` and `mrp_account`.
- Translations: English, Russian, Uzbek (Odoo 18 has no Uzbek language until you add it).

## Installation

Download the module from Odoo Apps, copy the `construction_project` folder into
a directory on your `addons_path`, restart Odoo, update the Apps list and
install **Construction Project Costing**.

## Usage

1. **Construction > Configuration > Cost Categories**: check the default
   categories; set a cost category on service and equipment products.
2. **Construction > Projects**: create a project and enter its budget.
3. Add work packages, buy and receive from the project, finish packages.
4. Tag bank and cash payments with the project in Accounting.
5. Follow the vendor ledger and budget vs actual; close the project when
   nothing is left open.

## License

LGPL-3. See [LICENSE](LICENSE).

## Author

[todoo.uz](https://todoo.uz)
