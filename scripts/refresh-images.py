#!/usr/bin/env python3
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import re
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET


ASSETS = Path(__file__).resolve().parents[1] / "assets"
SOURCES = Path(__file__).with_name("image-sources.json")
REFRESH_INTERVAL = timedelta(hours=4)
SVG = "{http://www.w3.org/2000/svg}"
NUMBER = re.compile(r"(?<!\w)(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)([kKmM])?(?![\d,.])")
DATE = re.compile(r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d")


def svg_root(data, expected):
    text = data.decode("utf-8")
    if (expected.casefold() not in text.casefold()
            or re.search(r"<!DOCTYPE|<!ENTITY|ERROR!!!|Something unexpected happened", text, re.I)):
        raise ValueError("response does not contain the expected card")
    root = ET.fromstring(text)
    if root.tag != SVG + "svg" or not (root.get("viewBox") or (root.get("width") and root.get("height"))):
        raise ValueError("response is not an SVG with dimensions")
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1].lower() in {"script", "iframe", "object", "embed"}:
            raise ValueError("SVG contains active content")
        for key, value in node.attrib.items():
            name = key.rsplit("}", 1)[-1].lower()
            if name.startswith("on") or (name in {"href", "src"} and not value.startswith(("#", "data:image/"))):
                raise ValueError("SVG contains an event handler or an external asset")
    return root


def labels(root):
    return [" ".join("".join(node.itertext()).split())
            for node in root.iter(SVG + "text")]


def text_metrics(root, skip_dates=False):
    values = []

    def replace_number(match):
        amount, suffix = match.groups()
        values.append(float(amount.replace(",", "")) * {"k": 1000, "m": 1000000, "": 1}[(suffix or "").lower()])
        return "#"

    text = [NUMBER.sub(replace_number, label)
            for label in labels(root) if label and not (skip_dates and DATE.match(label))]
    return text, dict(enumerate(values))


def productive_counts(root):
    ticks = []
    for node in root.iter(SVG + "g"):
        if node.get("class") != "tick":
            continue
        position = re.fullmatch(r"translate\(0,([\d.]+)\)", node.get("transform", ""))
        label = node.find(SVG + "text")
        if position and label is not None and label.text:
            ticks.append((float(position[1]), float(label.text.replace(",", ""))))
    bars = [float(node.attrib["height"]) for node in root.iter(SVG + "rect") if node.get("class") == "bar"]
    if len(bars) != 24:
        raise ValueError("missing hourly bars")
    if not any(bars):
        return dict(enumerate(bars))
    if len(ticks) < 2:
        raise ValueError("missing productive-time axis")
    (y0, value0), (y1, value1) = ticks[:2]
    return {hour: round(height * (value1 - value0) / (y0 - y1)) for hour, height in enumerate(bars)}


def graph_days(root):
    days = [int(node.text or "") for node in root.iter(SVG + "text") if "ct-horizontal" in node.get("class", "")]
    if not days or any(not 1 <= day <= 31 for day in days):
        raise ValueError("missing contribution graph dates")
    return days


def date_graph(data, root, today):
    last_day = graph_days(root)[-1]
    through = today
    while through.day != last_day:
        through -= timedelta(days=1)
    root.set("data-graph-through", through.isoformat())
    return re.sub(rb"<svg(?=\s)", f'<svg data-graph-through="{through}"'.encode(), data, count=1)


def metrics(root, mode):
    if mode == "calendar":
        return [], {node.attrib["data-date"]: int(node.attrib["data-score"]) for node in root.iter(SVG + "rect")
                    if "data-score" in node.attrib}
    if mode == "graph":
        days = graph_days(root)
        points = [int(node.attrib["{http://gionkunz.github.com/chartist-js/ct}value"])
                  for node in root.iter(SVG + "line") if node.get("class") == "ct-point"]
        if len(days) != len(points):
            raise ValueError("missing contribution graph data")
        through = date.fromisoformat(root.attrib["data-graph-through"])
        start = through - timedelta(days=len(days) - 1)
        dates = [start + timedelta(days=offset) for offset in range(len(days))]
        if [day.day for day in dates] != days:
            raise ValueError("contribution graph dates do not match its labels")
        return [], {day.isoformat(): point for day, point in zip(dates, points)}
    if mode == "productive":
        return [], productive_counts(root)
    if mode == "status":
        return labels(root), {}
    return text_metrics(root, skip_dates=(mode == "streak"))


def significant(old, new, mode, threshold):
    if old == new:
        return False
    old_text, old_values = old
    new_text, new_values = new
    if old_text != new_text:
        return True
    if mode in {"calendar", "graph", "productive"}:
        shared = old_values.keys() & new_values.keys()
        added = new_values.keys() - old_values.keys()
        delta = sum(abs(old_values[key] - new_values[key]) for key in shared)
        delta += sum(abs(new_values[key]) for key in added)
    else:
        delta = max((abs(old_values[key] - new_values[key]) for key in new_values), default=0)
    return delta >= threshold


def fetch(source, now):
    url = source["url"].replace("{hour}", now.strftime("%Y%m%d%H"))
    request = Request(quote(url, safe=":/?&=%+#,;!"), headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=45) as response:
        if response.headers.get_content_type() != "image/svg+xml":
            raise ValueError("response content type is not image/svg+xml")
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("SVG exceeds 1 MB")
    data = data.replace(
        b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">',
        b"", 1)
    return b"\n".join(line.rstrip() for line in data.rstrip().splitlines()) + b"\n"


def refresh_one(name, source, now, force, threshold):
    path = ASSETS / (name + ".svg")
    before = path.read_bytes() if path.exists() else None
    mode, expected = source["mode"], source["expected"]
    if mode == "fixed" and before is not None:
        return False, False
    after = fetch(source, now)
    root = svg_root(after, expected)
    if mode == "graph":
        after = date_graph(after, root, now.date())
    current = metrics(root, mode)
    if after == before:
        return False, True
    if before is not None and not force:
        previous = metrics(svg_root(before, expected), mode)
        if not significant(previous, current, mode, threshold):
            return False, True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(after)
    return True, True


def due(last_refresh, now):
    hour = lambda time: time.replace(minute=0, second=0, microsecond=0)
    return last_refresh is None or hour(now) - hour(last_refresh) >= REFRESH_INTERVAL


def main():
    parser = argparse.ArgumentParser(description="Refresh the checked-in README image snapshots.")
    parser.add_argument("--threshold", type=int, default=10, help="minimum numeric change (default: 10)")
    parser.add_argument("--force", action="store_true", help="refresh dynamic cards even below the threshold")
    args = parser.parse_args()
    if args.threshold < 1:
        parser.error("--threshold must be at least 1")

    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = ASSETS / ".last-refresh"
    last_refresh = datetime.fromisoformat(stamp.read_text().strip()) if stamp.exists() else None
    force = args.force or due(last_refresh, now)
    sources = json.loads(SOURCES.read_text())
    changed = fetched = failed = missing = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        pending = {name: pool.submit(refresh_one, name, source, now, force, args.threshold)
                   for name, source in sources.items()}
        for name, result in pending.items():
            try:
                updated, downloaded = result.result()
            except (OSError, ValueError, KeyError, ET.ParseError) as error:
                print(f"Warning: {name}: {error}")
                failed += 1
                missing += not (ASSETS / (name + ".svg")).exists()
                continue
            fetched += downloaded
            if updated:
                print(f"Updated {name}.svg")
                changed += 1

    if missing or (failed and not fetched):
        print(f"Refresh incomplete: {missing} missing image(s), {failed} failed source(s).")
        return 1
    if changed or (force and fetched):
        stamp.write_text(now.isoformat() + "\n")
        print(f"Refresh recorded: {changed} image(s) updated, {failed} failed source(s).")
    else:
        print(f"No significant image changes ({failed} failed source(s)).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
