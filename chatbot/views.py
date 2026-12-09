import json

from django.http import JsonResponse
from django.views.decorators.http import require_POST

from .services import generate_chatbot_reply


@require_POST
def chatbot_ask_view(request):
    """Handle JSON chatbot prompts and return rule-based or optional AI assistant replies."""
    raw_message = ''
    if request.content_type and 'application/json' in request.content_type:
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
            raw_message = str(payload.get('message', ''))
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Invalid JSON payload.'}, status=400)
    else:
        raw_message = request.POST.get('message', '')

    if len(raw_message) > 500:
        return JsonResponse(
            {'error': 'Message must be 500 characters or fewer.'},
            status=400,
        )

    result = generate_chatbot_reply(request.user, raw_message)
    return JsonResponse(result)
