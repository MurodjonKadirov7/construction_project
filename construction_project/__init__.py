from . import models, wizard


def post_init_hook(env):
    """Create the default cost categories of every company and set the costing method
    of the material and work package product categories."""
    for company in env["res.company"].search([]):
        env["construction.cost.category"]._create_default_categories(company)
    env["construction.project"]._setup_product_categories()
