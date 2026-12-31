"""Bounded, opt-in geometry for text already present in local PDF pages."""
from __future__ import annotations

from dataclasses import dataclass
import math
import unicodedata

POLICY_VERSION = "pdf-layout-1"
BBOX_SPACE = "pdf-display-estimate-1"
MAX_EVENTS = 2_000


@dataclass(frozen=True, slots=True)
class LayoutLine:
    text: str
    bbox: tuple[float, float, float, float]
    source_indexes: tuple[int, ...]
    column: int = 0
    sort_x: float = 0.0
    sort_y: float = 0.0


@dataclass(frozen=True, slots=True)
class LayoutResult:
    status: str
    reason: str | None
    lines: tuple[LayoutLine, ...] = ()
    events: int = 0
    columns: int = 0

    def summary(self) -> dict[str, object]:
        return {"status": self.status, "reason": self.reason,
                "lines": len(self.lines), "events": self.events,
                "columns": self.columns, "policy_version": POLICY_VERSION}


def _position(cm, tm, size: float, page) -> tuple[float, float, float, float,
                                                  float, float, int]:
    values = (*cm, *tm, size)
    if len(cm) != 6 or len(tm) != 6 or not all(
            isinstance(value, (int, float)) and math.isfinite(value)
            for value in values):
        raise ValueError("invalid_matrix")
    vx = tm[0] * cm[0] + tm[1] * cm[2]
    vy = tm[0] * cm[1] + tm[1] * cm[3]
    if size <= 0 or abs(vx) < 1e-8 or abs(vy) > abs(vx) * .12:
        raise ValueError("unsupported_orientation")
    x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
    y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
    left, bottom = float(page.cropbox.left), float(page.cropbox.bottom)
    right, top = float(page.cropbox.right), float(page.cropbox.top)
    if not all(math.isfinite(v) for v in (left, bottom, right, top)):
        raise ValueError("invalid_page_box")
    width, height = right-left, top-bottom
    if width <= 0 or height <= 0:
        raise ValueError("invalid_page_box")
    rotation = int(page.get("/Rotate", 0)) % 360
    logical_x, logical_y = x-left, top-y
    if rotation == 0:
        return logical_x, logical_y, width, height, logical_x, logical_y, rotation
    if rotation == 90:
        return y-bottom, x-left, height, width, logical_x, logical_y, rotation
    if rotation == 180:
        return right-x, y-bottom, width, height, logical_x, logical_y, rotation
    if rotation == 270:
        return top-y, right-x, height, width, logical_x, logical_y, rotation
    raise ValueError("unsupported_rotation")


def build_layout(page, selected_text: str, *, max_chars: int) -> LayoutResult:
    """Order positionable pypdf fragments; abstain on uncertain alignment."""
    events: list[tuple[str, float, float, float, float, float, int, int]] = []
    raw_fragments: list[str] = []
    failure: str | None = None
    seen_chars = 0

    def visit(text, cm, tm, font, size):
        nonlocal failure, seen_chars
        if failure is not None:
            return
        raw_fragments.append(text)
        seen_chars += len(text)
        if len(raw_fragments) > MAX_EVENTS or seen_chars > max_chars:
            failure = "event_limit"
            return
        if not text:
            return
        item = text.strip()
        if not item:
            return
        if "\n" in item or "\r" in item:
            failure = "multiline_event"
            return
        try:
            x, y, width, height, sx, sy, rotation = _position(
                cm, tm, float(size), page)
        except (ValueError, TypeError, OverflowError) as exc:
            failure = str(exc) if str(exc) in {
                "invalid_matrix", "unsupported_orientation", "invalid_page_box",
                "unsupported_rotation"} else "invalid_geometry"
            return
        if not (-width*.05 <= x <= width*1.05 and
                -height*.05 <= y <= height*1.05):
            failure = "out_of_bounds"
            return
        events.append((item, x, y, sx, sy, abs(float(size)),
                       rotation, len(events)))

    try:
        observed = page.extract_text(extraction_mode="plain", visitor_text=visit)
    except Exception:
        return LayoutResult("abstained", "geometry_extraction_failed")
    if failure:
        return LayoutResult("abstained", failure, events=len(events))
    if observed != "".join(raw_fragments) or observed.strip() != selected_text:
        return LayoutResult("abstained", "text_mismatch", events=len(events))
    if not events:
        return LayoutResult("abstained", "no_positioned_text")
    # A pypdf visitor exposes a baseline, not glyph extents. The box width is
    # an estimate and its coordinate space says so explicitly.
    lines: list[LayoutLine] = []
    for item, x, y, sx, sy, size, rotation, index in events:
        if any(unicodedata.bidirectional(ch) in {"R", "AL", "AN"} for ch in item):
            return LayoutResult("abstained", "rtl_order_uncertain",
                                events=len(events))
        estimate = max(size*.35, len(item)*size*.5)
        if rotation == 0:
            bbox = (x, y-size, x+estimate, y+size*.25)
        elif rotation == 90:
            bbox = (x-size, y, x+size*.25, y+estimate)
        elif rotation == 180:
            bbox = (x-estimate, y-size*.25, x, y+size)
        else:
            bbox = (x-size*.25, y-estimate, x+size, y)
        lines.append(LayoutLine(item, tuple(round(v, 3) for v in bbox),
                                (index,), sort_x=sx, sort_y=sy))
    # Overlapping fragments have no reliable reading order in this profile.
    by_y = sorted(lines, key=lambda line: line.bbox[1])
    for i, left in enumerate(by_y):
        for right in by_y[i+1:]:
            if right.bbox[1] >= left.bbox[3]:
                break
            horizontal = min(left.bbox[2], right.bbox[2])-max(left.bbox[0], right.bbox[0])
            vertical = min(left.bbox[3], right.bbox[3])-max(left.bbox[1], right.bbox[1])
            if (horizontal > 2 and vertical > 2
                    and not (left.text == right.text
                             and left.bbox == right.bbox)):
                return LayoutResult("abstained", "overlapping_fragments",
                                    events=len(events))
    starts = sorted({round(line.sort_x, 1) for line in lines})
    page_width = float(page.cropbox.width)
    split = None
    if len(lines) >= 4 and len(starts) >= 2:
        gaps = [(b-a, (a+b)/2) for a, b in zip(starts, starts[1:])]
        gap, candidate = max(gaps)
        first = [line for line in lines if line.sort_x < candidate]
        second = [line for line in lines if line.sort_x >= candidate]
        if (gap >= page_width*.25 and len(first) >= 2 and len(second) >= 2
                and min(x.sort_y for x in first) < max(x.sort_y for x in second)
                and min(x.sort_y for x in second) < max(x.sort_y for x in first)):
            split = candidate
    if split is None:
        ordered = sorted(lines, key=lambda line: (line.sort_y, line.sort_x))
        columns = 1
    else:
        ordered = sorted(lines, key=lambda line: (
            0 if line.sort_x < split else 1, line.sort_y, line.sort_x))
        columns = 2
    ordered = [LayoutLine(line.text, line.bbox, line.source_indexes,
                          0 if split is None or line.sort_x < split else 1,
                          line.sort_x, line.sort_y)
               for line in ordered]
    if int(page.get("/Rotate", 0)) % 360 in (90, 270):
        return LayoutResult("ordered", None, tuple(ordered), len(events), columns)
    merged: list[LayoutLine] = []
    for line in ordered:
        if merged and merged[-1].column == line.column:
            prior = merged[-1]
            height = max(1.0, prior.bbox[3]-prior.bbox[1])
            same_baseline = abs(prior.bbox[1]-line.bbox[1]) <= height*.25
            gap = line.bbox[0]-prior.bbox[2]
            if same_baseline and 0 <= gap <= height:
                separator = " " if gap > height*.25 else ""
                merged[-1] = LayoutLine(
                    prior.text + separator + line.text,
                    (min(prior.bbox[0], line.bbox[0]),
                     min(prior.bbox[1], line.bbox[1]),
                     max(prior.bbox[2], line.bbox[2]),
                     max(prior.bbox[3], line.bbox[3])),
                    prior.source_indexes + line.source_indexes,
                    line.column, prior.sort_x, prior.sort_y)
                continue
            if same_baseline and prior.bbox != line.bbox:
                return LayoutResult("abstained", "horizontal_gap_uncertain",
                                    events=len(events))
        merged.append(line)
    return LayoutResult("ordered", None, tuple(merged), len(events), columns)
