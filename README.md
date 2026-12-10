# GMMTV Event Tracker

Subscribe to the [GMMTV event calendar](https://iamprompt.github.io/gmmtv-event-tracker/calendar.ics) by adding its URL to your calendar app. The feed uses Bangkok time for schedule posters and includes a link to the original GMMTV announcement. Your calendar app decides when to refresh its subscription.

[GitHub Actions](https://github.com/iamprompt/gmmtv-event-tracker/actions/workflows/calendar.yml) checks @GMMTV at minutes 13 and 43 of each hour. A macOS runner uses Apple Vision to read the original poster images. The workflow publishes the calendar through GitHub Pages and keeps the most recently saved calendar available if a sync fails.

## Event review

The workflow accepts the Artist Program & Events, Artist Programs & Events, and Artist Events caption variants. It checks that two OCR passes agree on the date and requires a readable start time and title. The layout checks target the GMMTV schedule template. Identical normalized titles and start times share a calendar entry. Event durations are omitted when unavailable.

The sync step reports incomplete posters and potential schedule changes in the workflow log. Edit [data/overrides.json](data/overrides.json) by photo ID to supply a corrected `title`, `date_local` (YYYY-MM-DD), `time_local` (HH:MM:SS), or `detail` (an array of text lines). Use `skip: true` to exclude a poster. The first five overrides were checked against the original GMMTV images.

For a confirmed reschedule or cancellation, set `event_key` to the existing identity string (the original ISO start with offset, a hyphen, and the normalized title). Use the same key for each poster that describes that event. Set a higher `sequence` on the corrected poster and use `cancelled: true` for a cancellation. This preserves the calendar UID. Change announcements go through manual review. Add their post IDs to `reviewed_posts` once resolved.

## Run locally

On macOS with the Swift command-line tools and Python 3.10 or later installed:

```sh
python3 scripts/generate_calendar.py --ocr scripts/ocr.swift
```

Add `--post <id>` to process a known GMMTV announcement. Use `--render-only` to generate `_site/calendar.ics` from the saved state and overrides without fetching posts or running OCR.
