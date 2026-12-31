def summarize(rows):
    units = 0
    revenue = 0.0
    for r in rows:
        units += r["qty"]
        revenue += r["qty"] * r["price"]
    return {"units": units, "revenue": f"{round(revenue, 2):.2f}"}
