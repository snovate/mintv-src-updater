"""Extract explicit public media fields, never manufacture a platform URL."""
import urllib.parse


def _encrypted(resource):
    return any(str(resource.get(key, "")).lower() in ("true", "1", "drm")
               for key in ("encrypt", "encrypted", "encryption"))


def restricted(resource):
    """Check access requirements on this object; siblings remain independent."""
    if not isinstance(resource, dict):
        return False
    return any(resource.get(key) is True or str(resource.get(key, "")).lower() in ("true", "1")
               for key in ("requiresLogin", "requiresAuthorization"))


def protected(resource):
    if isinstance(resource, list):
        return any(protected(item) for item in resource)
    if not isinstance(resource, dict):
        return False
    if _encrypted(resource):
        return True
    properties = resource.get("custom_properties") or {}
    if isinstance(properties, dict) and (
            str(properties.get("encryption", "")).lower() in ("drm", "true")
            or properties.get("identification") is True):
        return True
    return any(protected(item) for item in resource.values() if isinstance(item, (dict, list)))


def candidates(resource):
    found = {}

    def walk(value, media_context=False, metadata=None):
        metadata = dict(metadata or {})
        if isinstance(value, list):
            for item in value:
                walk(item, media_context, metadata)
        elif isinstance(value, dict):
            if restricted(value) or _encrypted(value):
                return
            protection = value.get("custom_properties") or {}
            if isinstance(protection, dict) and (
                    str(protection.get("encryption", "")).lower() in ("drm", "true")
                    or protection.get("identification") is True):
                return
            if isinstance(value.get("headers"), dict):
                metadata["headers"] = value["headers"]
            if isinstance(value.get("expiresAt"), str):
                metadata["expiresAt"] = value["expiresAt"]
            for key in ("resolver", "resourceId"):
                if isinstance(value.get(key), str):
                    metadata[key] = value[key]
            label = value.get("label") or value.get("ti_format")
            if isinstance(label, str):
                metadata["label"] = label
            mime = str(value.get("mime_type") or value.get("mimeType") or value.get("content_type") or "").lower()
            context = media_context or mime.startswith("video/") or "mpegurl" in mime
            for key, child in value.items():
                if key.lower() in ("preview", "thumbnails", "cover", "poster", "headers", "expiresat"):
                    continue
                walk(child, context or key in ("ti_storages", "play_url", "playUrl", "video_url", "videoUrl"), metadata)
        elif isinstance(value, str):
            parsed = urllib.parse.urlsplit(value)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                return
            path = parsed.path.lower()
            if path.endswith((".jpg", ".jpeg", ".png", ".webp", ".html", ".pdf")):
                return
            if media_context or path.endswith((".mp4", ".m3u8", ".webm", ".mov")):
                found[value] = {**metadata, "url": value, "label": metadata.get("label", "")}

    walk(resource)
    return list(found.values())[:8]
