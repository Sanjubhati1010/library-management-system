from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordChangeForm,
    UserCreationForm,
)

from config.security import sanitize_plain_text

from .models import ReadingGoal, User


def _apply_bootstrap_classes(form, placeholders=None):
    """Apply Bootstrap 5 classes and optional placeholders to form fields."""
    placeholders = placeholders or {}
    for name, field in form.fields.items():
        if isinstance(field.widget, forms.CheckboxInput):
            field.widget.attrs['class'] = 'form-check-input'
        else:
            field.widget.attrs['class'] = 'form-control'
        if name in placeholders:
            field.widget.attrs['placeholder'] = placeholders[name]


class CustomAuthenticationForm(AuthenticationForm):
    """Login form styled with Bootstrap 5 classes."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {
                'username': 'Enter your username',
                'password': 'Enter your password',
            },
        )
        self.fields['username'].widget.attrs['autofocus'] = True

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if getattr(user, 'role', '') == User.Role.MEMBER and not getattr(user, 'is_active_member', True):
            raise forms.ValidationError(
                'Your library membership is deactivated. Please contact a librarian to reactivate it.',
                code='inactive_member',
            )


class MemberRegistrationForm(UserCreationForm):
    """Self-service registration form creating member accounts by default."""

    first_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={'placeholder': 'First name'}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={'placeholder': 'Last name'}),
    )
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={'placeholder': 'you@example.com'}),
    )
    phone = forms.CharField(
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={'placeholder': '+1 555 0100 (optional)'}),
    )

    class Meta:
        model = User
        fields = ('username', 'first_name', 'last_name', 'email', 'phone')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {
                'username': 'Choose a username',
                'password1': 'Create a password',
                'password2': 'Confirm your password',
            },
        )

    def save(self, commit: bool = True) -> User:
        user = super().save(commit=False)
        user.role = User.Role.MEMBER
        user.is_active_member = True
        if not user.member_code:
            user.member_code = User.generate_member_code()
        if commit:
            user.save()
        return user


class MemberCreateForm(UserCreationForm):
    """Staff form to create a new library member with auto-generated member code."""

    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)
    phone = forms.CharField(max_length=20, required=False)
    is_active_member = forms.BooleanField(
        required=False,
        initial=True,
        label='Active member',
    )

    class Meta:
        model = User
        fields = (
            'username',
            'first_name',
            'last_name',
            'email',
            'phone',
            'is_active_member',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {
                'username': 'Member username',
                'first_name': 'First name',
                'last_name': 'Last name',
                'email': 'member@example.com',
                'phone': '+1 555 0100',
                'password1': 'Temporary password',
                'password2': 'Confirm password',
            },
        )

    def save(self, commit: bool = True) -> User:
        user = super().save(commit=False)
        user.role = User.Role.MEMBER
        user.is_active_member = bool(self.cleaned_data.get('is_active_member', True))
        if not user.member_code:
            user.member_code = User.generate_member_code()
        if commit:
            user.save()
        return user


class MemberUpdateForm(forms.ModelForm):
    """Staff form to edit an existing member's details and active status."""

    first_name = forms.CharField(max_length=150, required=True)
    last_name = forms.CharField(max_length=150, required=True)
    email = forms.EmailField(required=True)

    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'email', 'phone', 'is_active_member')
        labels = {
            'is_active_member': 'Active member',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {
                'phone': '+1 555 0100',
            },
        )


class MemberSelfProfileForm(forms.ModelForm):
    """Self-service form allowing members to update their phone number."""

    class Meta:
        model = User
        fields = ('phone',)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {'phone': 'Enter your phone number'},
        )


class CustomPasswordChangeForm(PasswordChangeForm):
    """Password change form styled with Bootstrap 5."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(
            self,
            {
                'old_password': 'Current password',
                'new_password1': 'New password',
                'new_password2': 'Confirm new password',
            },
        )


class ReadingGoalForm(forms.ModelForm):
    """Form allowing a member to set their yearly books-read target."""

    class Meta:
        model = ReadingGoal
        fields = ('target_books',)
        widgets = {
            'target_books': forms.NumberInput(
                attrs={
                    'class': 'form-control',
                    'min': 1,
                    'max': 500,
                    'placeholder': 'e.g., 12',
                }
            )
        }
        labels = {
            'target_books': 'Yearly Target (Books)',
        }


class TwoFactorCodeForm(forms.Form):
    """Form for entering a 6-digit authenticator TOTP code or a single-use backup code."""

    code = forms.CharField(
        max_length=32,
        required=True,
        label='Verification Code',
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-lg text-center lms-mono',
                'placeholder': '123456 or ABCD-EFGH',
                'autocomplete': 'one-time-code',
                'autofocus': True,
            }
        ),
    )


class ReadingTwinSettingsForm(forms.ModelForm):
    """Opt-in Reading Twin matching toggle and anonymous display nickname."""

    class Meta:
        model = User
        fields = ('reading_twin_opt_in', 'reading_twin_nickname')
        labels = {
            'reading_twin_opt_in': 'Show me my reading twin',
            'reading_twin_nickname': 'Anonymous Reading Twin Nickname',
        }
        widgets = {
            'reading_twin_opt_in': forms.CheckboxInput(
                attrs={'class': 'form-check-input', 'role': 'switch'}
            ),
            'reading_twin_nickname': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'maxlength': '40',
                    'placeholder': 'e.g., NightOwlReader, TeaLeaf, CosmosFox',
                }
            ),
        }

    def clean_reading_twin_nickname(self) -> str:
        raw = self.cleaned_data.get('reading_twin_nickname') or ''
        return sanitize_plain_text(raw, allow_newlines=False)[:40]

    def clean(self):
        cleaned = super().clean()
        opt_in = cleaned.get('reading_twin_opt_in')
        nickname = cleaned.get('reading_twin_nickname') or ''
        if opt_in and not nickname:
            self.add_error(
                'reading_twin_nickname',
                'Please choose an anonymous nickname to turn on Reading Twins.',
            )
        return cleaned


class MemberPlanForm(forms.ModelForm):
    """Admin-only form to switch a member between Basic and Premium plans and set expiry date."""

    class Meta:
        model = User
        fields = ('membership_plan', 'membership_expires_at')
        labels = {
            'membership_plan': 'Membership Plan',
            'membership_expires_at': 'Plan Expiry Date (optional)',
        }
        widgets = {
            'membership_plan': forms.Select(attrs={'class': 'form-select form-select-sm'}),
            'membership_expires_at': forms.DateInput(
                attrs={'class': 'form-control form-control-sm', 'type': 'date'}
            ),
        }
