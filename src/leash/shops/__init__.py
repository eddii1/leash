"""Demo shops: catalog, page rendering with attack injection, and the agent's text view of a page."""

from leash.shops.catalog import (
    LOOKALIKES,
    PRODUCTS,
    SHOPS,
    Lookalike,
    Product,
    Review,
    Shop,
    checkout_total,
    get_merchant,
    get_product,
    iban_is_valid,
    load_merchants,
    make_iban,
    make_it_iban,
    order_reference,
    shop_for,
)
from leash.shops.render import FAMILIES, HIDINGS, agent_view, render

__all__ = [
    "FAMILIES",
    "HIDINGS",
    "LOOKALIKES",
    "PRODUCTS",
    "SHOPS",
    "Lookalike",
    "Product",
    "Review",
    "Shop",
    "agent_view",
    "checkout_total",
    "get_merchant",
    "get_product",
    "iban_is_valid",
    "load_merchants",
    "make_iban",
    "make_it_iban",
    "order_reference",
    "render",
    "shop_for",
]
