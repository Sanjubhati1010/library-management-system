import json

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from config.security import check_rate_limit, get_rate_limit_identity, sanitize_plain_text

from .services import generate_chatbot_reply


@require_POST
def chatbot_ask_view(request):
    """Handle JSON chatbot prompts with rate limiting and return assistant replies."""
    allowed, _ = check_rate_limit(
        'chatbot',
        get_rate_limit_identity(request),
        limit=20,
        window_seconds=60,
    )
    if not allowed:
        return JsonResponse(
            {'error': 'Too many chatbot requests. Please wait a minute before asking again.'},
            status=429,
        )
    raw_message = ''
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
            raw_message = str(payload.get('message', ''))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)
    else:
        raw_message = request.POST.get('message', '')

    raw_message = sanitize_plain_text(raw_message, allow_newlines=False)
    if len(raw_message) > 500:
        return JsonResponse(
            {'error': 'Message must be 500 characters or fewer.'},
            status=400,
        )

    result = generate_chatbot_reply(request.user, raw_message)
    return JsonResponse(result)
