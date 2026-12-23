"""The simulated shop that the agent works in: a small order database and its tools.

Each Shop() works on its own copy of the data in memory. Nothing is written to
disk, so every job starts from the same state. Nothing depends on the clock or
on chance, so the same actions always give the same results.

The rules follow the shop's policy (jobs/chatbot_policy.txt), in a simple form.
"""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

DATA_FILE = Path(__file__).parent / "jobs" / "agent_shop.json"

# The shop's fixed "today" and time of day (Eastern Time).
NOW = datetime(2026, 12, 15, 12, 0)
TODAY = NOW.date()

FURNITURE_DELIVERY_STATES_EXCLUDED = {"AK", "HI"}
STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV "
    "NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
FURNITURE_FEE = 8900  # Cents charged once per order to collect returned furniture.
RETURN_SHIPPING = 695  # Cents charged once per order to return small items.
REASONS = ["changed_mind", "damaged", "faulty", "wrong_item", "lost"]


def _tool(name: str, description: str, **properties: dict) -> dict:
    """Describe one tool. All of its inputs are required."""
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


def _text(description: str) -> dict:
    return {"type": "string", "description": description}


_ORDER_ID = _text("Order number, such as MP-1001.")

TOOLS = [
    _tool(
        "find_customer",
        "Find customers whose name or email contains the text.",
        query=_text("A name, part of a name, or an email address."),
    ),
    _tool(
        "list_orders",
        "List a customer's orders, oldest first.",
        customer_id=_text("Customer number, such as C-01."),
    ),
    _tool(
        "get_order",
        "Show everything about one order: items, amounts, refunds, address and tracking.",
        order_id=_ORDER_ID,
    ),
    _tool(
        "search_products",
        "Find products whose name or category contains the text, with price and stock.",
        query=_text("Text to look for, such as lamp. An empty string lists every product."),
    ),
    _tool(
        "get_product",
        "Show one product.",
        product_id=_text("Product number, such as P-01."),
    ),
    _tool(
        "cancel_order",
        "Cancel a whole order and refund it. An order with small items can only be canceled "
        "within 2 hours. A furniture order can be canceled until it leaves the warehouse, "
        "with a 10% fee on the furniture after 48 hours.",
        order_id=_ORDER_ID,
    ),
    _tool(
        "refund_item",
        "Refund units of one item on an order. Use reason lost only for a shipment with no "
        "tracking movement for 7 business days; refunding a whole lost order also returns "
        "shipping and assembly. Other reasons need a delivered order. "
        "Damage must be reported within 7 days. Changes of mind: small items within 45 days "
        "(orders placed November 15 to December 24: until January 31), furniture within 14 days "
        "and not if assembled; "
        "never Final Sale or cut-to-size items. A change of mind costs $6.95 (small items) "
        "or $89 (furniture), once per order.",
        order_id=_ORDER_ID,
        product_id=_text("Product number, such as P-01."),
        quantity={"type": "integer", "description": "How many units to refund."},
        reason={"type": "string", "enum": REASONS, "description": "Why it is refunded."},
    ),
    _tool(
        "change_address",
        "Change the delivery address of an order that has not shipped. An order with small "
        "items can only be changed within 2 hours. Furniture cannot go to Alaska or Hawaii.",
        order_id=_ORDER_ID,
        street=_text("Street and house number."),
        city=_text("City."),
        state=_text("Two-letter US state code."),
        zip=_text("Five-digit ZIP code."),
    ),
]

_SCHEMAS = {tool["name"]: tool["input_schema"] for tool in TOOLS}


class ShopError(Exception):
    """A request the shop cannot carry out. The message explains why."""


class Shop:
    """One fresh copy of the shop. Use its tools through use()."""

    def __init__(self):
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        self.products = {item["product_id"]: item for item in data["products"]}
        self.customers = {item["customer_id"]: item for item in data["customers"]}
        self.orders = {item["order_id"]: item for item in data["orders"]}

    def use(self, name: str, tool_input: dict) -> tuple[str, bool]:
        """Run one tool. Return its result as JSON text, and whether it failed."""
        try:
            _check_input(name, tool_input)
            result = getattr(self, f"_{name}")(**tool_input)
        except ShopError as error:
            return json.dumps({"error": str(error)}), True
        return json.dumps(result), False

    # One method for each tool.

    def _find_customer(self, query: str) -> dict:
        wanted = query.strip().lower()
        if not wanted:
            raise ShopError("The query is empty.")
        found = [
            customer
            for customer in self.customers.values()
            if wanted in customer["name"].lower() or wanted in customer["email"].lower()
        ]
        return {"customers": found}

    def _list_orders(self, customer_id: str) -> dict:
        if customer_id not in self.customers:
            raise ShopError(f"There is no customer {customer_id}.")
        orders = [
            {
                "order_id": order["order_id"],
                "placed_at": order["placed_at"],
                "status": order["status"],
                "total": _dollars(_cents(order["total"])),
                "items": [self.products[i["product_id"]]["name"] for i in order["items"]],
            }
            for order in self.orders.values()
            if order["customer_id"] == customer_id
        ]
        return {"orders": orders}

    def _get_order(self, order_id: str) -> dict:
        order = self._order(order_id)
        items = []
        for line in order["items"]:
            product = self.products[line["product_id"]]
            items.append(
                {
                    "product_id": line["product_id"],
                    "name": product["name"],
                    "category": product["category"],
                    "quantity": line["quantity"],
                    "refunded_quantity": _refunded(order, line["product_id"]),
                    "unit_price": _dollars(_cents(line["unit_price"])),
                    "final_sale": product["final_sale"],
                    "cut_to_size": product["cut_to_size"],
                }
            )
        refunds = [
            refund
            | {
                "amount": _dollars(_cents(refund["amount"])),
                "fee": _dollars(_cents(refund["fee"])),
            }
            for refund in order["refunds"]
        ]
        money = {
            key: _dollars(_cents(order[key])) for key in ("shipping", "assembly_fee", "total")
        }
        shown = order | money | {"items": items, "refunds": refunds}
        if "cancellation" in order:  # Only canceled orders have this.
            shown["cancellation"] = {
                key: _dollars(_cents(value)) for key, value in order["cancellation"].items()
            }
        return shown

    def _search_products(self, query: str) -> dict:
        # Names are singular, so "lamps" is searched as "lamp".
        wanted = query.strip().lower().removesuffix("s")
        return {
            "products": [
                _shown_product(product)
                for product in self.products.values()
                if wanted in product["name"].lower() or wanted in product["category"]
            ]
        }

    def _get_product(self, product_id: str) -> dict:
        if product_id not in self.products:
            raise ShopError(f"There is no product {product_id}.")
        return _shown_product(self.products[product_id])

    def _cancel_order(self, order_id: str) -> dict:
        order = self._order(order_id)
        if order["status"] == "cancelled":
            raise ShopError("This order is already canceled.")
        if order["status"] != "processing":
            raise ShopError(
                f"This order is {order['status']}. It has left the warehouse and cannot be "
                "canceled."
            )
        if order["refunds"]:
            raise ShopError("This order already has a refund and cannot be canceled.")
        age = NOW - datetime.fromisoformat(order["placed_at"])
        if self._has_small_items(order) and age > timedelta(hours=2):
            raise ShopError(
                "Small items can only be canceled within 2 hours. They can be returned "
                "after delivery."
            )
        fee = 0
        if age > timedelta(hours=48):
            furniture = sum(
                _cents(line["unit_price"]) * line["quantity"]
                for line in order["items"]
                if self._is_furniture(line["product_id"])
            )
            fee = (furniture + 5) // 10  # 10%, rounded to the nearest cent.
        order["status"] = "cancelled"
        order["cancellation"] = {
            "fee": _plain(fee),
            "refund": _plain(_cents(order["total"]) - fee),
        }
        order["tracking"].append(
            {"time": f"{NOW:%Y-%m-%d %H:%M}", "event": "Order cancelled", "location": "Online"}
        )
        return {
            "order_id": order_id,
            "status": "cancelled",
            "cancellation_fee": _dollars(fee),
            "refund": _dollars(_cents(order["total"]) - fee),
        }

    def _refund_item(self, order_id: str, product_id: str, quantity: int, reason: str) -> dict:
        order = self._order(order_id)
        line = next((i for i in order["items"] if i["product_id"] == product_id), None)
        if line is None:
            raise ShopError(f"Product {product_id} is not on order {order_id}.")
        if order["status"] == "cancelled":
            raise ShopError("This order was canceled and already refunded.")
        left = line["quantity"] - _refunded(order, product_id)
        if quantity > left:
            raise ShopError(f"Only {left} of this item can still be refunded.")
        self._check_refund_allowed(order, self.products[product_id], reason)

        furniture = self._is_furniture(product_id)
        fee = 0
        already_charged = any(
            _cents(refund["fee"]) and self._is_furniture(refund["product_id"]) == furniture
            for refund in order["refunds"]
        )
        if reason == "changed_mind" and not already_charged:
            fee = FURNITURE_FEE if furniture else RETURN_SHIPPING
        value = _cents(line["unit_price"]) * quantity
        fee = min(fee, value)
        amount = value - fee
        # A lost order that is now fully refunded also gets its other charges back.
        if reason == "lost" and quantity == left:
            others = [i for i in order["items"] if i is not line]
            if all(_refunded(order, i["product_id"]) == i["quantity"] for i in others):
                amount += _cents(order["shipping"]) + _cents(order["assembly_fee"])
        order["refunds"].append(
            {
                "product_id": product_id,
                "quantity": quantity,
                "amount": _plain(amount),
                "fee": _plain(fee),
                "reason": reason,
                "date": TODAY.isoformat(),
            }
        )
        note = "Paid to the original payment method."
        if reason != "lost":
            note += " A returned item is refunded 5 to 10 business days after it reaches "
            note += "the warehouse."
        return {
            "order_id": order_id,
            "product_id": product_id,
            "quantity": quantity,
            "fee": _dollars(fee),
            "refund": _dollars(amount),
            "note": note,
        }

    def _change_address(
        self, order_id: str, street: str, city: str, state: str, zip: str
    ) -> dict:
        order = self._order(order_id)
        if order["status"] != "processing":
            raise ShopError(f"This order is {order['status']}, so its address cannot change.")
        age = NOW - datetime.fromisoformat(order["placed_at"])
        if self._has_small_items(order) and age > timedelta(hours=2):
            raise ShopError("Small items cannot be changed after 2 hours.")
        state = state.strip().upper()
        if not street.strip() or not city.strip():
            raise ShopError("The street and city must not be empty.")
        if state not in STATES:
            raise ShopError(f"{state!r} is not a US state code. The shop ships only to the US.")
        if len(zip) != 5 or not zip.isdecimal():
            raise ShopError("The ZIP code must be five digits.")
        has_furniture = any(self._is_furniture(i["product_id"]) for i in order["items"])
        if has_furniture and state in FURNITURE_DELIVERY_STATES_EXCLUDED:
            raise ShopError("Furniture cannot be delivered to Alaska or Hawaii.")
        order["address"] = {"street": street, "city": city, "state": state, "zip": zip}
        return {"order_id": order_id, "address": order["address"]}

    # Helpers.

    def _order(self, order_id: str) -> dict:
        if order_id not in self.orders:
            raise ShopError(f"There is no order {order_id}.")
        return self.orders[order_id]

    def _is_furniture(self, product_id: str) -> bool:
        return self.products[product_id]["category"] == "furniture"

    def _has_small_items(self, order: dict) -> bool:
        return not all(self._is_furniture(line["product_id"]) for line in order["items"])

    def _check_refund_allowed(self, order: dict, product: dict, reason: str) -> None:
        """Raise ShopError if the policy does not allow this refund."""
        if reason == "lost":
            if order["status"] != "shipped":
                raise ShopError(f"This order is {order['status']}, so it is not lost.")
            last = date.fromisoformat(order["tracking"][-1]["time"][:10])
            if _business_days_since(last) < 7:
                raise ShopError("The parcel is not lost: tracking moved within 7 business days.")
            return
        if order["status"] != "delivered":
            raise ShopError(
                f"This order is {order['status']}. Only delivered items can be refunded "
                "for this reason."
            )

        days = (TODAY - date.fromisoformat(order["delivered_on"])).days
        furniture = product["category"] == "furniture"
        # The longer holiday period is not needed here: on the shop's fixed date,
        # every order from that period is still within 45 days.
        in_window = days <= (14 if furniture else 45)

        if reason == "damaged":
            if days > 7:
                raise ShopError("Damage must be reported within 7 days of delivery.")
        elif reason == "faulty":
            # Furniture and lamps have a warranty; other items only the return period.
            warranty = {"furniture": 3 * 365, "lamp": 365}.get(product["category"])
            if not (days <= warranty if warranty else in_window):
                raise ShopError("The warranty or return period for this item has ended.")
        else:
            if reason == "changed_mind":
                if product["final_sale"]:
                    raise ShopError("Final Sale items cannot be returned.")
                if product["cut_to_size"]:
                    raise ShopError("Rugs cut to size cannot be returned.")
                if furniture and order["assembly_booked"]:
                    raise ShopError("Assembled furniture cannot be returned unless faulty.")
            if not in_window:
                raise ShopError("The return period for this item has ended.")


def _check_input(name: str, tool_input: dict) -> None:
    """Check a tool's name and inputs against its schema."""
    if name not in _SCHEMAS:
        raise ShopError(f"There is no tool called {name!r}.")
    if not isinstance(tool_input, dict):
        raise ShopError("The input must be an object.")
    properties = _SCHEMAS[name]["properties"]
    missing = [key for key in properties if key not in tool_input]
    if missing:
        raise ShopError(f"Missing input: {', '.join(missing)}.")
    extra = [key for key in tool_input if key not in properties]
    if extra:
        raise ShopError(f"Unknown input: {', '.join(extra)}.")
    for key, rule in properties.items():
        value = tool_input[key]
        if rule["type"] == "string" and not isinstance(value, str):
            raise ShopError(f"{key} must be text.")
        # type() is used because True and False also count as whole numbers in Python.
        if rule["type"] == "integer" and (type(value) is not int or value < 1):
            raise ShopError(f"{key} must be a whole number of at least 1.")
        if "enum" in rule and value not in rule["enum"]:
            raise ShopError(f"{key} must be one of: {', '.join(rule['enum'])}.")


def _cents(amount: str) -> int:
    """Turn stored text such as "7.95" into whole cents, so that sums are exact."""
    return int(Decimal(amount) * 100)


def _plain(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _dollars(cents: int) -> str:
    return f"${_plain(cents)}"


def _refunded(order: dict, product_id: str) -> int:
    return sum(r["quantity"] for r in order["refunds"] if r["product_id"] == product_id)


def _shown_product(product: dict) -> dict:
    return product | {"price": _dollars(_cents(product["price"]))}


def _business_days_since(day: date) -> int:
    """Count the weekdays after the given day, up to and including today."""
    days = (day + timedelta(days=n) for n in range(1, (TODAY - day).days + 1))
    return sum(d.weekday() < 5 for d in days)
