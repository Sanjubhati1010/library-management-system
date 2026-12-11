"""Shared security utilities: rate limiting, login lockout, upload validation, and sanitization."""

import os
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError

LOGIN_MAX_ATTEMPTS = int(os.environ.get('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', '5') or '5')
LOGIN_LOCKOUT_SECONDS = int(os.environ.get('LOGIN_RATE_LIMIT_LOCKOUT_SECONDS', '900') or '900')

MAX_IMAGE_UPLOAD_BYTES = int(
    getattr(settings, 'MAX_IMAGE_UPLOAD_BYTES', 2 * 1024 * 1024)
)
ALLOWED_IMAGE_EXTENSIONS = frozenset(
    getattr(settings, 'ALLOWED_IMAGE_EXTENSIONS', ('.jpg', '.jpeg', '.png', '.webp'))
)
ALLOWED_IMAGE_FORMATS = frozenset({'JPEG', 'PNG', 'WEBP'})
ALLOWED_IMAGE_MIME_TYPES = frozenset({'image/jpeg', 'image/png', 'image/webp'})

_SCRIPT_STYLE_RE = re.compile(
    r'<\s*(script|style|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>',
    re.IGNORECASE | re.DOTALL,
)
_DANGEROUS_SCHEME_RE = re.compile(r'(?:javascript|vbscript|data\s*:\s*text/html)\s*:', re.IGNORECASE)
_EVENT_HANDLER_RE = re.compile(r'\bon[a-z]{2,20}\s*=', re.IGNORECASE)
_CONTROL_CHARS_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')


class _PlainTextExtractor(HTMLParser):
    """Strip HTML tags cleanly while preserving literal text content."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def handle_entityref(self, name: str) -> None:
        self._parts.append(f'&{name};')

    def handle_charref(self, name: str) -> None:
        self._parts.append(f'&#{name};')

    def get_text(self) -> str:
        return ''.join(self._parts)


def get_client_ip(request) -> str:
    """Extract client IP address safely for rate limiting."""
    if getattr(settings, 'USE_X_FORWARDED_FOR', False):
        forwarded = (request.META.get('HTTP_X_FORWARDED_FOR') or '').strip()
        if forwarded:
            first_ip = forwarded.split(',')[0].strip()
            if first_ip:
                return first_ip
    return (request.META.get('REMOTE_ADDR') or 'unknown').strip() or 'unknown'


def get_rate_limit_identity(request) -> str:
    """Return a cache key identity combining authenticated user ID or client IP."""
    user = getattr(request, 'user', None)
    if user is not None and getattr(user, 'is_authenticated', False):
        return f'u:{user.pk}:{get_client_ip(request)}'
    return f'ip:{get_client_ip(request)}'


def check_rate_limit(scope: str, identity: str, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Increment sliding counter in Django cache and return (allowed, remaining)."""
    safe_identity = re.sub(r'[^A-Za-z0-9_.:-]', '_', identity)[:120]
    cache_key = f'rl:{scope}:{safe_identity}'

    created = cache.add(cache_key, 1, timeout=window_seconds)
    if created:
        return True, max(0, limit - 1)

    try:
        current = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=window_seconds)
        return True, max(0, limit - 1)

    if current > limit:
        return False, 0
    return True, max(0, limit - current)


def _login_cache_keys(request, username: str) -> tuple[str, str]:
    ip = re.sub(r'[^A-Za-z0-9_.:-]', '_', get_client_ip(request))[:80]
    uname = re.sub(r'[^A-Za-z0-9_.:-]', '_', (username or '').strip().lower())[:80] or '_'
    return f'login_fail:acct:{ip}:{uname}', f'login_fail:ip:{ip}'


def is_login_locked(request, username: str, scope: str = 'login') -> bool:
    """Return True when failed attempts reached LOGIN_MAX_ATTEMPTS within the lockout window."""
    acct_key, ip_key = _login_cache_keys(request, username)
    acct_count = int(cache.get(f'{scope}:{acct_key}', 0) or 0)
    ip_count = int(cache.get(f'{scope}:{ip_key}', 0) or 0)
    return acct_count >= LOGIN_MAX_ATTEMPTS or ip_count >= (LOGIN_MAX_ATTEMPTS * 3)


def record_failed_login(request, username: str, scope: str = 'login') -> tuple[int, bool]:
    """Record a failed auth attempt and return (attempts_for_account, is_locked)."""
    acct_key, ip_key = _login_cache_keys(request, username)
    acct_full = f'{scope}:{acct_key}'
    ip_full = f'{scope}:{ip_key}'

    if cache.add(acct_full, 1, timeout=LOGIN_LOCKOUT_SECONDS):
        acct_count = 1
    else:
        try:
            acct_count = cache.incr(acct_full)
        except ValueError:
            cache.set(acct_full, 1, timeout=LOGIN_LOCKOUT_SECONDS)
            acct_count = 1
        else:
            cache.touch(acct_full, timeout=LOGIN_LOCKOUT_SECONDS)

    if cache.add(ip_full, 1, timeout=LOGIN_LOCKOUT_SECONDS):
        ip_count = 1
    else:
        try:
            ip_count = cache.incr(ip_full)
        except ValueError:
            cache.set(ip_full, 1, timeout=LOGIN_LOCKOUT_SECONDS)
            ip_count = 1
        else:
            cache.touch(ip_full, timeout=LOGIN_LOCKOUT_SECONDS)

    locked = acct_count >= LOGIN_MAX_ATTEMPTS or ip_count >= (LOGIN_MAX_ATTEMPTS * 3)
    return acct_count, locked


def clear_login_failures(request, username: str, scope: str = 'login') -> None:
    """Clear tracked failed login attempts after successful verification."""
    acct_key, _ = _login_cache_keys(request, username)
    cache.delete(f'{scope}:{acct_key}')


def sanitize_plain_text(raw_text: str | None, *, allow_newlines: bool = True) -> str:
    """Strip HTML tags, script/style payloads, and control characters from user text."""
    text = raw_text or ''
    if not text:
        return ''

    text = _CONTROL_CHARS_RE.sub('', text)
    if not allow_newlines:
        text = text.replace('\r', ' ').replace('\n', ' ').replace('\t', ' ')
    else:
        text = text.replace('\r\n', '\n').replace('\r', '\n')

    # Iteratively unwrap nested tags/scripts until plain text stabilizes
    previous = None
    while text != previous:
        previous = text
        text = _SCRIPT_STYLE_RE.sub('', text)
        parser = _PlainTextExtractor()
        parser.feed(text)
        parser.close()
        text = parser.get_text()

    text = _DANGEROUS_SCHEME_RE.sub('', text)
    text = _EVENT_HANDLER_RE.sub('', text)
    return text.strip()


def validate_safe_http_url(value: str | None) -> str:
    """Ensure external URLs use only http/https schemes."""
    cleaned = (value or '').strip()
    if not cleaned:
        return ''
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ('http', 'https'):
        raise ValidationError('Only http:// or https:// URLs are allowed.')
    return cleaned


def validate_uploaded_image(uploaded_file) -> None:
    """Strictly validate uploaded images by extension, MIME type, file size, and PIL verification."""
    if uploaded_file is None:
        return

    filename = (getattr(uploaded_file, 'name', '') or '').strip()
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        allowed = ', '.join(sorted(ALLOWED_IMAGE_EXTENSIONS))
        raise ValidationError(f'Unsupported image file type. Allowed types: {allowed}.')

    size = getattr(uploaded_file, 'size', 0) or 0
    max_mb = MAX_IMAGE_UPLOAD_BYTES / (1024 * 1024)
    if size <= 0:
        raise ValidationError('Uploaded file cannot be empty.')
    if size > MAX_IMAGE_UPLOAD_BYTES:
        raise ValidationError(f'Image file size must not exceed {max_mb:.1f} MB.')

    content_type = (getattr(uploaded_file, 'content_type', '') or '').lower().split(';')[0].strip()
    if content_type and content_type not in ALLOWED_IMAGE_MIME_TYPES:
        raise ValidationError('Invalid image content type. Allowed: JPEG, PNG, WebP.')

    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else None
    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            img_format = (img.format or '').upper()
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValidationError('Uploaded file is not a valid image.') from exc
    finally:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos or 0)

    if img_format not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError('Uploaded image format must be JPEG, PNG, or WebP.')
