"""Canonical validation and normalization for YouTube metadata."""
import re

CATEGORY_IDS = {"1", "2", "10", "15", "17", "18", "19", "20", "21", "22", "23", "24", "25", "26", "27", "28", "29"}
PART_SUFFIX = re.compile(r"\s*\|\s*Part\s+\d+\s*$", re.IGNORECASE)
HASHTAG_CHARS = re.compile(r"[^\w]", re.UNICODE)


def sanitize_youtube_text(value, byte_limit=None):
    value = str(value or "").replace("<", "‹").replace(">", "›")
    if byte_limit is not None:
        value = value.encode("utf-8")[:byte_limit].decode("utf-8", errors="ignore")
    return value


def _normalize_tags(values, budget=480):
    result, used = [], 0
    for raw in values if isinstance(values, (list, tuple)) else []:
        tag = sanitize_youtube_text(str(raw).strip())[:100].strip()
        if not tag:
            continue
        # YouTube's serialized tags cost commas plus quotes around multi-word tags.
        cost = len(tag) + (2 if any(ch.isspace() for ch in tag) else 0) + (1 if result else 0)
        if used + cost > budget:
            continue
        result.append(tag)
        used += cost
    return result


def normalize_youtube_metadata(metadata, segment_number=1, total_segments=1, description_byte_limit=4900, tag_budget=480, append_hashtags=False):
    """Normalize metadata identically at generation, manual edit, and upload boundaries."""
    data = dict(metadata or {})
    number = max(1, int(segment_number or 1))
    total = max(1, int(total_segments or 1))
    title = PART_SUFFIX.sub("", sanitize_youtube_text(data.get("title") or "Video").strip()).strip(" |-\n") or "Video"
    if total > 1:
        suffix = f" | Part {number}"
        title = title[:100-len(suffix)].rstrip(" |-\n") + suffix
    else:
        title = title[:100].rstrip()

    hashtags, seen = [], set()
    raw_hashtags = data.get("hashtags", [])
    for raw in raw_hashtags if isinstance(raw_hashtags, (list, tuple)) else []:
        words = re.findall(r"[\w]+", str(raw).lstrip("#").strip(), flags=re.UNICODE)
        value = "".join(word[:1].upper() + word[1:] for word in words)[:50]
        key = value.casefold()
        if value and key not in seen:
            hashtags.append(value)
            seen.add(key)
        if len(hashtags) >= 5:
            break

    description = sanitize_youtube_text(data.get("description") or "")
    # Remove only description hashtags explicitly represented in the supplied list.
    listed_tokens = {HASHTAG_CHARS.sub("", str(raw).lstrip("#").strip()).casefold()
                     for raw in (raw_hashtags if isinstance(raw_hashtags, (list, tuple)) else [])}
    if listed_tokens:
        description = re.sub(r"(?<!\w)#([\w]+)",
            lambda match: "" if match.group(1).casefold() in listed_tokens else match.group(0),
            description, flags=re.UNICODE)
    description = re.sub(r"[ \t]{2,}", " ", description).strip()
    description = re.sub(r"\bPart\s+1\s+of\s+1\.?", "", description, flags=re.IGNORECASE) if total == 1 else description
    if append_hashtags and hashtags:
        suffix_line = " ".join("#" + tag for tag in hashtags)
        separator = "\n\n" if description else ""
        while hashtags and len((separator + suffix_line).encode("utf-8")) >= description_byte_limit:
            hashtags.pop()
            suffix_line = " ".join("#" + tag for tag in hashtags)
        reserve = len((separator + suffix_line).encode("utf-8")) if hashtags else 0
        body_limit = max(0, description_byte_limit - reserve)
        description = description.encode("utf-8")[:body_limit].decode("utf-8", errors="ignore").rstrip()
        if hashtags:
            description += ("\n\n" if description else "") + suffix_line
    else:
        description = description.encode("utf-8")[:description_byte_limit].decode("utf-8", errors="ignore").rstrip()
    category = str(data.get("category_id", "22"))
    if category not in CATEGORY_IDS:
        category = "22"
    return {
        **data,
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "tags": _normalize_tags(data.get("tags", []), tag_budget),
        "category_id": category,
    }
