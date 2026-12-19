"""Locate table headers, time columns, merged cells and nested EPI course cards."""
import re
import unicodedata
from datetime import date

import numpy as np

from .recognition import lines

DAYS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
MONTHS = "janvier fevrier mars avril mai juin juillet aout septembre octobre novembre decembre".split()


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.lower()) if not unicodedata.combining(c))


def times(value):
    matches = re.findall(r"(\d{1,2})\s*(?:h\s*:?|:)\s*(\d{2})", value.lower())
    return [f"{int(hour):02}:{minute}" for hour, minute in matches if int(hour) < 24 and int(minute) < 60]


def exam_day(label):
    match = re.search(r"(\d{1,2})[\s./-]+([a-z]+|\d{1,2})[\s./-]+(\d{4})", fold(label))
    if match:
        day, month, year = match.groups()
        try:
            number = MONTHS.index(month) + 1 if month in MONTHS else int(month)
            return date(int(year), number, int(day)).isoformat()
        except ValueError:
            pass
    return ""


def class_header(text):
    name = re.split(r"version|\||\n", text, flags=re.I)[0].split(",")[-1].split(":")[-1]
    return name.strip(" -")


def heading(grid, top, bottom):
    # The banner may span only part of the page. Exclude its border and the
    # white space to its right so OCR sees a single background colour.
    region = grid.dark[top:bottom]
    if region.size:
        rules = lines(region, 1, .3)
        if len(rules) >= 2:
            last = rules[-1]
            extent = np.flatnonzero(region[last])
            if extent.size and last-rules[0] > 6:
                return grid.read(grid.gap+2, top+rules[0]+1, int(extent[-1])-1, top+last)
    return grid.read(grid.gap+2, top, grid.width, bottom)


def exam_header(text):
    label = re.sub(r"^.*?classe\s*:?\s*", "", text, flags=re.I)
    label = re.sub(r"\s+\d+\s*$", "", label).strip()
    label = re.sub(r"^(\d)1I?([A-Z]{3,})", r"\1 I\2", label)
    label = re.sub(r"^(\d)([A-Z])", r"\1 \2", label)
    group = re.search(r"\b([A-Z]\d+)\b", label.upper())
    return label, group[1] if group else ""


def compressed_cards(grid, area):
    """Recover nested card rows when JPEG compression has tinted the fine rules."""
    colors = np.median(area, axis=1)
    red, green, blue = colors.T
    yellow = np.flatnonzero((red > 215) & (green > 195) & (blue > 115) & (blue < 205))
    for band in np.split(yellow, np.where(np.diff(yellow) > 3)[0]+1):
        if band.size < 6 or band[0] < 8:
            continue
        b = int(band[0])-1
        c = int(band[-1])+1
        height = c-b
        a = b-4
        while a > 1 and np.max(abs(colors[a-1]-colors[b-4])) < 75:
            a -= 1
        middle = area[b+2:c-1]
        cuts = lines(middle.mean(axis=2) < 180, 0, .75)
        if not cuts:
            continue
        cut = cuts[0]
        title = area[a+1:b-2]
        if not title.size:
            continue
        # JPEG stores chroma at lower resolution. Use its luminance for fine print.
        gray = title @ [.299, .587, .114]
        ink = abs(gray-np.median(gray, axis=1, keepdims=True))
        normalized = 255-np.minimum(255, ink*255/max(1, ink.max())).astype(np.uint8)
        name = grid.reader.read(np.repeat(normalized[:, :, None], 3, axis=2))
        teacher = grid.reader.read(middle[:, :max(0,cut-1)])
        frequency = grid.reader.read(middle[:, cut+2:])
        room = grid.reader.read(area[c+2:min(c+height-1,len(area))])
        yield name, teacher, frequency, room


def text_cards(text):
    """Some EPI exports use a literal pipe instead of a drawn column divider."""
    rows = [line.strip() for line in text.splitlines() if line.strip()]
    if not rows or len(rows) % 3:
        return []
    cards = []
    for i in range(0, len(rows), 3):
        title, details, room = rows[i:i+3]
        teacher, separator, frequency = details.partition("|")
        if not separator or not re.search(r"semaine|quinzaine", frequency, re.I):
            return []
        cards.append((title, teacher.strip(), frequency.strip(), room))
    return cards


def course_cards(grid, left, top, right, bottom):
    pad = grid.pad
    inset = max(3, round((right-left)*.042))
    x, end = left + inset, right - inset
    if grid.text:
        cards = text_cards(grid.read(x, top+grid.gap, end, bottom-grid.gap))
        if cards:
            yield from cards
            return
    area = grid.rgb[top:bottom, x:end]
    if not area.size:
        return
    borders = (np.ptp(area, axis=2) < 42) & (area.min(axis=2) < 185)
    edges = [top+i for i in lines(borders, 1, .85, pad)]
    if grid.compressed:
        cards = list(compressed_cards(grid, area))
        if cards:
            yield from cards
            return
    # Each card has a title, a teacher/frequency row with an interior divider,
    # and a full-width room row. Stacked cards share the same time column.
    found = False
    for a, b, c, d in zip(edges, edges[1:], edges[2:], edges[3:]):
        if min(b-a, c-b, d-c) < max(6, (right-left)*.045):
            continue
        separators = lines(borders[b-top+pad+1:c-top-pad], 0, .7, pad)
        cuts = [x+i for i in separators if .1 < i/(end-x) < .85]
        if not cuts:
            continue
        cut = cuts[0]
        # Ignore whitespace above a vertically centred card and its top rule.
        centers = np.median(grid.rgb[a:b, x:end], axis=1)
        similar = np.max(abs(centers-np.median(centers,axis=0)), axis=1) < 32
        changes = np.flatnonzero(~similar[:len(similar)//2])
        start = max(a+pad+1, a+int(changes[-1])+1) if changes.size else a+pad+1
        colored = np.flatnonzero(np.ptp(centers, axis=1) > 50)
        if colored.size > 4:
            start = a + int(colored[0]) + pad
        title = grid.read(x, start, end, b-pad)
        teacher = grid.read(x, b+pad+1, cut-pad, c-pad)
        frequency = grid.read(cut+pad+1, b+pad+1, end, c-pad)
        room = grid.read(x, c+pad+1, end, d-pad)
        found = True
        yield title, teacher, frequency, room
    if not found:
        text = grid.read(x, top+grid.gap, end, bottom-grid.gap)
        if len(re.sub(r"\W", "", text)) > 3:
            parts = text.splitlines()
            yield parts[0], "", text, parts[-1] if len(parts) > 1 else ""


def course(title, teacher, frequency, room):
    title = " ".join(title.split())
    parts = re.split(r"[\[({]", title.strip(" -|:"), maxsplit=1)
    details = parts[-1].upper()
    kind = re.search(r"\b(CI|TP|TD|CM|COURS)\b", details)
    marker = re.search(r"\bG\s*([A-Z])([I1T]/?|TR|Y|L)([A-Z])2", details)
    groups = re.findall(r"[A-Z]\d+", re.sub(r"G(?=[A-Z]\d)", "", details))
    if marker and marker[1] == marker[3]:
        groups = [marker[1]+"1", marker[3]+"2"]
    freq = fold(frequency)
    interval = 2 if "quin" in freq else 1 if "sem" in freq else 0
    location = re.split(r"\s*[-–]?\s*[ée]tage\s*", room, flags=re.I)
    return dict(subject=parts[0].strip(), teacher=teacher, room=location[0], floor=location[-1] if len(location)>1 else "",
                session=kind[1] if kind else "", subgroup="/".join(groups), interval=interval,
                ambiguous=bool(re.search(r"\bG[A-Z]{3,}", details)))


def assign_exam_offsets(events):
    """Keep the spacing of each group's day rows, independent of selected exams."""
    previous = {}
    for item in events:
        group = item["group"]
        stamp = date.fromisoformat(item["date"]) if item["date"] else None
        weekday = stamp.weekday() if stamp else item["weekday"]
        offset = 0
        if group in previous:
            last_stamp, last_weekday, offset = previous[group]
            # Keep skipped days and repeated time slots on the same day.
            delta = (weekday - last_weekday) % 7
            if stamp and last_stamp and stamp >= last_stamp:
                delta = (stamp - last_stamp).days
            offset += delta
        item["dayOffset"] = offset
        previous[group] = stamp, weekday, offset


def parse(grid, kind):
    ys = lines(grid.dark, 1, .84, grid.gap)
    result = []
    pad = grid.pad + 1
    exam = kind == "Exam"
    columns = []
    for index, (top, bottom) in enumerate(zip(ys, ys[1:])):
        if bottom-top < 5:
            continue
        # Only time rows define columns. A missing divider in a body row spans slots.
        if bottom-top < grid.width * .06:
            xs = lines(grid.dark[top+pad:bottom-pad], 0, .87, grid.gap)
            if len(xs) >= 2:
                slots = []
                for left, right in zip(xs, xs[1:]):
                    if right-left < grid.width*.055:
                        continue
                    slot = times(grid.read(left+grid.gap, top+pad, right-grid.gap, bottom-pad))
                    slots.append((left, right, slot))
                if any(len(s[2]) == 2 for s in slots):
                    columns = slots
                    if not columns[0][2] and columns[0][0] < grid.width*.05:
                        columns = slots[1:]
                    if not columns:
                        continue
                    if exam:
                        group_line = grid.read(pad*4, ys[index-1]+pad, grid.width//3, top-pad) if index else ""
                        group, subgroup = exam_header(group_line)
                        session = grid.read(pad*4, ys[index-2]+pad, grid.width-pad*8, ys[index-1]-pad) if index>1 else ""
                        session = re.split(r"\s*-\s*S\d|\d{4}", session)[0].strip(" |")
                        # Weekday-only exams are valid, but a weekly class grid
                        # must not be imported as exams and erase classes.
                        class_layout = "emploi du temps" in fold(session) or re.search(r"\bseance\s*\d", fold(group_line))
                    else:
                        heading_top = ys[index-3]+pad if index >= 3 else 0
                        group = class_header(heading(grid, heading_top, ys[max(index-1,0)]-pad))
                    continue
        if not columns or columns[0][0] < grid.width*.04:
            continue
        label = grid.read(grid.gap+2, top+grid.gap, columns[0][0]-grid.gap, bottom-grid.gap)
        weekday = next((i for i, name in enumerate(DAYS) if name in fold(label)), None)
        day = exam_day(label)
        if exam and not day and class_layout:
            continue
        if day and not exam:
            continue
        if weekday is None and not (exam and day):
            continue
        position = 0
        while position < len(columns):
            left, right, first = columns[position]
            last = first
            position += 1
            while position < len(columns):
                strip = grid.dark[top+grid.gap:bottom-grid.gap, right-grid.gap:right+grid.gap+1]
                if strip.size and strip.mean(axis=0).max() > .65:
                    break
                _, right, last = columns[position]
                position += 1
            base = dict(type=kind, group=group, time=first[0] if len(first)==2 else "",
                        end=last[1] if len(last)==2 else "", uncertain=True)
            if exam:
                x, end = left+grid.gap, right-grid.gap
                separators = lines(grid.dark[top+pad:bottom-pad, x:end], 1, .45, pad)
                split = top+pad+separators[-1] if separators else bottom
                subject = grid.read(x, top+pad, end, split-pad)
                if len(re.sub(r"\W", "", subject)) < 2:
                    continue
                room = ""
                if split < bottom:
                    vertical = lines(grid.dark[split+pad:bottom-pad, x:end], 0, .8)
                    room = grid.read(x+(vertical[0]+pad if vertical else 0), split+pad, end, bottom-pad)
                elif "\n" in subject:
                    name, extra = subject.rsplit("\n", 1)
                    if re.search(r"\b(salle|labo?|amphi|s\s*\d+|e\d+)\b", extra, re.I):
                        subject, room = name, extra
                subject = " ".join(subject.split())
                result.append(dict(base, subject=subject, room=room, date=day, weekday=weekday,
                                   session=session, subgroup=subgroup))
            else:
                for fields in course_cards(grid, left, top, right, bottom):
                    result.append(dict(base, weekday=weekday, **course(*fields)))
    # Adjacent slots often repeat the same practical with a tiny subscript.
    # Retain explicit single groups, flag ambiguous paired labels for review.
    for row in result:
        if row.get("ambiguous"):
            matches = {other["subgroup"] for other in result
                       if other["subject"] == row["subject"] and other["group"] == row["group"]
                       and "/" in other["subgroup"]}
            if len(matches) == 1:
                row["subgroup"] = matches.pop()
    return result
