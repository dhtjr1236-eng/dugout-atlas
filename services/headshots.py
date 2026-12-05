"""Bounded headshot download and image preparation, executed only in workers."""
from __future__ import annotations

from io import BytesIO
import logging
from hashlib import sha256

import numpy as np
from PIL import Image, ImageDraw

from cache.file_cache import HeadshotCache
from services.base_http import async_get_bytes

HEADSHOT_URL = ('https://img.mlbstatic.com/mlb-photos/image/upload/'
                'd_people:generic:headshot:67:current.png/w_60,q_auto:best/'
                'v1/people/{mlbam_id}/headshot/67/current.png')


def circular_thumbnail(data: bytes) -> np.ndarray:
    """Decode a bounded image into a 32px circular RGBA thumbnail."""
    with Image.open(BytesIO(data)) as source:
        if source.width * source.height > 4_000_000:
            raise ValueError('Headshot dimensions too large')
        picture = source.convert('RGBA').resize((32, 32), Image.Resampling.LANCZOS)
    mask = Image.new('L', (32, 32))
    ImageDraw.Draw(mask).ellipse((0, 0, 31, 31), fill=255)
    # Preserve existing transparent pixels as well as the circular mask.
    alpha = np.minimum(np.asarray(picture.getchannel('A')), np.asarray(mask))
    picture.putalpha(Image.fromarray(alpha))
    return np.asarray(picture).copy()


# Dec 2026 MLB lockout graphic and standard unknown-ID silhouette, sampled at
# both app widths. Hash normalized pixels, not PNG bytes, to handle old caches.
_RACE_PLACEHOLDERS = frozenset({
    'af68784c07f3fa0df8ec60e9aed96152fd2de7d94274548f1f83770bee92ab11',
    'db0712e483d1cd38e75cbac97246fdc7a08efa1fc385a29e9fb2037597fd20f8',
})
_PROFILE_PLACEHOLDERS = frozenset({
    '8287a8560d287caa3e4e180cfc24c59d901ff3f0d8ce1c199ad5f53f26da6679',
    '042902f002b7ac05b57bf1417cfd11becdcaabf9bda35b239d1ea68f88ca2a86',
})


def _png(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def _race_photo(data: bytes) -> np.ndarray | None:
    thumbnail = circular_thumbnail(data)
    return None if sha256(thumbnail.tobytes()).hexdigest() in _RACE_PLACEHOLDERS else thumbnail


def _profile_photo(data: bytes) -> bytes | None:
    with Image.open(BytesIO(data)) as source:
        if source.width * source.height > 4_000_000:
            raise ValueError('Portrait dimensions too large')
        image = source.convert('RGBA')
    image.thumbnail((320, 400), Image.Resampling.LANCZOS)
    return None if sha256(image.tobytes()).hexdigest() in _PROFILE_PLACEHOLDERS else _png(image)


def _profile_cache() -> HeadshotCache:
    from config.settings import CACHE_DIR
    return HeadshotCache(CACHE_DIR / 'portraits')


def _cached(path, prepare):
    try:
        return prepare(path.read_bytes())
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


async def load_headshot(
    mlbam_id: int, cache: HeadshotCache | None = None, *, saved_only: bool = False,
) -> np.ndarray | None:
    """Return a real cached/downloaded Race marker, or None for the vector fallback."""
    try:
        cache = cache or HeadshotCache()
        thumbnail = _cached(cache.path_for(mlbam_id), _race_photo)
        if thumbnail is not None:
            return thumbnail
        if saved_only:
            portrait = _cached(_profile_cache().path_for(mlbam_id), _profile_photo)
            return _race_photo(portrait) if portrait is not None else None
        data = await async_get_bytes(HEADSHOT_URL.format(mlbam_id=mlbam_id), timeout=10, retries=1)
        thumbnail = _race_photo(data)
        if thumbnail is not None:
            try:
                cache.write(mlbam_id, _png(Image.fromarray(thumbnail)))
            except OSError:
                pass
        return thumbnail
    except Exception:
        logging.getLogger(__name__).warning('Headshot unavailable; using vector marker')
        return None


async def load_profile_portrait(mlbam_id: int, *, saved_only: bool = False) -> bytes | None:
    """Use a bounded, separately cached profile photo; keep real images during outages."""
    from cache.file_cache import FileCache
    existing = None
    try:
        cache = _profile_cache()
        path = cache.path_for(mlbam_id)
        existing = _cached(path, _profile_photo)
        if saved_only or (existing is not None and FileCache.is_fresh(path, 30)):
            return existing
        url = HEADSHOT_URL.replace('w_60,', 'w_320,').format(mlbam_id=mlbam_id)
        data = _profile_photo(await async_get_bytes(url, timeout=10, retries=1))
        if data is None:
            return existing
        try:
            cache.write(mlbam_id, data)
        except OSError:
            pass
        return data
    except Exception:
        logging.getLogger(__name__).warning('Official player portrait unavailable; using saved photo or illustration')
        return existing
