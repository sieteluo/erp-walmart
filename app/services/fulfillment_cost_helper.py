from __future__ import annotations


class FulfillmentCostHelper:
    @classmethod
    def base_cost_sql(cls, sku_alias: str = "s") -> str:
        return f"""
            MAX(
                COALESCE({sku_alias}.base_cost_usd,
                    COALESCE({sku_alias}.total_cost_usd, 0)
                    - COALESCE({sku_alias}.wfs_fee_usd, 0)
                    - COALESCE({sku_alias}.seller_tail_shipping_usd, 0)
                ),
                0
            )
        """

    @classmethod
    def wfs_total_cost_sql(cls, sku_alias: str = "s") -> str:
        return f"COALESCE({sku_alias}.wfs_total_cost_usd, COALESCE({sku_alias}.total_cost_usd, 0))"

    @staticmethod
    def seller_fulfilled_condition(order_alias: str = "o") -> str:
        return f"LOWER(REPLACE(COALESCE({order_alias}.order_type, ''), ' ', '')) = 'sellerfulfilled'"

    @staticmethod
    def wfs_fulfilled_condition(order_alias: str = "o") -> str:
        return f"LOWER(REPLACE(COALESCE({order_alias}.order_type, ''), ' ', '')) = 'wfsfulfilled'"

    @classmethod
    def base_unit_cost_sql(cls, order_alias: str = "o", sku_alias: str = "s") -> str:
        seller_fulfilled = cls.seller_fulfilled_condition(order_alias)
        base_cost = cls.base_cost_sql(sku_alias)
        wfs_total_cost = cls.wfs_total_cost_sql(sku_alias)
        return f"""
            CASE
                WHEN {seller_fulfilled} THEN {base_cost}
                ELSE
                    {wfs_total_cost}
            END
        """

    @classmethod
    def allocated_tail_shipping_sql(cls, order_alias: str = "o", item_alias: str = "i") -> str:
        seller_fulfilled = cls.seller_fulfilled_condition(order_alias)
        return f"""
            CASE
                WHEN {seller_fulfilled}
                 AND COALESCE({order_alias}.seller_tail_shipping_usd, 0) > 0 THEN
                    CASE
                        WHEN COALESCE({order_alias}.order_total_amount, 0) <> 0 THEN
                            COALESCE({order_alias}.seller_tail_shipping_usd, 0)
                            * COALESCE({item_alias}.item_amount, 0)
                            / COALESCE({order_alias}.order_total_amount, 0)
                        ELSE 0
                    END
                ELSE 0
            END
        """

    @classmethod
    def default_tail_shipping_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        seller_fulfilled = cls.seller_fulfilled_condition(order_alias)
        return f"""
            CASE
                WHEN {seller_fulfilled}
                 AND COALESCE({order_alias}.seller_tail_shipping_usd, 0) <= 0 THEN
                    COALESCE({item_alias}.quantity, 0) * COALESCE({sku_alias}.seller_tail_shipping_usd, 0)
                ELSE 0
            END
        """

    @classmethod
    def line_total_cost_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        base_unit_cost = cls.base_unit_cost_sql(order_alias, sku_alias)
        tail_shipping = cls.allocated_tail_shipping_sql(order_alias, item_alias)
        default_tail_shipping = cls.default_tail_shipping_sql(order_alias, item_alias, sku_alias)
        return f"""
            (
                COALESCE({item_alias}.quantity, 0) * ({base_unit_cost})
                + ({tail_shipping})
                + ({default_tail_shipping})
            )
        """

    @classmethod
    def display_unit_total_cost_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        line_total_cost = cls.line_total_cost_sql(order_alias, item_alias, sku_alias)
        base_unit_cost = cls.base_unit_cost_sql(order_alias, sku_alias)
        return f"""
            CASE
                WHEN COALESCE({item_alias}.quantity, 0) > 0 THEN
                    ({line_total_cost}) / COALESCE({item_alias}.quantity, 0)
                ELSE
                    ({base_unit_cost})
            END
        """

    @classmethod
    def estimated_profit_usd_sql(
        cls,
        cancelled_sql: str,
        order_alias: str = "o",
        item_alias: str = "i",
        sku_alias: str = "s",
    ) -> str:
        line_total_cost = cls.line_total_cost_sql(order_alias, item_alias, sku_alias)
        return f"""
            CASE
                WHEN {cancelled_sql} THEN 0
                WHEN ({line_total_cost}) > 0 THEN
                    COALESCE({item_alias}.item_amount, 0)
                    - ({line_total_cost})
                    - COALESCE({item_alias}.ad_cost, 0)
                ELSE
                    (
                        COALESCE({sku_alias}.net_profit_rmb, 0) * COALESCE({item_alias}.quantity, 0)
                    ) / COALESCE(NULLIF({sku_alias}.exchange_rate, 0), 7)
            END
        """

    @classmethod
    def estimated_profit_rmb_sql(
        cls,
        cancelled_sql: str,
        order_alias: str = "o",
        item_alias: str = "i",
        sku_alias: str = "s",
    ) -> str:
        estimated_profit = cls.estimated_profit_usd_sql(cancelled_sql, order_alias, item_alias, sku_alias)
        line_total_cost = cls.line_total_cost_sql(order_alias, item_alias, sku_alias)
        return f"""
            CASE
                WHEN {cancelled_sql} THEN 0
                WHEN ({line_total_cost}) > 0 THEN
                    ({estimated_profit}) * COALESCE(NULLIF({sku_alias}.exchange_rate, 0), 7)
                ELSE
                    COALESCE({sku_alias}.net_profit_rmb, 0) * COALESCE({item_alias}.quantity, 0)
            END
        """

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(value)
        except Exception:
            return 0.0

    @staticmethod
    def is_seller_fulfilled(order_type: str) -> bool:
        return str(order_type or "").replace(" ", "").strip().lower() == "sellerfulfilled"

    @classmethod
    def base_unit_cost(cls, row: dict) -> float:
        total_cost = cls._safe_float(row.get("total_cost_usd"))
        base_cost = cls._safe_float(row.get("base_cost_usd"))
        seller_tail = cls._safe_float(row.get("sku_seller_tail_shipping_usd", row.get("seller_tail_shipping_usd")))
        wfs_fee = cls._safe_float(row.get("wfs_fee_usd"))
        if cls.is_seller_fulfilled(str(row.get("order_type", "") or "")):
            if base_cost > 0:
                return base_cost
            return max(total_cost - wfs_fee - seller_tail, 0.0)
        wfs_total = cls._safe_float(row.get("wfs_total_cost_usd"))
        return wfs_total if wfs_total > 0 else total_cost

    @classmethod
    def allocated_tail_shipping(cls, row: dict) -> float:
        if not cls.is_seller_fulfilled(str(row.get("order_type", "") or "")):
            return 0.0
        seller_tail_shipping = cls._safe_float(row.get("seller_tail_shipping_usd"))
        if seller_tail_shipping <= 0:
            return 0.0
        order_total_amount = cls._safe_float(row.get("order_total_amount"))
        item_amount = cls._safe_float(row.get("item_amount"))
        if order_total_amount == 0:
            return 0.0
        return seller_tail_shipping * item_amount / order_total_amount

    @classmethod
    def default_tail_shipping(cls, row: dict) -> float:
        if not cls.is_seller_fulfilled(str(row.get("order_type", "") or "")):
            return 0.0
        if cls._safe_float(row.get("seller_tail_shipping_usd")) > 0:
            return 0.0
        quantity = cls._safe_float(row.get("quantity"))
        sku_tail_shipping = cls._safe_float(row.get("sku_seller_tail_shipping_usd"))
        return quantity * sku_tail_shipping

    @classmethod
    def line_total_cost(cls, row: dict) -> float:
        quantity = cls._safe_float(row.get("quantity"))
        return (
            quantity * cls.base_unit_cost(row)
            + cls.allocated_tail_shipping(row)
            + cls.default_tail_shipping(row)
        )

    @classmethod
    def display_unit_total_cost(cls, row: dict) -> float:
        quantity = cls._safe_float(row.get("quantity"))
        if quantity > 0:
            return cls.line_total_cost(row) / quantity
        return cls.base_unit_cost(row)

    @classmethod
    def estimated_profit_before_ads(cls, row: dict, include_ad_cost: bool = True) -> float:
        item_amount = cls._safe_float(row.get("item_amount"))
        ad_cost = cls._safe_float(row.get("ad_cost")) if include_ad_cost else 0.0
        line_total_cost = cls.line_total_cost(row)
        if line_total_cost > 0:
            return item_amount - line_total_cost - ad_cost
        return 0.0
