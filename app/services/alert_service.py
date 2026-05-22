from __future__ import annotations

import json
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path

import config.settings as settings
from app.models.db import get_connection
from app.services.dashboard_service import DashboardService
from app.ui.order_row_style_helper import is_order_overdue_without_tracking


class AlertService:
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"

    DEFAULT_CONFIG = {
        "change_rules": {
            "orders_drop": {
                "baseline_min": 5,
                "trigger_ratio": 0.65,
                "high_ratio": 0.5,
            },
            "gmv_drop": {
                "baseline_min": 100,
                "trigger_ratio": 0.7,
                "high_ratio": 0.5,
            },
            "tacos_spike": {
                "baseline_min": 0.08,
                "trigger_ratio": 1.35,
                "high_ratio": 1.6,
                "min_abs_delta": 0.03,
            },
            "ad_dependency_spike": {
                "baseline_min": 0.12,
                "trigger_ratio": 1.3,
                "min_abs_delta": 0.05,
            },
            "moving_rate_drop": {
                "baseline_min": 0.10,
                "trigger_ratio": 0.75,
                "min_abs_delta": 0.05,
            },
            "oos_risk_spike": {
                "min_current": 5,
                "trigger_abs_increase": 3,
                "trigger_ratio": 1.3,
                "high_abs_increase": 6,
                "high_ratio": 1.6,
                "high_min_current": 10,
            },
            "high_stock_spike": {
                "min_current": 8,
                "trigger_abs_increase": 5,
                "trigger_ratio": 1.25,
                "low_severity_max": 15,
            },
        },
        "operational_rules": {
            "overdue_tracking": {
                "enabled": True,
                "medium_min": 1,
                "high_min": 5,
            },
            "recent_exception_orders": {
                "enabled": True,
                "lookback_days": 3,
                "medium_min": 1,
                "high_min": 5,
            },
            "current_oos_risk": {
                "enabled": True,
                "medium_min": 12,
                "high_min": 20,
            },
            "no_movement_with_stock": {
                "enabled": True,
                "medium_min": 15,
                "high_min": 30,
            },
        },
    }

    def __init__(self) -> None:
        self.dashboard_service = DashboardService()

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(value)
        except Exception:
            return 0.0

    @staticmethod
    def _safe_int(value) -> int:
        try:
            return int(float(value or 0))
        except Exception:
            return 0

    @staticmethod
    def _avg(rows: list[dict], key: str) -> float:
        values = [float(row.get(key) or 0) for row in rows]
        return sum(values) / len(values) if values else 0.0

    @classmethod
    def _severity_rank(cls, value: str) -> int:
        mapping = {cls.HIGH: 0, cls.MEDIUM: 1, cls.LOW: 2}
        return mapping.get(str(value or "").strip().lower(), 9)

    @staticmethod
    def _store_code(store_scope: str) -> str:
        text = str(store_scope or "").strip()
        return "" if not text or text == DashboardService.ALL_STORES else text

    @classmethod
    def _merge_defaults(cls, base: dict, incoming: dict) -> dict:
        merged = deepcopy(base)
        for key, value in (incoming or {}).items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = cls._merge_defaults(merged[key], value)
            else:
                merged[key] = value
        return merged

    @staticmethod
    def _config_path() -> Path:
        return Path(settings.ALERT_CONFIG_PATH)

    def load_config(self) -> dict:
        path = self._config_path()
        if not path.exists():
            config = deepcopy(self.DEFAULT_CONFIG)
            self.save_config(config)
            return config

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        config = self._merge_defaults(self.DEFAULT_CONFIG, data if isinstance(data, dict) else {})
        if config != data:
            self.save_config(config)
        return config

    def save_config(self, config: dict) -> None:
        normalized = self._merge_defaults(self.DEFAULT_CONFIG, config if isinstance(config, dict) else {})
        path = self._config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(normalized, f, ensure_ascii=False, indent=2)

    def _make_alert(
        self,
        severity: str,
        category: str,
        title: str,
        signal: str,
        action: str,
        current_value=None,
        baseline_value=None,
        change_pct=None,
    ) -> dict:
        return {
            "severity": severity,
            "category": category,
            "title": title,
            "signal": signal,
            "action": action,
            "current_value": current_value,
            "baseline_value": baseline_value,
            "change_pct": change_pct,
        }

    def _recent_daily_rows(self, store_scope: str) -> list[dict]:
        rows = list(self.dashboard_service.get_daily_metrics(store_scope=store_scope, days=15) or [])
        rows.sort(key=lambda item: str(item.get("date", "")))
        return rows

    def _completed_anchor_rows(self, store_scope: str) -> tuple[dict | None, list[dict]]:
        rows = self._recent_daily_rows(store_scope)
        if not rows:
            return None, []
        today_text = self.dashboard_service._date_text(self.dashboard_service._today())
        completed_rows = [row for row in rows if str(row.get("date", "")) < today_text]
        if not completed_rows:
            completed_rows = rows[:-1] if len(rows) > 1 else rows
        if not completed_rows:
            return None, []
        latest = completed_rows[-1]
        baseline = completed_rows[-8:-1] if len(completed_rows) >= 8 else completed_rows[:-1]
        return latest, baseline

    def _build_change_alerts(self, store_scope: str, config: dict) -> list[dict]:
        latest, baseline_rows = self._completed_anchor_rows(store_scope)
        if not latest or not baseline_rows:
            return []

        rules = dict(config.get("change_rules", {}) or {})
        alerts: list[dict] = []
        latest_date = str(latest.get("date", "") or "")

        orders_rule = dict(rules.get("orders_drop", {}) or {})
        order_baseline = self._avg(baseline_rows, "orders")
        latest_orders = self._safe_int(latest.get("orders"))
        if (
            order_baseline >= self._safe_float(orders_rule.get("baseline_min"))
            and latest_orders <= order_baseline * self._safe_float(orders_rule.get("trigger_ratio"))
        ):
            change_pct = (latest_orders - order_baseline) / order_baseline
            severity = self.HIGH if latest_orders <= order_baseline * self._safe_float(orders_rule.get("high_ratio")) else self.MEDIUM
            alerts.append(
                self._make_alert(
                    severity=severity,
                    category="sales",
                    title="订单量异常下滑",
                    signal=f"{latest_date} 订单 {latest_orders}，较前7日均值 {order_baseline:.1f} 下降 {abs(change_pct):.1%}",
                    action="优先检查流量、断货、价格和广告是否同步走弱。",
                    current_value=latest_orders,
                    baseline_value=round(order_baseline, 2),
                    change_pct=round(change_pct, 4),
                )
            )

        gmv_rule = dict(rules.get("gmv_drop", {}) or {})
        gmv_baseline = self._avg(baseline_rows, "gmv")
        latest_gmv = self._safe_float(latest.get("gmv"))
        if (
            gmv_baseline >= self._safe_float(gmv_rule.get("baseline_min"))
            and latest_gmv <= gmv_baseline * self._safe_float(gmv_rule.get("trigger_ratio"))
        ):
            change_pct = (latest_gmv - gmv_baseline) / gmv_baseline
            severity = self.HIGH if latest_gmv <= gmv_baseline * self._safe_float(gmv_rule.get("high_ratio")) else self.MEDIUM
            alerts.append(
                self._make_alert(
                    severity=severity,
                    category="sales",
                    title="GMV 异常下滑",
                    signal=f"{latest_date} GMV ${latest_gmv:,.2f}，较前7日均值 ${gmv_baseline:,.2f} 下降 {abs(change_pct):.1%}",
                    action="检查核心 SKU 出单、退款取消、广告承接和库存断档。",
                    current_value=round(latest_gmv, 2),
                    baseline_value=round(gmv_baseline, 2),
                    change_pct=round(change_pct, 4),
                )
            )

        tacos_rule = dict(rules.get("tacos_spike", {}) or {})
        tacos_baseline = self._avg(baseline_rows, "tacos")
        latest_tacos = latest.get("tacos")
        latest_tacos_value = None if latest_tacos in (None, "") else self._safe_float(latest_tacos)
        if (
            latest_tacos_value is not None
            and tacos_baseline >= self._safe_float(tacos_rule.get("baseline_min"))
            and latest_tacos_value >= tacos_baseline * self._safe_float(tacos_rule.get("trigger_ratio"))
            and latest_tacos_value - tacos_baseline >= self._safe_float(tacos_rule.get("min_abs_delta"))
        ):
            change_pct = (latest_tacos_value - tacos_baseline) / tacos_baseline
            severity = self.HIGH if latest_tacos_value >= tacos_baseline * self._safe_float(tacos_rule.get("high_ratio")) else self.MEDIUM
            alerts.append(
                self._make_alert(
                    severity=severity,
                    category="ads",
                    title="TACOS 异常抬升",
                    signal=f"{latest_date} TACOS {latest_tacos_value:.1%}，较前7日均值 {tacos_baseline:.1%} 抬升 {change_pct:.1%}",
                    action="检查高花费低转化广告、自然单下滑和预算错配。",
                    current_value=round(latest_tacos_value, 4),
                    baseline_value=round(tacos_baseline, 4),
                    change_pct=round(change_pct, 4),
                )
            )

        ad_dependency_rule = dict(rules.get("ad_dependency_spike", {}) or {})
        ad_dependency_baseline = self._avg(baseline_rows, "ad_dependency_rate")
        latest_ad_dependency = latest.get("ad_dependency_rate")
        latest_ad_dependency_value = None if latest_ad_dependency in (None, "") else self._safe_float(latest_ad_dependency)
        if (
            latest_ad_dependency_value is not None
            and ad_dependency_baseline >= self._safe_float(ad_dependency_rule.get("baseline_min"))
            and latest_ad_dependency_value >= ad_dependency_baseline * self._safe_float(ad_dependency_rule.get("trigger_ratio"))
            and latest_ad_dependency_value - ad_dependency_baseline >= self._safe_float(ad_dependency_rule.get("min_abs_delta"))
        ):
            change_pct = (latest_ad_dependency_value - ad_dependency_baseline) / ad_dependency_baseline
            alerts.append(
                self._make_alert(
                    severity=self.MEDIUM,
                    category="ads",
                    title="广告依赖度上升",
                    signal=f"{latest_date} 广告依赖度 {latest_ad_dependency_value:.1%}，较前7日均值 {ad_dependency_baseline:.1%} 提高 {change_pct:.1%}",
                    action="复核自然单占比和广告承接质量，避免广告一停销量就掉。",
                    current_value=round(latest_ad_dependency_value, 4),
                    baseline_value=round(ad_dependency_baseline, 4),
                    change_pct=round(change_pct, 4),
                )
            )

        moving_rule = dict(rules.get("moving_rate_drop", {}) or {})
        move_baseline = self._avg(baseline_rows, "moving_rate")
        latest_move = latest.get("moving_rate")
        latest_move_value = None if latest_move in (None, "") else self._safe_float(latest_move)
        if (
            latest_move_value is not None
            and move_baseline >= self._safe_float(moving_rule.get("baseline_min"))
            and latest_move_value <= move_baseline * self._safe_float(moving_rule.get("trigger_ratio"))
            and move_baseline - latest_move_value >= self._safe_float(moving_rule.get("min_abs_delta"))
        ):
            change_pct = (latest_move_value - move_baseline) / move_baseline
            alerts.append(
                self._make_alert(
                    severity=self.MEDIUM,
                    category="inventory",
                    title="动销率下滑",
                    signal=f"{latest_date} SKU 动销率 {latest_move_value:.1%}，较前7日均值 {move_baseline:.1%} 下降 {abs(change_pct):.1%}",
                    action="检查是否有断货、广告收缩或大批 SKU 停止出单。",
                    current_value=round(latest_move_value, 4),
                    baseline_value=round(move_baseline, 4),
                    change_pct=round(change_pct, 4),
                )
            )

        oos_rule = dict(rules.get("oos_risk_spike", {}) or {})
        oos_baseline = self._avg(baseline_rows, "oos_risk_sku_count")
        latest_oos = self._safe_int(latest.get("oos_risk_sku_count"))
        if (
            latest_oos >= self._safe_float(oos_rule.get("min_current"))
            and latest_oos >= max(
                oos_baseline + self._safe_float(oos_rule.get("trigger_abs_increase")),
                oos_baseline * self._safe_float(oos_rule.get("trigger_ratio")),
            )
        ):
            change_pct = ((latest_oos - oos_baseline) / oos_baseline) if oos_baseline > 0 else None
            severity = self.HIGH if latest_oos >= max(
                oos_baseline + self._safe_float(oos_rule.get("high_abs_increase")),
                oos_baseline * self._safe_float(oos_rule.get("high_ratio")),
                self._safe_float(oos_rule.get("high_min_current")),
            ) else self.MEDIUM
            signal = f"{latest_date} 断货风险 SKU {latest_oos} 个，前7日均值 {oos_baseline:.1f} 个"
            if change_pct is not None:
                signal += f"，增加 {change_pct:.1%}"
            alerts.append(
                self._make_alert(
                    severity=severity,
                    category="inventory",
                    title="断货风险上升",
                    signal=signal,
                    action="优先检查高销量 SKU 的可售天数、在途和到货预警。",
                    current_value=latest_oos,
                    baseline_value=round(oos_baseline, 2),
                    change_pct=round(change_pct, 4) if change_pct is not None else None,
                )
            )

        high_stock_rule = dict(rules.get("high_stock_spike", {}) or {})
        high_stock_baseline = self._avg(baseline_rows, "high_stock_sku_count")
        latest_high_stock = self._safe_int(latest.get("high_stock_sku_count"))
        if (
            latest_high_stock >= self._safe_float(high_stock_rule.get("min_current"))
            and latest_high_stock >= max(
                high_stock_baseline + self._safe_float(high_stock_rule.get("trigger_abs_increase")),
                high_stock_baseline * self._safe_float(high_stock_rule.get("trigger_ratio")),
            )
        ):
            change_pct = ((latest_high_stock - high_stock_baseline) / high_stock_baseline) if high_stock_baseline > 0 else None
            alerts.append(
                self._make_alert(
                    severity=self.LOW if latest_high_stock < self._safe_float(high_stock_rule.get("low_severity_max")) else self.MEDIUM,
                    category="inventory",
                    title="高库存 SKU 增加",
                    signal=f"{latest_date} 高库存 SKU {latest_high_stock} 个，前7日均值 {high_stock_baseline:.1f} 个",
                    action="检查滞销库存、补货过量和需要降价/控投的 SKU。",
                    current_value=latest_high_stock,
                    baseline_value=round(high_stock_baseline, 2),
                    change_pct=round(change_pct, 4) if change_pct is not None else None,
                )
            )

        return alerts

    def _count_overdue_orders(self, store_scope: str) -> int:
        store_code = self._store_code(store_scope)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT order_type, tracking_number, payment_time, order_status
                FROM orders
                WHERE COALESCE(payment_time, '') <> ''
            """
            params: list[str] = []
            if store_code:
                sql += " AND store_code = ?"
                params.append(store_code)
            cursor.execute(sql, tuple(params))
            count = 0
            now = datetime.now()
            for row in cursor.fetchall():
                if is_order_overdue_without_tracking(dict(row), now=now):
                    count += 1
            return count
        finally:
            conn.close()

    def _count_recent_exception_orders(self, store_scope: str, days: int = 3) -> int:
        store_code = self._store_code(store_scope)
        end_day = self.dashboard_service._today()
        start_day = end_day - timedelta(days=max(1, days) - 1)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT COUNT(*) AS c
                FROM orders
                WHERE COALESCE(is_exception, 0) = 1
                  AND DATE(COALESCE(payment_time, '')) >= ?
                  AND DATE(COALESCE(payment_time, '')) <= ?
            """
            params: list = [
                self.dashboard_service._date_text(start_day),
                self.dashboard_service._date_text(end_day),
            ]
            if store_code:
                sql += " AND store_code = ?"
                params.append(store_code)
            row = cursor.execute(sql, tuple(params)).fetchone()
            return self._safe_int(row["c"] if row else 0)
        finally:
            conn.close()

    def _build_operational_alerts(self, store_scope: str, config: dict) -> list[dict]:
        alerts: list[dict] = []
        rules = dict(config.get("operational_rules", {}) or {})
        summary = self.dashboard_service.get_dashboard_summary(store_scope)

        overdue_rule = dict(rules.get("overdue_tracking", {}) or {})
        overdue_count = self._count_overdue_orders(store_scope)
        if bool(overdue_rule.get("enabled", True)) and overdue_count >= self._safe_int(overdue_rule.get("medium_min")):
            alerts.append(
                self._make_alert(
                    severity=self.HIGH if overdue_count >= self._safe_int(overdue_rule.get("high_min")) else self.MEDIUM,
                    category="fulfillment",
                    title="超 2 天未上传物流单号",
                    signal=f"当前共有 {overdue_count} 单超过 2 天仍未上传跟踪号。",
                    action="优先处理自发货订单，避免履约考核和客诉风险。",
                    current_value=overdue_count,
                )
            )

        exception_rule = dict(rules.get("recent_exception_orders", {}) or {})
        lookback_days = self._safe_int(exception_rule.get("lookback_days")) or 3
        exception_count = self._count_recent_exception_orders(store_scope, days=lookback_days)
        if bool(exception_rule.get("enabled", True)) and exception_count >= self._safe_int(exception_rule.get("medium_min")):
            alerts.append(
                self._make_alert(
                    severity=self.HIGH if exception_count >= self._safe_int(exception_rule.get("high_min")) else self.MEDIUM,
                    category="orders",
                    title=f"近 {lookback_days} 天异常订单增加",
                    signal=f"近 {lookback_days} 天共有 {exception_count} 单被标记为异常订单。",
                    action="检查退款、负利润、缺物流号和商品主数据缺失原因。",
                    current_value=exception_count,
                )
            )

        oos_rule = dict(rules.get("current_oos_risk", {}) or {})
        current_oos = self._safe_int(summary.get("oos_risk_sku_count"))
        if bool(oos_rule.get("enabled", True)) and current_oos >= self._safe_int(oos_rule.get("medium_min")):
            alerts.append(
                self._make_alert(
                    severity=self.HIGH if current_oos >= self._safe_int(oos_rule.get("high_min")) else self.MEDIUM,
                    category="inventory",
                    title="断货风险 SKU 偏多",
                    signal=f"当前断货风险 SKU 共 {current_oos} 个。",
                    action="按销量优先级处理高风险 SKU 的补货和到货节奏。",
                    current_value=current_oos,
                )
            )

        no_move_rule = dict(rules.get("no_movement_with_stock", {}) or {})
        current_no_move = self._safe_int(summary.get("no_movement_with_stock_sku_count"))
        if bool(no_move_rule.get("enabled", True)) and current_no_move >= self._safe_int(no_move_rule.get("medium_min")):
            alerts.append(
                self._make_alert(
                    severity=self.MEDIUM if current_no_move >= self._safe_int(no_move_rule.get("high_min")) else self.LOW,
                    category="inventory",
                    title="有库存但不动销的 SKU 偏多",
                    signal=f"当前有库存但不动销 SKU 共 {current_no_move} 个。",
                    action="检查滞销 SKU 的价格、内容质量和投放策略。",
                    current_value=current_no_move,
                )
            )

        return alerts

    def get_alert_payload(self, store_scope: str = DashboardService.ALL_STORES, limit: int = 12) -> dict:
        config = self.load_config()
        alerts = []
        alerts.extend(self._build_change_alerts(store_scope, config))
        alerts.extend(self._build_operational_alerts(store_scope, config))
        alerts.sort(
            key=lambda item: (
                self._severity_rank(item.get("severity", "")),
                -abs(self._safe_float(item.get("change_pct", 0))),
                -self._safe_float(item.get("current_value", 0)),
            )
        )
        limited = alerts[:max(1, limit)]
        return {
            "alerts": limited,
            "summary": {
                "total": len(limited),
                "high": sum(1 for item in limited if item.get("severity") == self.HIGH),
                "medium": sum(1 for item in limited if item.get("severity") == self.MEDIUM),
                "low": sum(1 for item in limited if item.get("severity") == self.LOW),
            },
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "config": config,
        }
