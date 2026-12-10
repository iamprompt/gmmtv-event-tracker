"""Resolve event credits against exact social handles in the local catalog."""

import re
import unicodedata


HANDLE = re.compile(r"[a-z0-9_.]+")


def handle_key(platform, handle):
    platform = platform.strip().casefold()
    handle = unicodedata.normalize("NFKC", handle).strip().removeprefix("@").casefold()
    if platform and HANDLE.fullmatch(handle):
        return platform, handle
    return None


def catalog_index(catalog):
    index = {}
    ids = set()
    for artist in catalog["artists"]:
        artist_id = artist["id"]
        if artist_id in ids:
            raise ValueError(f"Duplicate artist ID: {artist_id}")
        ids.add(artist_id)
        for social in artist["socials"]:
            key = handle_key(social["platform"], social["handle"])
            if key is None:
                raise ValueError(f"Invalid social handle for {artist_id}")
            if key in index:
                raise ValueError(f"Duplicate catalog handle: {key[0]}/@{key[1]}")
            index[key] = artist
    return index


def match_credits(credits, index):
    matched = []
    seen = set()
    for credit in credits:
        key = handle_key(credit["platform"], credit["handle"])
        if key is None or key in seen:
            continue
        seen.add(key)
        artist = index.get(key)
        name = credit.get("name")
        if artist and not name:
            name = artist["name"]
        matched.append({
            "name": name,
            "platform": key[0],
            "handle": key[1],
            "artist_id": artist["id"] if artist else None,
        })
    return matched
