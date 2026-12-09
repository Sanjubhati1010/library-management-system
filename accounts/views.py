import base64
from io import BytesIO

import qrcode
from django.apps import apps
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from analytics.services import (
    get_member_badges,
    get_member_dashboard_context,
    get_member_reading_goal_progress,
    get_staff_dashboard_context,
)

from circulation.services import attach_queue_positions

from .forms import (
    CustomAuthenticationForm,
    CustomPasswordChangeForm,
    MemberCreateForm,
    MemberRegistrationForm,
    MemberSelfProfileForm,
    MemberUpdateForm,
    ReadingGoalForm,
)
from .models import ReadingGoal, User
from .permissions import (
    AdminRequiredMixin,
    MemberRequiredMixin,
    RoleRequiredMixin,
    StaffRequiredMixin,
    safe_redirect,
    staff_required,
    user_has_role,
)


def _can_view_member(request_user, target_member) -> bool:
    """Allow staff (admin/librarian) or the member themselves."""
    if user_has_role(request_user, (User.Role.ADMIN, User.Role.LIBRARIAN)):
        return True
    return request_user.is_authenticated and request_user.pk == target_member.pk


def _ensure_member_code(member: User) -> str:
    """Ensure the user has a member_code before generating a QR card."""
    if not member.member_code:
        member.member_code = User.generate_member_code()
        member.save(update_fields=['member_code'])
    return member.member_code


def _build_qr_png_bytes(payload: str) -> bytes:
    """Generate a PNG QR code image for the given text payload."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color='#0f172a', back_color='#ffffff')
    buffer = BytesIO()
    img.save(buffer, format='PNG')
    return buffer.getvalue()


def _get_member_borrowing_history(member: User):
    """Fetch borrowing history if circulation.Issue exists; otherwise return empty list."""
    try:
        issue_model = apps.get_model('circulation', 'Issue')
    except LookupError:
        return []
    return (
        issue_model.objects.filter(member=member)
        .select_related('book', 'book__category')
        .order_by('-issue_date', '-id')
    )


def _build_reading_timeline(issues) -> list[dict]:
    """Group a member's borrowing history chronologically by month with return timeliness tags."""
    groups: list[dict] = []
    index_by_key: dict[tuple[int, int], dict] = {}

    for issue in issues:
        dt = issue.issue_date
        key = (dt.year, dt.month)
        if key not in index_by_key:
            group = {
                'month_label': dt.strftime('%B %Y'),
                'entries': [],
            }
            index_by_key[key] = group
            groups.append(group)

        if issue.return_date:
            if issue.return_date <= issue.due_date:
                status_kind = 'on_time'
                status_label = 'On time'
            else:
                days_late = (issue.return_date - issue.due_date).days
                status_kind = 'late'
                status_label = f'Late ({days_late}d)'
        elif issue.is_overdue:
            status_kind = 'overdue'
            status_label = f'Overdue ({issue.days_overdue}d)'
        else:
            status_kind = 'active'
            status_label = 'Borrowed'

        index_by_key[key]['entries'].append({
            'issue': issue,
            'status_kind': status_kind,
            'status_label': status_label,
        })

    return groups


class CustomLoginView(LoginView):
    """Render login page and authenticate users."""

    template_name = 'accounts/login.html'
    authentication_form = CustomAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        response = super().form_valid(form)
        user = self.request.user
        messages.success(
            self.request,
            f'Welcome back, {user.get_full_name() or user.username}!',
        )
        return response


class CustomLogoutView(LogoutView):
    """Sign out the user via POST and show confirmation message."""

    next_page = reverse_lazy('accounts:login')

    def dispatch(self, request, *args, **kwargs):
        if request.method == 'POST' and request.user.is_authenticated:
            messages.info(request, 'You have been signed out.')
        return super().dispatch(request, *args, **kwargs)


def register_view(request):
    """Handle self-service member registration."""
    if request.user.is_authenticated:
        return redirect('accounts:home')

    if request.method == 'POST':
        form = MemberRegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(
                request,
                f'Account created! Your member code is {user.member_code}.',
            )
            return redirect('accounts:home')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = MemberRegistrationForm()

    return render(request, 'accounts/register.html', {'form': form})


@login_required
def home_redirect_view(request):
    """Redirect authenticated users to their role-specific landing page."""
    user = request.user
    if user.is_superuser or user.role == User.Role.ADMIN:
        return redirect('accounts:admin_dashboard')
    if user.role == User.Role.LIBRARIAN:
        return redirect('accounts:librarian_dashboard')
    return redirect('accounts:member_dashboard')


class AdminDashboardView(AdminRequiredMixin, TemplateView):
    """Landing dashboard for administrators with analytics widgets."""

    template_name = 'accounts/dashboard_admin.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(get_staff_dashboard_context())
        return context


class LibrarianDashboardView(StaffRequiredMixin, TemplateView):
    """Landing dashboard for librarians with analytics widgets."""

    template_name = 'accounts/dashboard_librarian.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(get_staff_dashboard_context())
        return context


class MemberDashboardView(MemberRequiredMixin, TemplateView):
    """Landing dashboard for library members with loans, history, and fines."""

    template_name = 'accounts/dashboard_member.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(get_member_dashboard_context(self.request.user))
        goal_obj = context['reading_goal'].get('goal')
        context['reading_goal_form'] = ReadingGoalForm(
            instance=goal_obj,
            initial={'target_books': goal_obj.target_books if goal_obj else 12},
        )
        return context


class BaseSectionPlaceholderView(TemplateView):
    """Shared template view for upcoming phase sections."""

    template_name = 'accounts/section_placeholder.html'
    section_title = ''
    section_subtitle = ''
    section_icon = 'bi-grid'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update({
            'section_title': self.section_title,
            'section_subtitle': self.section_subtitle,
            'section_icon': self.section_icon,
        })
        return context


class StaffWorkspacePlaceholderView(StaffRequiredMixin, BaseSectionPlaceholderView):
    """Role-guarded placeholder for staff management sections."""


class MemberCatalogPlaceholderView(RoleRequiredMixin, BaseSectionPlaceholderView):
    """Placeholder for catalog browsing accessible to all authenticated roles."""

    allowed_roles = (User.Role.ADMIN, User.Role.LIBRARIAN, User.Role.MEMBER)
    section_title = 'Browse Catalog'
    section_subtitle = 'Search books, check availability, and place reservations.'
    section_icon = 'bi-book'


class MemberSectionPlaceholderView(MemberRequiredMixin, BaseSectionPlaceholderView):
    """Role-guarded placeholder for member-only sections."""


class MemberHistoryView(MemberRequiredMixin, TemplateView):
    """Show the logged-in member's borrowing history."""

    template_name = 'accounts/member_history.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['borrowing_history'] = _get_member_borrowing_history(self.request.user)
        return context


class MemberReservationsView(MemberRequiredMixin, TemplateView):
    """Show the logged-in member's active and past reservations."""

    template_name = 'circulation/my_reservations.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        reservation_model = apps.get_model('circulation', 'Reservation')
        reservations = (
            reservation_model.objects.filter(member=self.request.user)
            .select_related('book', 'book__category')
            .order_by('-reserved_on', '-id')
        )
        context['active_reservations'] = attach_queue_positions([
            r for r in reservations
            if r.status in ('waiting', 'notified')
        ])
        context['past_reservations'] = [
            r for r in reservations
            if r.status in ('fulfilled', 'cancelled')
        ]
        return context


@staff_required
def member_list_view(request):
    """List library members with search by name, email, or member_code and pagination."""
    members = (
        User.objects.filter(role=User.Role.MEMBER)
        .annotate(full_name=Concat('first_name', Value(' '), 'last_name'))
        .order_by('-date_joined')
    )

    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    if query:
        members = members.filter(
            Q(username__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(full_name__icontains=query)
            | Q(email__icontains=query)
            | Q(member_code__icontains=query)
        )
    if status_filter == 'active':
        members = members.filter(is_active_member=True)
    elif status_filter == 'inactive':
        members = members.filter(is_active_member=False)

    paginator = Paginator(members, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    query_params = request.GET.copy()
    query_params.pop('page', None)

    return render(
        request,
        'accounts/member_list.html',
        {
            'page_obj': page_obj,
            'query': query,
            'status_filter': status_filter,
            'filter_querystring': query_params.urlencode(),
        },
    )


@staff_required
def member_create_view(request):
    """Create a new member account with an auto-generated member_code."""
    if request.method == 'POST':
        form = MemberCreateForm(request.POST)
        if form.is_valid():
            member = form.save()
            messages.success(
                request,
                f'Member "{member.username}" created with code {member.member_code}.',
            )
            return redirect('accounts:member_detail', pk=member.pk)
        messages.error(request, 'Please correct the errors below.')
    else:
        form = MemberCreateForm()

    return render(
        request,
        'accounts/member_form.html',
        {'form': form, 'is_edit': False},
    )


@staff_required
def member_edit_view(request, pk):
    """Edit an existing member's details and active status."""
    member = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        form = MemberUpdateForm(request.POST, instance=member)
        if form.is_valid():
            member = form.save()
            messages.success(request, f'Member "{member.username}" updated.')
            return redirect('accounts:member_detail', pk=member.pk)
        messages.error(request, 'Please correct the errors below.')
    else:
        form = MemberUpdateForm(instance=member)

    return render(
        request,
        'accounts/member_form.html',
        {'form': form, 'member': member, 'is_edit': True},
    )


@staff_required
@require_POST
def member_toggle_active_view(request, pk):
    """Toggle a member's is_active_member flag."""
    member = get_object_or_404(User, pk=pk)
    member.is_active_member = not member.is_active_member
    member.save(update_fields=['is_active_member'])
    state_label = 'activated' if member.is_active_member else 'deactivated'
    messages.info(request, f'Member "{member.username}" has been {state_label}.')
    return safe_redirect(request, reverse('accounts:member_detail', args=[member.pk]))


@login_required
def member_detail_view(request, pk):
    """Display member profile details and borrowing history."""
    member = get_object_or_404(User, pk=pk)
    if not _can_view_member(request.user, member):
        raise PermissionDenied

    borrowing_history = list(_get_member_borrowing_history(member))
    reading_timeline = _build_reading_timeline(borrowing_history)
    is_staff_viewer = user_has_role(
        request.user, (User.Role.ADMIN, User.Role.LIBRARIAN)
    )
    reading_goal = get_member_reading_goal_progress(member)
    return render(
        request,
        'accounts/member_detail.html',
        {
            'member': member,
            'borrowing_history': borrowing_history,
            'reading_timeline': reading_timeline,
            'is_staff_viewer': is_staff_viewer,
            'is_own_profile': request.user.pk == member.pk,
            'badges': get_member_badges(member),
            'reading_goal': reading_goal,
        },
    )


@login_required
@require_POST
def set_reading_goal_view(request):
    """Create or update the logged-in user's yearly reading goal."""
    year = timezone.localdate().year
    goal = ReadingGoal.objects.filter(member=request.user, year=year).first()
    form = ReadingGoalForm(request.POST, instance=goal)
    if form.is_valid():
        saved = form.save(commit=False)
        saved.member = request.user
        saved.year = year
        saved.save()
        messages.success(
            request,
            f'Your {year} reading goal is set to {saved.target_books} book(s)!',
        )
    else:
        error_text = '; '.join(
            f'{field}: {", ".join(errs)}' for field, errs in form.errors.items()
        )
        messages.error(request, f'Invalid reading goal: {error_text}')

    return safe_redirect(request, 'accounts:member_dashboard')


@login_required
def my_profile_view(request):
    """Show the currently logged-in user's profile."""
    return member_detail_view(request, pk=request.user.pk)


@login_required
def profile_edit_view(request):
    """Allow logged-in users to edit their own phone number."""
    if request.method == 'POST':
        form = MemberSelfProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Your phone number has been updated.')
            return redirect('accounts:my_profile')
        messages.error(request, 'Please correct the errors below.')
    else:
        form = MemberSelfProfileForm(instance=request.user)

    return render(request, 'accounts/profile_edit.html', {'form': form})


class CustomPasswordChangeView(LoginRequiredMixin, PasswordChangeView):
    """Allow logged-in users to change their password."""

    form_class = CustomPasswordChangeForm
    template_name = 'accounts/password_change.html'
    success_url = reverse_lazy('accounts:my_profile')

    def form_valid(self, form):
        messages.success(self.request, 'Your password has been updated.')
        return super().form_valid(form)


@login_required
def member_card_view(request, pk):
    """Render a printable QR library ID card for the member."""
    member = get_object_or_404(User, pk=pk)
    if not _can_view_member(request.user, member):
        raise PermissionDenied

    code = _ensure_member_code(member)
    qr_b64 = base64.b64encode(_build_qr_png_bytes(code)).decode('ascii')

    return render(
        request,
        'accounts/member_card.html',
        {
            'member': member,
            'qr_data_uri': f'data:image/png;base64,{qr_b64}',
        },
    )


@login_required
def member_qr_image_view(request, pk):
    """Return a PNG QR code image generated from the member's member_code."""
    member = get_object_or_404(User, pk=pk)
    if not _can_view_member(request.user, member):
        raise PermissionDenied

    code = _ensure_member_code(member)
    return HttpResponse(_build_qr_png_bytes(code), content_type='image/png')
