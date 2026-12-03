"""results (split from bench_panel.py)"""

def parse_rows(lines):
    """Parse llama-bench markdown tables. Runs may print different column sets,
    so every row keeps its own {column: value} mapping."""
    header, rows = None, []
    for ln in lines:
        s = ln.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if "test" in cells and "t/s" in cells:
            header = cells
            continue
        if header and len(cells) == len(header) and not set(s) <= set("|-: "):
            try:
                rows.append((cells[header.index("test")], float(cells[-1].split()[0]), dict(zip(header, cells))))
            except (ValueError, IndexError):
                pass
    return header, rows

def best_summary(lines):
    _, rows = parse_rows(lines)
    if not rows:
        return ""
    skip = {"model", "size", "params", "backend", "test", "t/s"}
    cols = []
    for _, _, row in rows:
        for h in row:
            if h not in skip and h not in cols:
                cols.append(h)
    cols = [h for h in cols if len({r[2].get(h, "") for r in rows}) > 1]
    best = {}
    for test, ts, row in rows:
        if test not in best or ts > best[test][0]:
            best[test] = (ts, row)
    out = ["Best result per test:"]
    for test, (ts, row) in best.items():
        cfg = ", ".join(f"{h}={row[h]}" for h in cols if row.get(h)) or "-"
        out.append(f"  {test:<8} {ts:>9.2f} t/s   {cfg}")
    return "\n".join(out) + "\n"
