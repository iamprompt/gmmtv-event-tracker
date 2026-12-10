"""Fetch GMMTV schedule posters and build an iCalendar subscription."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from artist_catalog import catalog_index, handle_key, match_credits


API = "https://api.fxtwitter.com/2"
BANGKOK = ZoneInfo("Asia/Bangkok")
MONTHS = dict(zip("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), range(1, 13)))
DATE = re.compile(r"^\s*(\d{1,2})\s*([A-Z]{3})\s*(\d{4})\s*$", re.I)
CLOCK = re.compile(r"^(0?[1-9]|1[0-2]):([0-5]\d)\s*(AM|PM)(?:\s|$)", re.I)
SCHEDULE = re.compile(r"^(?:\[update\]\s*)?artist\s+(?:programs?\s*&\s*)?events\s*$", re.I)
CHANGE = re.compile(r"cancel|reschedul|postpon|ยกเลิก|เลื่อน", re.I)
HASHTAG = re.compile(r"(?<![\w#])#[\w\u0300-\u036f\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]+")
SOCIAL_HANDLE = re.compile(r"^[\s(@©®•●◎○◉]*[@©®•●◎○◉]\s*([\w.]+)$")
ARTIST_LABEL = re.compile(r"[^\W\d_]+(?:[ .’'-][^\W\d_]+)*")
MAX_RESPONSE = 12 * 1024 * 1024


def fetch(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=20) as response:
                data = response.read(MAX_RESPONSE + 1)
                if len(data) > MAX_RESPONSE:
                    raise ValueError("Response exceeds size limit")
                return data
        except HTTPError as error:
            if error.code not in {404, 429, 500, 502, 503, 504} or attempt == 2:
                raise
        except (TimeoutError, URLError):
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def api(path):
    return json.loads(fetch(f"{API}/{path}"))


def timeline(since):
    cursor = None
    seen = set()
    posts_since = []
    older_pages = 0
    for page_number in range(1, 41):
        query = {"count": 20, "lang": "th"}
        if cursor:
            query["cursor"] = cursor
        try:
            page = api(f"profile/gmmtv/statuses?{urlencode(query)}")
        except (TimeoutError, URLError) as error:
            if not cursor:
                raise
            print(f"::warning::Timeline page {page_number} unavailable ({error}). Keeping the previous checkpoint.")
            return posts_since, False
        if page.get("code") != 200 or not isinstance(page.get("results"), list):
            raise ValueError("Invalid FxTwitter timeline response")
        posts = [post for post in page["results"] if post.get("type") == "status"]
        posts_since.extend(post for post in posts if post["created_timestamp"] >= since)
        older = posts and all(post["created_timestamp"] < since for post in posts)
        older_pages = older_pages + 1 if older else 0
        cursor = (page.get("cursor") or {}).get("bottom")
        if not cursor or older_pages >= 2:
            return posts_since, True
        if cursor in seen:
            print("::warning::FxTwitter repeated a pagination cursor. Keeping the previous checkpoint.")
            return posts_since, False
        seen.add(cursor)
    print("::warning::FxTwitter scan limit reached. Keeping the previous checkpoint.")
    return posts_since, False


def dates(lines):
    result = set()
    # Vision can return adjacent parts of the same date as separate observations.
    ordered = sorted(lines, key=lambda line: line["x"])
    for words in ([line["text"] for line in ordered], [" ".join(line["text"] for line in ordered)]):
        for text in words:
            match = DATE.fullmatch(text)
            if not match or match[2].upper() not in MONTHS:
                continue
            try:
                result.add(date(int(match[3]), MONTHS[match[2].upper()], int(match[1])))
            except ValueError:
                continue
    return result


def unique_strings(values):
    result = {}
    for value in values:
        value = value.strip()
        if value:
            result.setdefault(unicodedata.normalize("NFKC", value).casefold(), value)
    return list(result.values())


def artist_credits(lines):
    portrait_lines = [line for line in lines if line["y"] < 0.67]
    credits = []
    for handle in portrait_lines:
        match = SOCIAL_HANDLE.fullmatch(handle["text"].strip())
        if not match or not handle_key("instagram", match[1]):
            continue
        labels = [
            line for line in portrait_lines
            if 0.009 < line["y"] - handle["y"] < 0.09
            and abs(line["x"] - handle["x"]) < 0.11
            and line["text"].isupper()
            and ARTIST_LABEL.fullmatch(line["text"])
        ]
        label = max(labels, key=lambda line: line["height"], default=None)
        credits.append({
            "name": label["text"] if label else None,
            "platform": "instagram",
            "handle": match[1],
        })
    return credits


def parse_poster(ocr, posted_at):
    lines = ocr["lines"]
    header = [line for line in lines if 0.797 < line["y"] < 0.88]
    full_dates = dates(header)
    cropped_dates = dates(ocr["dateLines"])
    confirmed_date = next(iter(full_dates)) if len(full_dates) == 1 and full_dates == cropped_dates else None
    if confirmed_date and not -1 <= (confirmed_date - posted_at.astimezone(BANGKOK).date()).days <= 45:
        confirmed_date = None

    clocks = [
        (line, CLOCK.match(line["text"].strip()))
        for line in lines if 0.745 < line["y"] < 0.82 and line["x"] < 0.25
    ]
    clocks = [(line, match) for line, match in clocks if match]
    title = start = None
    detail = []
    if len(clocks) == 1:
        line, clock = clocks[0]
        hour = int(clock[1]) % 12 + (12 if clock[3].upper() == "PM" else 0)
        start = f"{hour:02}:{clock[2]}:00"
        title_lines = [
            item for item in lines
            if 0.009 < line["y"] - item["y"] < 0.055
            and line["y"] + line["height"] - item["y"] - item["height"] < 0.055
            and item["x"] < 0.25
            and item["height"] >= line["height"] * 0.47
        ]
        if title_lines:
            title_line = max(title_lines, key=lambda item: item["y"])
            title = re.split(r"\s+#", title_line["text"].strip(), maxsplit=1)[0]
            if title.upper().startswith(("LIVE ", "INSTAGRAM,", "TIKTOK :", "SHOPEE :")):
                title = None
            detail = [
                item["text"] for item in lines
                if 0.003 < title_line["y"] - item["y"] < 0.06
                and item["x"] < 0.25
                and re.search(r"th[ea]+tre|\bhall\b|\bmall\b|\bcloud\b|\bcentral\b|\b(?:TikTok|YouTube|Facebook|Shopee|Instagram)\b", item["text"], re.I)
            ]
    flags = [flag for flag, value in (
        ("unconfirmed_date", confirmed_date), ("unreadable_time", start), ("unreadable_title", title)
    ) if not value]
    note_lines = [
        line["text"] for line in lines
        if re.search(r"หมายเหตุ|\bnote\s*:|\binvite(?:d)? only\b", line["text"], re.I)
    ]
    credits = artist_credits(lines)
    return {
        "title": title,
        "date_local": confirmed_date.isoformat() if confirmed_date else None,
        "time_local": start,
        "detail": detail,
        "artists": unique_strings(credit["name"] for credit in credits if credit["name"]),
        "artist_credits": credits,
        "note": "\n".join(unique_strings([*detail, *note_lines])) or None,
        "hashtags": unique_strings(
            tag for line in lines if line["y"] > 0.64 for tag in HASHTAG.findall(line["text"])
        ),
        "flags": flags,
    }


def recognize(photos, executable):
    with tempfile.TemporaryDirectory() as directory:
        paths = []
        for index, photo in enumerate(photos):
            url = photo["url"]
            host = urlsplit(url)
            if host.scheme != "https" or host.netloc != "pbs.twimg.com":
                raise ValueError("Unexpected poster media URL")
            image = Path(directory) / f"{index}.jpg"
            image.write_bytes(fetch(url))
            paths.append(image)
        result = subprocess.run(
            ["swift", str(executable.resolve()), *paths], stdout=subprocess.PIPE, check=True, timeout=180
        )
    return json.loads(result.stdout)


def update(state, posts, executable, refresh=False):
    seen_posts = state["posts"]
    unique = {post["id"]: post for post in posts}
    for post in sorted(unique.values(), key=lambda item: item["created_timestamp"]):
        post_id = post["id"]
        if (post.get("author") or {}).get("screen_name", "").lower() != "gmmtv":
            continue
        if post_id in seen_posts and not refresh:
            continue
        caption = post.get("text", "").strip()
        first_line = caption.splitlines()[0].strip() if caption else ""
        change = first_line.startswith("[Update]") and CHANGE.search(caption)
        if not change and not SCHEDULE.fullmatch(first_line):
            continue
        source = f"https://x.com/GMMTV/status/{post_id}"
        published = datetime.fromtimestamp(post["created_timestamp"], timezone.utc)
        record = {
            "published_at": published.isoformat(), "source": source, "posters": {},
            "hashtags": unique_strings(HASHTAG.findall(caption)),
        }
        if change:
            record["review"] = first_line
        else:
            photos = (post.get("media") or {}).get("photos") or []
            if photos:
                results = recognize(photos, executable)
                for photo, result in zip(photos, results, strict=True):
                    record["posters"][photo["id"]] = parse_poster(result, published)
            else:
                record["review"] = "Schedule post has no photos."
        seen_posts[post_id] = record


def event_records(state, overrides):
    groups = {}
    queued = []
    for post_id, post in state["posts"].items():
        if post.get("review") and post_id not in overrides.get("reviewed_posts", []):
            queued.append({"source": post["source"], "flags": [post["review"]]})
        for photo_id, poster in post["posters"].items():
            correction = overrides.get("posters", {}).get(photo_id, {})
            if correction.get("skip"):
                continue
            fields = poster | correction
            blockers = [
                flag for flag, field in (
                    ("unconfirmed_date", "date_local"), ("unreadable_time", "time_local"), ("unreadable_title", "title")
                ) if not fields.get(field)
            ]
            if blockers:
                queued.append({"source": post["source"], "photo_id": photo_id, "flags": blockers})
                continue
            start = datetime.fromisoformat(f'{fields["date_local"]}T{fields["time_local"]}').replace(tzinfo=BANGKOK)
            normalized = unicodedata.normalize("NFKC", fields["title"]).casefold()
            normalized = "".join(char for char in normalized if char.isalnum() or unicodedata.category(char).startswith("M"))
            key = fields.get("event_key") or f"{start.isoformat()}-{normalized}"
            uid = hashlib.sha256(key.encode()).hexdigest()[:32] + "@gmmtv-event-tracker"
            record = {
                "uid": uid, "start": start, "title": fields["title"], "source": post["source"],
                "detail": fields.get("detail", []), "updated": datetime.fromisoformat(post["published_at"]),
                "artists": fields.get("artists", []),
                "artist_credits": fields.get("artist_credits", []),
                "note": fields.get("note", "\n".join(fields.get("detail", [])) or None),
                "hashtags": [
                    *fields.get("hashtags", []),
                    *overrides.get("post_hashtags", {}).get(post_id, post.get("hashtags", [])),
                ],
                "cancelled": fields.get("cancelled", False), "sequence": fields.get("sequence", 0),
            }
            groups.setdefault(uid, []).append(record)
    events = []
    for records in groups.values():
        ordered = sorted(records, key=lambda item: (item["sequence"], item["updated"]), reverse=True)
        event = ordered[0].copy()
        current = [
            item for item in ordered
            if (item["start"], item["sequence"], item["cancelled"]) ==
            (event["start"], event["sequence"], event["cancelled"])
        ]
        for field in ("artists", "hashtags"):
            event[field] = unique_strings(value for item in current for value in item[field])
        event["artist_credits"] = [credit for item in current for credit in item["artist_credits"]]
        notes = unique_strings(line for item in current if item["note"] for line in item["note"].splitlines())
        event["note"] = "\n".join(notes) or None
        events.append(event)
    return sorted(events, key=lambda event: (event["start"], event["uid"])), queued


def website_events(events, index):
    records = []
    for event in events:
        credits = match_credits(event["artist_credits"], index)
        credited_names = [credit["name"] for credit in credits if credit["name"]]
        records.append({
            "id": event["uid"],
            "title": event["title"],
            "artists": unique_strings([*event["artists"], *credited_names]),
            "artist_ids": unique_strings(credit["artist_id"] for credit in credits if credit["artist_id"]),
            "artist_credits": credits,
            "starts_at": event["start"].isoformat(),
            "timezone": BANGKOK.key,
            "note": event["note"],
            "hashtags": event["hashtags"],
            "status": "cancelled" if event["cancelled"] else "scheduled",
            "source_url": event["source"],
        })
    return {"schema_version": 1, "events": records}


def escape(value):
    return value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")


def fold(line):
    parts = [""]
    width = 0
    for char in line:
        size = len(char.encode("utf-8"))
        if width + size > 75:
            parts.append(" ")
            width = 1
        parts[-1] += char
        width += size
    return "\r\n".join(parts)


def utc_stamp(value):
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def calendar(events):
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//iamprompt//GMMTV Event Tracker//EN",
        "CALSCALE:GREGORIAN", "X-WR-CALNAME:GMMTV Event Tracker",
    ]
    for event in events:
        detail = "\n".join([*event["detail"], event["source"]])
        lines.extend([
            "BEGIN:VEVENT", f'UID:{event["uid"]}', f'DTSTAMP:{utc_stamp(event["updated"])}',
            f'DTSTART:{utc_stamp(event["start"])}', f'SEQUENCE:{event["sequence"]}',
            f'SUMMARY:{escape(event["title"])}', f'DESCRIPTION:{escape(detail)}',
            f'URL:{event["source"]}',
        ])
        if event["cancelled"]:
            lines.append("STATUS:CANCELLED")
        lines.append("END:VEVENT")
    return ("\r\n".join(map(fold, [*lines, "END:VCALENDAR"])) + "\r\n").encode("utf-8")


def read_json(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr", type=Path)
    parser.add_argument("--state", type=Path, default=Path("data/state.json"))
    parser.add_argument("--overrides", type=Path, default=Path("data/overrides.json"))
    parser.add_argument("--artist-catalog", type=Path, default=Path("data/artists.json"))
    parser.add_argument("--output", type=Path, default=Path("_site"))
    parser.add_argument("--post", action="append", default=[], help="Process a specific X post by ID.")
    parser.add_argument("--render-only", action="store_true")
    args = parser.parse_args()
    state = read_json(args.state, {"version": 1, "checkpoint": None, "posts": {}})
    overrides = read_json(args.overrides, {})
    catalog = json.loads(args.artist_catalog.read_text())
    index = catalog_index(catalog)
    if not args.render_only:
        if not args.ocr:
            parser.error("--ocr is required to sync")
        if args.post:
            if not all(re.fullmatch(r"[0-9]+", post_id) for post_id in args.post):
                parser.error("--post must be a numeric X post ID")
            posts = [api(f"status/{post_id}")["status"] for post_id in args.post]
        else:
            now = datetime.now(timezone.utc)
            checkpoint = datetime.fromisoformat(state["checkpoint"]) if state["checkpoint"] else now - timedelta(hours=24)
            posts, complete = timeline((checkpoint - timedelta(hours=2)).timestamp())
        previous_count = len(state["posts"])
        update(state, posts, args.ocr, refresh=bool(args.post))
        if not args.post and complete and (
            not state["checkpoint"] or len(state["posts"]) != previous_count
            or now - checkpoint >= timedelta(hours=4)
        ):
            state["checkpoint"] = now.isoformat(timespec="seconds")
    events, review = event_records(state, overrides)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "calendar.ics").write_bytes(calendar(events))
    write_json(args.output / "events.json", website_events(events, index))
    write_json(args.output / "artists.json", catalog)
    if not args.render_only:
        write_json(args.state, state)
    print(json.dumps({"events": len(events), "review": review}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
