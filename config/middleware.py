"""Production safety middleware for validating incoming file uploads."""

import os

from django.core.exceptions import ValidationError
from django.http import JsonResponse

from .security import validate_uploaded_image

SPREADSHEET_EXTENSIONS = frozenset({'.csv', '.xlsx'})
MAX_SPREADSHEET_BYTES = 5 * 1024 * 1024  # 5 MB


def _validate_bulk_spreadsheet(uploaded_file) -> None:
    filename = (getattr(uploaded_file, 'name', '') or '').strip()
    ext = os.path.splitext(filename)[1].lower()
    if ext not in SPREADSHEET_EXTENSIONS:
        raise ValidationError('Bulk import accepts only .csv or .xlsx files.')
    size = getattr(uploaded_file, 'size', 0) or 0
    if size <= 0:
        raise ValidationError('Uploaded spreadsheet cannot be empty.')
    if size > MAX_SPREADSHEET_BYTES:
        raise ValidationError('Uploaded spreadsheet must be 5 MB or smaller.')


class UploadValidationMiddleware:
    """Enforce strict file type and size limits on any multipart upload request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ('POST', 'PUT', 'PATCH') and request.FILES:
            is_bulk_import = request.path.rstrip('/').endswith('/catalog/import')
            for _, uploaded_file in request.FILES.items():
                try:
                    if is_bulk_import:
                        _validate_bulk_spreadsheet(uploaded_file)
                    else:
                        validate_uploaded_image(uploaded_file)
                except ValidationError as exc:
                    message = exc.messages[0] if exc.messages else str(exc)
                    return JsonResponse({'error': message}, status=400)
        return self.get_response(request)
