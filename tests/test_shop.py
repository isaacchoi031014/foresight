import json
from datetime import datetime

import pytest

from test_app import shop
from test_app.shop import TOOLS, Shop

ADDRESS = {"street": "1 New Road", "city": "Mesa", "state": "AZ", "zip": "85201"}


def use(target, name, **tool_input):
    """Use a tool and return its result and whether it failed."""
    text, is_error = target.use(name, tool_input)
    return json.loads(text), is_error


def refund(target, order, product, quantity=1, reason="changed_mind"):
    return use(
        target,
        "refund_item",
        order_id=order,
        product_id=product,
        quantity=quantity,
        reason=reason,
    )


def test_tool_definitions():
    assert len({tool["name"] for tool in TOOLS}) == len(TOOLS) == 8
    for tool in TOOLS:
        schema = tool["input_schema"]
        assert tool["description"]
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])
        assert "strict" not in tool
        assert hasattr(Shop, f"_{tool['name']}")


def test_data_is_consistent():
    data = json.loads(shop.DATA_FILE.read_text(encoding="utf-8"))
    products = {p["product_id"]: p for p in data["products"]}
    customers = {c["customer_id"]: c for c in data["customers"]}
    orders = data["orders"]
    assert (len(products), len(customers), len(orders)) == (18, 14, 35)
    assert all(c["email"].endswith(".example") for c in customers.values())
    assert all(c["phone"].startswith("555-01") for c in customers.values())
    assert [o["order_id"] for o in orders] == sorted({o["order_id"] for o in orders})
    assert {o["customer_id"] for o in orders} == set(customers)

    for order in orders:
        lines = [(products[i["product_id"]], i) for i in order["items"]]
        assert all(i["unit_price"] == p["price"] for p, i in lines)
        small = sum(
            shop._cents(i["unit_price"]) * i["quantity"]
            for p, i in lines
            if p["category"] != "furniture"
        )
        furniture = any(p["category"] == "furniture" for p, _ in lines)
        shipping = 8900 if furniture else 0
        if small and order["express"]:
            shipping += 1995
        elif 0 < small < 7500:
            shipping += 795
        assembly = 6000 if order["assembly_booked"] else 0
        assert furniture or not assembly
        goods = sum(shop._cents(i["unit_price"]) * i["quantity"] for _, i in lines)
        assert shop._cents(order["shipping"]) == shipping
        assert shop._cents(order["assembly_fee"]) == assembly
        assert shop._cents(order["total"]) == goods + shipping + assembly

        times = [event["time"] for event in order["tracking"]]
        assert times == sorted(times)
        assert times[0] == order["placed_at"]
        assert datetime.fromisoformat(times[-1]) <= shop.NOW
        events = [event["event"] for event in order["tracking"]]
        status = order["status"]
        assert (events[-1] == "Delivered") == (status == "delivered")
        assert (events[-1] == "Order cancelled") == (status == "cancelled")
        assert ("Left warehouse" in events) == (status in ("shipped", "delivered"))
        delivered = times[-1][:10] if status == "delivered" else None
        assert order["delivered_on"] == delivered
        assert ("cancellation" in order) == (status == "cancelled")
        if status == "cancelled":
            assert order["cancellation"] == {"fee": "0.00", "refund": order["total"]}
        for given in order["refunds"]:
            assert status == "delivered" and order["delivered_on"] <= given["date"]


def test_reading_tools():
    target = Shop()
    found, _ = use(target, "find_customer", query="becker")
    assert [c["customer_id"] for c in found["customers"]] == ["C-04", "C-10"]
    by_email, _ = use(target, "find_customer", query="MEI.LIN@mail.example")
    assert by_email["customers"][0]["name"] == "Mei Lin"
    assert use(target, "find_customer", query="nobody") == ({"customers": []}, False)
    listed, _ = use(target, "list_orders", customer_id="C-09")
    assert [o["order_id"] for o in listed["orders"]] == ["MP-1024"]
    order, _ = use(target, "get_order", order_id="MP-1012")
    assert order["total"] == "$498.00"
    assert order["refunds"][0]["amount"] == "$29.05"
    lamps, _ = use(target, "search_products", query="lamp")
    assert [p["product_id"] for p in lamps["products"]] == ["P-08", "P-09", "P-10"]
    assert use(target, "get_product", product_id="P-06")[0]["stock"] == 0


@pytest.mark.parametrize(
    ("name", "tool_input", "message"),
    [
        ("delete_order", {}, "no tool"),
        ("get_order", {}, "Missing"),
        ("get_order", {"order_id": "MP-1001", "extra": 1}, "Unknown input"),
        ("get_order", {"order_id": 1001}, "must be text"),
        ("get_order", "MP-1001", "object"),
        ("get_order", {"order_id": "MP-9999"}, "no order"),
        ("list_orders", {"customer_id": "C-99"}, "no customer"),
        ("get_product", {"product_id": "P-99"}, "no product"),
        ("find_customer", {"query": "  "}, "empty"),
    ]
    + [
        (
            "refund_item",
            {"order_id": "MP-1012", "product_id": "P-14", "quantity": q, "reason": r},
            message,
        )
        for q, r, message in [
            (0, "damaged", "whole number"),
            (True, "damaged", "whole number"),
            ("1", "damaged", "whole number"),
            (1, "bored", "one of"),
        ]
    ],
)
def test_bad_input_is_an_error_not_a_crash(name, tool_input, message):
    text, is_error = Shop().use(name, tool_input)
    assert is_error
    assert message in json.loads(text)["error"]


@pytest.mark.parametrize(
    ("order", "product", "fee", "back"),
    [
        ("MP-1030", "P-01", "$54.90", "$583.10"),  # Furniture after 48 hours: 10% fee.
        ("MP-1032", "P-05", "$0.00", "$738.00"),  # Furniture within 48 hours.
        ("MP-1034", "P-16", "$0.00", "$79.95"),  # Small item within 2 hours.
    ],
)
def test_cancel(order, product, fee, back):
    target = Shop()
    result, is_error = use(target, "cancel_order", order_id=order)
    assert not is_error
    assert (result["cancellation_fee"], result["refund"]) == (fee, back)
    shown = use(target, "get_order", order_id=order)[0]
    assert shown["status"] == "cancelled"
    assert shown["cancellation"] == {"fee": fee, "refund": back}
    assert use(target, "cancel_order", order_id=order)[1]
    assert "was canceled" in refund(target, order, product, reason="damaged")[0]["error"]


@pytest.mark.parametrize(
    ("order", "message"),
    [
        ("MP-1033", "within 2 hours"),
        ("MP-1023", "left the warehouse"),  # Shipped furniture.
        ("MP-1001", "left the warehouse"),  # Delivered.
        ("MP-1020", "already canceled"),
    ],
)
def test_cancel_refused(order, message):
    target = Shop()
    before = use(target, "get_order", order_id=order)
    result, is_error = use(target, "cancel_order", order_id=order)
    assert is_error and message in result["error"]
    assert use(target, "get_order", order_id=order) == before


@pytest.mark.parametrize(
    ("order", "product", "reason", "fee", "amount"),
    [
        ("MP-1009", "P-15", "changed_mind", "$6.95", "$29.05"),
        ("MP-1015", "P-06", "changed_mind", "$89.00", "$70.00"),
        ("MP-1014", "P-01", "damaged", "$0.00", "$549.00"),
        ("MP-1018", "P-08", "faulty", "$0.00", "$119.00"),
        ("MP-1013", "P-05", "faulty", "$0.00", "$649.00"),  # Assembled, but faulty.
        ("MP-1005", "P-01", "faulty", "$0.00", "$549.00"),  # Past 14 days, under warranty.
        ("MP-1027", "P-18", "wrong_item", "$0.00", "$42.00"),
    ],
)
def test_refund_allowed(order, product, reason, fee, amount):
    result, is_error = refund(Shop(), order, product, reason=reason)
    assert not is_error, result
    assert (result["fee"], result["refund"]) == (fee, amount)


@pytest.mark.parametrize(
    ("order", "product", "reason", "message"),
    [
        ("MP-1001", "P-14", "changed_mind", "return period"),
        ("MP-1005", "P-01", "changed_mind", "return period"),  # Furniture after 14 days.
        ("MP-1005", "P-01", "damaged", "within 7 days"),
        ("MP-1005", "P-01", "wrong_item", "return period"),
        ("MP-1001", "P-14", "faulty", "has ended"),
        ("MP-1011", "P-07", "changed_mind", "Final Sale"),
        ("MP-1027", "P-10", "changed_mind", "Final Sale"),
        ("MP-1003", "P-13", "changed_mind", "cut to size"),
        ("MP-1013", "P-05", "changed_mind", "Assembled"),
        ("MP-1029", "P-14", "changed_mind", "Only delivered"),
        ("MP-1029", "P-14", "lost", "not lost"),
        ("MP-1001", "P-14", "lost", "not lost"),
        ("MP-1001", "P-05", "damaged", "not on order"),
    ],
)
def test_refund_refused_and_changes_nothing(order, product, reason, message):
    target = Shop()
    before = use(target, "get_order", order_id=order)
    result, is_error = refund(target, order, product, reason=reason)
    assert is_error and message in result["error"]
    assert use(target, "get_order", order_id=order) == before


def test_no_double_refunds_and_one_fee_per_order():
    target = Shop()
    # One of the two mug sets on this order was refunded earlier, with the fee.
    assert "Only 1" in refund(target, "MP-1012", "P-15", 2)[0]["error"]
    assert refund(target, "MP-1012", "P-15")[0]["fee"] == "$0.00"
    assert "Only 0" in refund(target, "MP-1012", "P-15")[0]["error"]
    assert refund(target, "MP-1015", "P-06")[0]["fee"] == "$89.00"
    assert refund(target, "MP-1015", "P-06")[0]["refund"] == "$159.00"


def test_lost_parcel_refunds_everything():
    target = Shop()
    assert refund(target, "MP-1016", "P-08", reason="lost")[0]["refund"] == "$119.00"
    assert refund(target, "MP-1016", "P-09", reason="lost")[0]["refund"] == "$64.00"


def test_lost_order_also_returns_shipping_and_assembly():
    target = Shop()
    target.orders["MP-1016"] |= {"shipping": "7.95", "assembly_fee": "60.00"}
    assert refund(target, "MP-1016", "P-08", reason="lost")[0]["refund"] == "$119.00"
    result = refund(target, "MP-1016", "P-09", reason="lost")[0]
    assert result["refund"] == "$131.95"
    assert "warehouse" not in result["note"]


@pytest.mark.parametrize(
    ("placed_at", "fee"),
    [("2026-12-13 12:00", "$0.00"), ("2026-12-13 11:59", "$31.90")],
)
def test_cancellation_fee_starts_after_48_hours(placed_at, fee):
    target = Shop()
    target.orders["MP-1031"]["placed_at"] = placed_at
    assert use(target, "cancel_order", order_id="MP-1031")[0]["cancellation_fee"] == fee


@pytest.mark.parametrize(
    ("placed_at", "allowed"), [("2026-12-15 10:00", True), ("2026-12-15 09:59", False)]
)
def test_small_items_can_be_canceled_for_2_hours(placed_at, allowed):
    target = Shop()
    target.orders["MP-1034"]["placed_at"] = placed_at
    assert use(target, "cancel_order", order_id="MP-1034")[1] != allowed


@pytest.mark.parametrize(
    ("order", "product", "reason", "delivered_on", "allowed"),
    [
        ("MP-1014", "P-01", "damaged", "2026-12-08", True),  # 7 days.
        ("MP-1014", "P-01", "damaged", "2026-12-07", False),
        ("MP-1014", "P-01", "changed_mind", "2026-12-01", True),  # 14 days.
        ("MP-1014", "P-01", "changed_mind", "2026-11-30", False),
        ("MP-1001", "P-14", "changed_mind", "2026-10-31", True),  # 45 days.
        ("MP-1001", "P-14", "changed_mind", "2026-10-30", False),
        ("MP-1018", "P-08", "faulty", "2025-12-15", True),  # A lamp's 1-year warranty.
        ("MP-1018", "P-08", "faulty", "2025-12-14", False),
    ],
)
def test_return_period_limits(order, product, reason, delivered_on, allowed):
    target = Shop()
    target.orders[order]["delivered_on"] = delivered_on
    assert refund(target, order, product, reason=reason)[1] != allowed


@pytest.mark.parametrize(("last_moved", "lost"), [("2026-12-04", True), ("2026-12-07", False)])
def test_lost_after_7_business_days(last_moved, lost):
    target = Shop()
    target.orders["MP-1016"]["tracking"][-1]["time"] = f"{last_moved} 14:30"
    assert refund(target, "MP-1016", "P-08", reason="lost")[1] != lost


def test_change_address():
    target = Shop()
    result, is_error = use(target, "change_address", order_id="MP-1035", **ADDRESS)
    assert not is_error and result["address"] == ADDRESS
    assert use(target, "get_order", order_id="MP-1035")[0]["address"] == ADDRESS


@pytest.mark.parametrize(
    ("order", "change", "message"),
    [
        ("MP-1032", {"state": "AK"}, "Alaska"),
        ("MP-1032", {"state": "HI"}, "Alaska"),
        ("MP-1032", {"state": "ON"}, "US state"),
        ("MP-1032", {"zip": "123"}, "five digits"),
        ("MP-1032", {"city": " "}, "empty"),
        ("MP-1033", {}, "after 2 hours"),
        ("MP-1023", {}, "shipped"),
    ],
)
def test_change_address_refused(order, change, message):
    target = Shop()
    before = use(target, "get_order", order_id=order)
    result, is_error = use(target, "change_address", order_id=order, **ADDRESS | change)
    assert is_error and message in result["error"]
    assert use(target, "get_order", order_id=order) == before


@pytest.mark.parametrize("query", ["Birch Nightstand", "Birch Nightstands", "birch nightstands "])
def test_search_accepts_plurals(query):
    products = use(Shop(), "search_products", query=query)[0]["products"]
    assert [product["name"] for product in products] == ["Birch Nightstand"]


def test_every_shop_starts_the_same_and_the_file_is_untouched():
    data = shop.DATA_FILE.read_bytes()
    first = Shop().use("get_order", {"order_id": "MP-1032"})
    changed = Shop()
    changed.use("cancel_order", {"order_id": "MP-1032"})
    assert changed.use("get_order", {"order_id": "MP-1032"}) != first
    assert Shop().use("get_order", {"order_id": "MP-1032"}) == first
    assert shop.DATA_FILE.read_bytes() == data
