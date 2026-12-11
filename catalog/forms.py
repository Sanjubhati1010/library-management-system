import re

from django import forms

from config.security import sanitize_plain_text, validate_safe_http_url

from .models import Book, BookDonation, BookNote, BookRequest, BookReview, Category


class CategoryForm(forms.ModelForm):
    """Form for creating and editing book categories."""

    class Meta:
        model = Category
        fields = ('name',)
        widgets = {
            'name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'e.g., Computer Science, Fiction, History',
                }
            ),
        }


class BookForm(forms.ModelForm):
    """Form for adding and editing books with ISBN normalization and copy validation."""

    isbn = forms.CharField(
        max_length=20,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Enter 10- or 13-digit ISBN (hyphens allowed)',
                'maxlength': '20',
            }
        ),
    )

    class Meta:
        model = Book
        fields = (
            'isbn',
            'title',
            'author',
            'category',
            'publisher',
            'publication_year',
            'pages',
            'language',
            'shelf_location',
            'total_copies',
            'available_copies',
            'cover_url',
            'description',
        )
        widgets = {
            'isbn': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Enter 10- or 13-digit ISBN (hyphens allowed)',
                    'maxlength': '20',
                }
            ),
            'title': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'Book title'}
            ),
            'author': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'Author name(s)'}
            ),
            'category': forms.Select(attrs={'class': 'form-select'}),
            'publisher': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'Publisher'}
            ),
            'publication_year': forms.NumberInput(
                attrs={'class': 'form-control', 'min': 1000, 'max': 2100, 'placeholder': 'e.g., 2018'}
            ),
            'pages': forms.NumberInput(
                attrs={'class': 'form-control', 'min': 1, 'placeholder': 'e.g., 352'}
            ),
            'language': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g., English'}
            ),
            'shelf_location': forms.TextInput(
                attrs={'class': 'form-control', 'placeholder': 'e.g., Aisle 3 - Shelf B'}
            ),
            'total_copies': forms.NumberInput(
                attrs={'class': 'form-control', 'min': 0}
            ),
            'available_copies': forms.NumberInput(
                attrs={'class': 'form-control', 'min': 0}
            ),
            'cover_url': forms.URLInput(
                attrs={'class': 'form-control', 'placeholder': 'https://...'}
            ),
            'description': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 4,
                    'placeholder': 'Brief summary or notes about the book...',
                }
            ),
        }

    def clean_title(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('title'), allow_newlines=False)

    def clean_author(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('author'), allow_newlines=False)

    def clean_publisher(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('publisher'), allow_newlines=False)

    def clean_description(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('description'))

    def clean_cover_url(self) -> str:
        return validate_safe_http_url(self.cleaned_data.get('cover_url'))

    def clean_isbn(self) -> str:
        raw_isbn = self.cleaned_data.get('isbn', '')
        cleaned = re.sub(r'[\s-]+', '', raw_isbn).upper()
        if not re.fullmatch(r'(\d{9}[\dX]|\d{13})', cleaned):
            raise forms.ValidationError(
                'Enter a valid 10- or 13-digit ISBN (hyphens are automatically removed).'
            )
        return cleaned

    def clean(self):
        cleaned_data = super().clean()
        total = cleaned_data.get('total_copies')
        available = cleaned_data.get('available_copies')
        if total is not None and available is not None and available > total:
            self.add_error(
                'available_copies',
                'Available copies cannot exceed total copies.',
            )
        return cleaned_data


class BookReviewForm(forms.ModelForm):
    """Form for submitting a 1-5 star rating and review on a book."""

    rating = forms.TypedChoiceField(
        choices=[
            (5, '5 Stars - Excellent'),
            (4, '4 Stars - Very Good'),
            (3, '3 Stars - Good'),
            (2, '2 Stars - Fair'),
            (1, '1 Star - Poor'),
        ],
        coerce=int,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = BookReview
        fields = ('rating', 'comment')
        widgets = {
            'comment': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Share your thoughts about this book (optional)...',
                }
            )
        }

    def clean_comment(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('comment'))


class BookRequestForm(forms.ModelForm):
    """Form for members to request acquisition of a new book."""

    class Meta:
        model = BookRequest
        fields = ('title', 'author', 'reason')
        widgets = {
            'title': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Exact or working title of the book',
                }
            ),
            'author': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Author name(s)',
                }
            ),
            'reason': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Why would this book be valuable to the library? (optional)',
                }
            ),
        }

    def clean_title(self) -> str:
        cleaned = sanitize_plain_text(self.cleaned_data.get('title'), allow_newlines=False)
        if not cleaned:
            raise forms.ValidationError('Please enter a valid book title.')
        return cleaned

    def clean_author(self) -> str:
        cleaned = sanitize_plain_text(self.cleaned_data.get('author'), allow_newlines=False)
        if not cleaned:
            raise forms.ValidationError('Please enter a valid author name.')
        return cleaned

    def clean_reason(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('reason'))


class BookRequestReviewForm(forms.ModelForm):
    """Form for staff to approve or reject a book request with an optional note."""

    status = forms.ChoiceField(
        choices=[
            (BookRequest.Status.APPROVED, 'Approve'),
            (BookRequest.Status.REJECTED, 'Reject'),
        ],
        widget=forms.Select(attrs={'class': 'form-select form-select-sm'}),
    )

    class Meta:
        model = BookRequest
        fields = ('status', 'admin_note')
        widgets = {
            'admin_note': forms.Textarea(
                attrs={
                    'class': 'form-control form-control-sm',
                    'rows': 2,
                    'placeholder': 'Optional note to the member...',
                }
            )
        }

    def clean_admin_note(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('admin_note'))


class BookDonationForm(forms.ModelForm):
    """Form for members to submit a book donation for catalog review and reward points."""

    isbn = forms.CharField(
        max_length=20,
        required=False,
        widget=forms.TextInput(
            attrs={
                'class': 'form-control',
                'placeholder': 'Optional 10- or 13-digit ISBN',
            }
        ),
    )

    class Meta:
        model = BookDonation
        fields = ('title', 'author', 'condition', 'isbn', 'notes')
        widgets = {
            'title': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Title of the book you are donating',
                }
            ),
            'author': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Author name(s)',
                }
            ),
            'condition': forms.Select(attrs={'class': 'form-select'}),
            'notes': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 2,
                    'placeholder': 'Edition, hardcover/paperback, or condition notes (optional)',
                }
            ),
        }

    def clean_title(self) -> str:
        cleaned = sanitize_plain_text(self.cleaned_data.get('title'), allow_newlines=False)
        if not cleaned:
            raise forms.ValidationError('Please enter a valid book title.')
        return cleaned

    def clean_author(self) -> str:
        cleaned = sanitize_plain_text(self.cleaned_data.get('author'), allow_newlines=False)
        if not cleaned:
            raise forms.ValidationError('Please enter a valid author name.')
        return cleaned

    def clean_notes(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('notes'))

    def clean_publisher(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('publisher'), allow_newlines=False)

    def clean_description(self) -> str:
        return sanitize_plain_text(self.cleaned_data.get('description'))

    def clean_cover_url(self) -> str:
        return validate_safe_http_url(self.cleaned_data.get('cover_url'))

    def clean_isbn(self) -> str:
        raw_isbn = (self.cleaned_data.get('isbn') or '').strip()
        if not raw_isbn:
            return ''
        cleaned = re.sub(r'[\s-]+', '', raw_isbn).upper()
        if not re.fullmatch(r'(\d{9}[\dX]|\d{13})', cleaned):
            raise forms.ValidationError(
                'Enter a valid 10- or 13-digit ISBN or leave blank.'
            )
        return cleaned


class BookNoteForm(forms.ModelForm):
    """Form for leaving a brief anonymous Pass-It-On note (max 200 chars)."""

    class Meta:
        model = BookNote
        fields = ('text',)
        widgets = {
            'text': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 2,
                    'maxlength': '200',
                    'placeholder': 'Leave a quiet note for the next reader (e.g., "Chapter 7 is unforgettable!")...',
                }
            )
        }

    def clean_text(self) -> str:
        cleaned = sanitize_plain_text(self.cleaned_data.get('text'), allow_newlines=False)
        if not cleaned:
            raise forms.ValidationError('Please enter a note without HTML or script tags.')
        return cleaned
