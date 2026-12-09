from django import forms
from django.utils import timezone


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
