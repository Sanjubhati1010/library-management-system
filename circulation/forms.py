from decimal import Decimal

from django import forms
from django.utils import timezone

from config.security import sanitize_plain_text

from .models import BlindDatePick, Issue, Room


class IssueBookForm(forms.Form):
    """Form for selecting a member and book when issuing a copy."""

    member = forms.IntegerField(widget=forms.Select(attrs={'class': 'form-select'}))
    book = forms.IntegerField(widget=forms.Select(attrs={'class': 'form-select'}))


class ReturnBookForm(forms.Form):
    """Form for capturing return date when checking a book back in."""

    issue_id = forms.IntegerField(widget=forms.HiddenInput())
    return_date = forms.DateField(
        required=False,
        initial=timezone.localdate,
        widget=forms.DateInput(
            attrs={'class': 'form-control form-control-sm', 'type': 'date'}
        ),
    )
    reader_note = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-sm',
                'maxlength': '200',
                'placeholder': 'Leave a note for the next reader (optional)',
            }
        ),
    )
    time_capsule_message = forms.CharField(
        max_length=1000,
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control form-control-sm',
                'maxlength': '1000',
                'placeholder': 'Time capsule to your future self (+6 months, optional)',
            }
        ),
    )

    def clean_reader_note(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('reader_note'), allow_newlines=False)[:200]

    def clean_time_capsule_message(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('time_capsule_message'))[:1000]


class LostDamagedForm(forms.Form):
    """Form for marking an active issue as Lost or Damaged with charges and notes."""

    condition_status = forms.ChoiceField(
        choices=[
            (Issue.ConditionStatus.LOST, 'Lost (Reduces total stock by 1 & closes issue)'),
            (Issue.ConditionStatus.DAMAGED, 'Damaged (Assesses damage fine & closes issue)'),
        ],
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    replacement_cost = forms.DecimalField(
        min_value=Decimal('0.00'),
        max_digits=8,
        decimal_places=2,
        initial=Decimal('0.00'),
        widget=forms.NumberInput(
            attrs={'class': 'form-control', 'step': '0.01', 'min': '0', 'placeholder': '0.00'}
        ),
    )
    reduce_copies = forms.BooleanField(
        required=False,
        label='Withdraw damaged copy from total stock (reduce total copies by 1)',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    notes = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Describe damage, loss circumstances, or replacement details...',
            }
        ),
    )

    def clean_notes(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('notes'))


class RoomForm(forms.ModelForm):
    """Admin form for creating or editing a library study room."""

    class Meta:
        model = Room
        fields = ('name', 'capacity', 'location', 'amenities', 'is_active')
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., Quiet Pod A'}),
            'capacity': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 50}),
            'location': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 2nd Floor · East Wing'}),
            'amenities': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Whiteboard, Power, Wi-Fi'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class RoomBookingForm(forms.Form):
    """Form for booking an available study room time slot (max 2 hours)."""

    room = forms.ModelChoiceField(
        queryset=Room.objects.filter(is_active=True),
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    date = forms.DateField(
        initial=timezone.localdate,
        widget=forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
    )
    start_time = forms.TimeField(
        widget=forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
    )
    end_time = forms.TimeField(
        widget=forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
    )
    purpose = forms.CharField(
        max_length=200,
        required=False,
        widget=forms.TextInput(
            attrs={'class': 'form-control', 'placeholder': 'Solo study, exam prep, group review (optional)'}
        ),
    )

    def clean_purpose(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('purpose'), allow_newlines=False)[:200]


class BlindDateRequestForm(forms.Form):
    """Member preferences for drawing a Mystery Pick Blind Date book."""

    genre = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    mood = forms.ChoiceField(
        choices=BlindDatePick.Mood.choices,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    def __init__(self, *args, categories=None, **kwargs):
        super().__init__(*args, **kwargs)
        genre_choices = [('', 'Surprise me (Any genre)')]
        if categories is not None:
            genre_choices.extend((str(c.pk), c.name) for c in categories)
        self.fields['genre'].choices = genre_choices
