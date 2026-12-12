# GLM agent journal

One entry per change the agent proposed, so later runs do not repeat it.

## 2026-12-12 — Orders: the same dish on two lines was refused as "Some menu items not found"
## Bug

`POST /api/v1/delivery/orders` (`backend/app/api/v1/endpoints/delivery.py`) refused a valid order whenever the same dish appeared on two lines:

```python
menu_item_ids = [item.menu_item_id for item in order.items]
items_response = ... .in_("id", menu_item_ids)
if len(items_response.data) != len(menu_item_ids):   # compares counts
    raise HTTPException(400, "Some menu items not found")
```

`SELECT … WHERE id IN (…)` returns one row per **distinct** id. An order of `[{Nasi Lemak ×1, notes "tak pedas"}, {Nasi Lemak ×2, notes "pedas"}]` — exactly what per-line `OrderItemCreate.notes` /
