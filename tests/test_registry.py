"""Unit tests for ToolRegistry allowlists, schema validation, and execution."""

import pytest

from tool_gateway.registry import (
    ToolNotFoundError,
    ToolPermissionError,
    ToolValidationError,
    build_default_registry,
)


def test_valid_tool_execution_lookup_order_status() -> None:
    registry = build_default_registry()
    result = registry.execute(
        tool_name="lookup_order_status",
        caller_id="support-agent",
        arguments={"order_id": "ORD-1001"},
    )
    assert result == {
        "order_id": "ORD-1001",
        "found": True,
        "status": "shipped",
        "carrier": "ups",
        "eta": "2026-12-30",
    }


def test_valid_tool_execution_calculate_restock_qty() -> None:
    registry = build_default_registry()
    result = registry.execute(
        tool_name="calculate_restock_qty",
        caller_id="inventory-agent",
        arguments={
            "sku": "SKU-42",
            "current_stock": 10,
            "daily_demand": 5,
            "lead_time_days": 7,
        },
    )
    assert result == {
        "sku": "SKU-42",
        "current_stock": 10,
        "target_stock": 35,
        "recommended_restock_qty": 25,
    }


def test_unknown_tool_rejected() -> None:
    registry = build_default_registry()
    with pytest.raises(ToolNotFoundError) as exc_info:
        registry.execute(
            tool_name="delete_production_db",
            caller_id="ops-agent",
            arguments={},
        )
    assert exc_info.value.code == "TOOL_NOT_FOUND"
    assert exc_info.value.retryable is False


def test_disallowed_caller_rejected() -> None:
    registry = build_default_registry()
    with pytest.raises(ToolPermissionError) as exc_info:
        registry.execute(
            tool_name="calculate_restock_qty",
            caller_id="support-agent",
            arguments={
                "sku": "SKU-42",
                "current_stock": 10,
                "daily_demand": 5,
                "lead_time_days": 7,
            },
        )
    assert exc_info.value.code == "CALLER_NOT_ALLOWED"
    assert exc_info.value.retryable is False


def test_invalid_argument_schema_rejected_extra_field() -> None:
    registry = build_default_registry()
    with pytest.raises(ToolValidationError) as exc_info:
        registry.execute(
            tool_name="lookup_order_status",
            caller_id="support-agent",
            arguments={"order_id": "ORD-1001", "unexpected": "value"},
        )
    assert exc_info.value.code == "INVALID_ARGUMENTS"


def test_invalid_argument_schema_rejected_bad_type_and_bounds() -> None:
    registry = build_default_registry()
    with pytest.raises(ToolValidationError) as exc_info:
        registry.execute(
            tool_name="calculate_restock_qty",
            caller_id="inventory-agent",
            arguments={
                "sku": "SKU-42",
                "current_stock": -5,
                "daily_demand": "not-an-int",
                "lead_time_days": 0,
            },
        )
    assert exc_info.value.code == "INVALID_ARGUMENTS"
