import json
import re
from typing import Any

import requests
from django.conf import settings
from django.contrib.auth.models import AbstractBaseUser
from django.utils import timezone

from .models import Book, BookInsight, BookQuestionLog

ANTHROPIC_MESSAGES_URL = 'https://api.anthropic.com/v1/messages'
DAILY_BOOK_QUESTION_LIMIT = 10


class BookAIError(Exception):
    """Friendly error raised when Claude AI cannot fulfill a book request."""

    def __init__(self, message: str, status_code: int = 503, is_rate_limit: bool = False) -> None:
        """Initialize BookAIError with an HTTP-friendly status code and rate-limit flag."""
        super().__init__(message)
        self.status_code = status_code
        self.is_rate_limit = is_rate_limit


def is_book_ai_enabled() -> bool:
    """Return True only when ANTHROPIC_API_KEY is configured in environment/settings."""
    return bool((getattr(settings, 'ANTHROPIC_API_KEY', '') or '').strip())


def build_safe_book_metadata(book: Book) -> dict:
    """Extract only allowed catalog metadata fields — never full book text or user data."""
    return {
        'title': book.title,
        'author': book.author,
        'category': book.category.name if book.category else 'General',
        'description': (book.description or '').strip() or 'No catalog synopsis available.',
        'year': book.publication_year or 'Unknown',
    }


def _call_claude(system_prompt: str, user_prompt: str, max_tokens: int = 500) -> str:
    """Invoke Anthropic Messages API server-side and return normalized assistant text."""
    api_key = (getattr(settings, 'ANTHROPIC_API_KEY', '') or '').strip()
    if not api_key:
        raise BookAIError(
            'Ask this book is unavailable because no AI key is configured.',
            status_code=503,
        )

    model_name = getattr(settings, 'ANTHROPIC_MODEL', 'claude-3-5-haiku-latest')
    try:
        resp = requests.post(
            ANTHROPIC_MESSAGES_URL,
            headers={
                'x-api-key': api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            },
            json={
                'model': model_name,
                'max_tokens': max_tokens,
                'system': system_prompt,
                'messages': [{'role': 'user', 'content': user_prompt}],
            },
            timeout=12,
        )
        resp.raise_for_status()
        payload = resp.json()
    except requests.Timeout as exc:
        raise BookAIError(
            'The AI assistant took too long to respond. Please try again in a moment.',
            status_code=504,
        ) from exc
    except requests.RequestException as exc:
        raise BookAIError(
            'Unable to reach the AI assistant right now. Please try again shortly.',
            status_code=503,
        ) from exc
    except ValueError as exc:
        raise BookAIError(
            'Received an unreadable response from the AI assistant.',
            status_code=502,
        ) from exc

    content_blocks = payload.get('content') or []
    text = ''.join(
        blk.get('text', '')
        for blk in content_blocks
        if isinstance(blk, dict) and blk.get('type') == 'text'
    ).strip()

    if not text:
        raise BookAIError(
            'The AI assistant returned an empty response. Please try again.',
            status_code=502,
        )
    return text


def _parse_insight_json(raw_text: str) -> dict:
    """Parse JSON insight payload from Claude response (stripping optional markdown fences)."""
    cleaned = raw_text.strip()
    fence_match = re.search(r'```(?:json)?\s*(.*?)```', cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        data = json.loads(cleaned)
    except ValueError as exc:
        raise BookAIError(
            'Could not format the AI reader guide cleanly. Please try again.',
            status_code=502,
        ) from exc

    if not isinstance(data, dict):
        raise BookAIError(
            'Could not format the AI reader guide cleanly. Please try again.',
            status_code=502,
        )

    short_summary = str(data.get('short_summary') or '').strip()
    who_is_this_for = str(data.get('who_is_this_for') or '').strip()
    raw_questions = data.get('questions') or []
    questions = [str(q).strip() for q in raw_questions if str(q).strip()][:3]

    if not short_summary or not who_is_this_for or not questions:
        raise BookAIError(
            'The AI assistant returned an incomplete reader guide. Please try again.',
            status_code=502,
        )

    return {
        'short_summary': short_summary,
        'who_is_this_for': who_is_this_for,
        'questions': questions,
    }


def get_or_generate_book_insight(book: Book, force_refresh: bool = False) -> BookInsight:
    """Return cached DB BookInsight or generate and cache it using Claude metadata-only prompt."""
    existing = BookInsight.objects.filter(book=book).first()
    if existing is not None and not force_refresh:
        return existing

    meta = build_safe_book_metadata(book)
    system_prompt = (
        'You are a literary reading advisor for a library catalog. '
        'Use ONLY your own words based on the supplied book metadata. '
        'NEVER quote, reproduce, or recite copyrighted book text or excerpts. '
        'Respond strictly with a single valid JSON object with keys: '
        '"short_summary" (2-3 sentences), "who_is_this_for" (1-2 sentences), '
        'and "questions" (array of exactly 3 thoughtful pre-reading questions).'
    )
    user_prompt = (
        f"Book metadata:\n"
        f"- Title: {meta['title']}\n"
        f"- Author: {meta['author']}\n"
        f"- Category: {meta['category']}\n"
        f"- Publication Year: {meta['year']}\n"
        f"- Catalog Description: {meta['description']}\n"
    )

    raw_reply = _call_claude(system_prompt, user_prompt, max_tokens=500)
    parsed = _parse_insight_json(raw_reply)
    model_name = getattr(settings, 'ANTHROPIC_MODEL', 'claude-3-5-haiku-latest')

    insight, _ = BookInsight.objects.update_or_create(
        book=book,
        defaults={
            'short_summary': parsed['short_summary'],
            'who_is_this_for': parsed['who_is_this_for'],
            'discussion_questions': parsed['questions'],
            'model_name': model_name,
        },
    )
    return insight


def get_remaining_questions_today(member: AbstractBaseUser | None) -> int:
    """Return how many 'Ask about this book' questions the user still has today."""
    if not member or not getattr(member, 'is_authenticated', False):
        return 0
    used = BookQuestionLog.objects.filter(
        member=member,
        asked_on=timezone.localdate(),
    ).count()
    return max(0, DAILY_BOOK_QUESTION_LIMIT - used)


def ask_about_book(
    book: Book,
    member: AbstractBaseUser | None,
    raw_question: str,
) -> dict[str, Any]:
    """Answer a reader question about a book using metadata only, with daily rate limiting."""
    if not is_book_ai_enabled():
        raise BookAIError(
            'Ask this book is unavailable because no AI key is configured.',
            status_code=503,
        )

    cleaned_q = ' '.join((raw_question or '').strip().split())
    if not cleaned_q:
        raise BookAIError('Please type a question about this book.', status_code=400)
    if len(cleaned_q) > 300:
        raise BookAIError(
            'Please keep your question under 300 characters.',
            status_code=400,
        )

    today = timezone.localdate()
    used_today = BookQuestionLog.objects.filter(member=member, asked_on=today).count()
    if used_today >= DAILY_BOOK_QUESTION_LIMIT:
        raise BookAIError(
            f'Daily limit reached ({DAILY_BOOK_QUESTION_LIMIT} questions per day). Please try again tomorrow.',
            status_code=429,
            is_rate_limit=True,
        )

    meta = build_safe_book_metadata(book)
    system_prompt = (
        'You are a concise, helpful library reading companion answering a reader\'s '
        'question about a catalog book in your own words. '
        'Base your answer on the supplied book metadata without ever reproducing or '
        'quoting copyrighted book text. Keep answers clear, spoiler-conscious, and under 120 words.'
    )
    user_prompt = (
        f"Book metadata:\n"
        f"- Title: {meta['title']}\n"
        f"- Author: {meta['author']}\n"
        f"- Category: {meta['category']}\n"
        f"- Publication Year: {meta['year']}\n"
        f"- Catalog Description: {meta['description']}\n\n"
        f"Reader Question: {cleaned_q}"
    )

    answer = _call_claude(system_prompt, user_prompt, max_tokens=320)

    BookQuestionLog.objects.create(
        book=book,
        member=member,
        question=cleaned_q,
        asked_on=today,
    )
    remaining_after = max(0, DAILY_BOOK_QUESTION_LIMIT - (used_today + 1))

    return {
        'answer': answer,
        'remaining_today': remaining_after,
        'limit': DAILY_BOOK_QUESTION_LIMIT,
    }
