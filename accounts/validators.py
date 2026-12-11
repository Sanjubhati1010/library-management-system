"""Custom password strength validators enforcing complexity rules."""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


class StrongPasswordValidator:
    """Require at least one uppercase letter, lowercase letter, digit, and special character."""

    _SPECIAL_RE = re.compile(r'[^A-Za-z0-9\s]')

    def validate(self, password: str, user=None) -> None:
        errors = []
        if not any(ch.isupper() for ch in password):
            errors.append(_('Include at least one uppercase letter (A-Z).'))
        if not any(ch.islower() for ch in password):
            errors.append(_('Include at least one lowercase letter (a-z).'))
        if not any(ch.isdigit() for ch in password):
            errors.append(_('Include at least one digit (0-9).'))
        if not self._SPECIAL_RE.search(password):
            errors.append(_('Include at least one special character (e.g., !@#$%^&*).'))

        if errors:
            raise ValidationError(errors, code='password_too_weak')

    def get_help_text(self) -> str:
        return _(
            'Your password must contain at least one uppercase letter, one lowercase letter, '
            'one digit, and one special character.'
        )
