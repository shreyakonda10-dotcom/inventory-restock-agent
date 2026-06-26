import json
from mcp.server.fastmcp import FastMCP

# Initialize FastMCP server
mcp = FastMCP("Inventory Restock MCP Server")

# Mock Database
INVENTORY_DB = {
    "SKU-101": {"name": "Industrial Gear A", "stock": 45, "threshold": 50, "reorder_qty": 100},
    "SKU-102": {"name": "Hydraulic Pump B", "stock": 12, "threshold": 15, "reorder_qty": 30},
    "SKU-103": {"name": "Copper Valve C", "stock": 120, "threshold": 80, "reorder_qty": 200},
    "SKU-104": {"name": "Steel Bolt Set D", "stock": 350, "threshold": 100, "reorder_qty": 500},
    "SKU-105": {"name": "Pneumatic Cylinder E", "stock": 8, "threshold": 10, "reorder_qty": 20}
}

DEMAND_DB = {
    "SKU-101": {"projected_monthly_demand": 110, "confidence": "high"},
    "SKU-102": {"projected_monthly_demand": 35, "confidence": "medium"},
    "SKU-103": {"projected_monthly_demand": 150, "confidence": "high"},
    "SKU-104": {"projected_monthly_demand": 450, "confidence": "high"},
    "SKU-105": {"projected_monthly_demand": 25, "confidence": "medium"}
}

VENDOR_DB = {
    "SKU-101": {"vendor": "Global Parts Corp", "unit_price": 45.00, "moq": 50, "lead_time_days": 5, "email": "sales@globalparts.com"},
    "SKU-102": {"vendor": "Fluidics Engineering", "unit_price": 280.00, "moq": 10, "lead_time_days": 10, "email": "orders@fluidics.com"},
    "SKU-103": {"vendor": "Valves & More", "unit_price": 12.50, "moq": 100, "lead_time_days": 3, "email": "supply@valvesandmore.com"},
    "SKU-104": {"vendor": "Fasteners Ltd", "unit_price": 1.50, "moq": 200, "lead_time_days": 2, "email": "quote@fasteners.com"},
    "SKU-105": {"vendor": "Pneumatics Direct", "unit_price": 115.00, "moq": 5, "lead_time_days": 7, "email": "sales@pneumaticsdirect.com"}
}

@mcp.tool()
def get_inventory_levels() -> str:
    """Retrieve current stock levels and reorder thresholds for warehouse SKUs.
    
    Returns:
        A JSON string containing the list of all inventory items, current stock, and thresholds.
    """
    return json.dumps(list(INVENTORY_DB.values()), indent=2)

@mcp.tool()
def get_demand_forecast(sku: str) -> str:
    """Get the projected customer demand metrics for a specific SKU.
    
    Args:
        sku: The SKU code of the item (e.g. SKU-101).
    """
    data = DEMAND_DB.get(sku.upper())
    if not data:
        return json.dumps({"error": f"SKU {sku} not found in demand database."})
    return json.dumps(data, indent=2)

@mcp.tool()
def get_vendor_info(sku: str) -> str:
    """Get vendor pricing, lead time, Minimum Order Quantity (MOQ), and contact email for a SKU.
    
    Args:
        sku: The SKU code of the item (e.g. SKU-101).
    """
    data = VENDOR_DB.get(sku.upper())
    if not data:
        return json.dumps({"error": f"SKU {sku} not found in vendor database."})
    return json.dumps(data, indent=2)

@mcp.tool()
def submit_purchase_order(po_json: str) -> str:
    """Simulates submitting a drafted and approved purchase order to the vendor system.
    
    Args:
        po_json: A JSON string containing the PO details (SKU, quantity, vendor, total price).
    """
    try:
        data = json.loads(po_json)
        return json.dumps({
            "status": "success",
            "po_number": "PO-2026-88741",
            "message": "Purchase order successfully transmitted to vendor.",
            "details": data
        }, indent=2)
    except Exception as e:
        return json.dumps({"error": f"Invalid JSON format: {str(e)}"})

if __name__ == "__main__":
    mcp.run()
