import base64
import re
from io import BytesIO

import pyotp
import qrcode
from django.apps import apps
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Value
from django.db.models.functions import Concat
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from analytics.services import (
    get_community_goal_context,
    get_member_badges,
    get_member_dashboard_context,
    get_member_reading_goal_progress,
    get_reading_twins,
    get_staff_dashboard_context,
)
from circulation.services import attach_queue_positions
from config.security import (
    LOGIN_MAX_ATTEMPTS,
    check_rate_limit,
    clear_login_failures,
    get_rate_limit_identity,
    is_login_locked,
    record_failed_login,
)

from .forms import (
    CustomAuthenticationForm,
    CustomPasswordChangeForm,
    MemberCreateForm,
    MemberPlanForm,
    MemberRegistrationForm,
    MemberSelfProfileForm,
    MemberUpdateForm,
    ReadingGoalForm,
    ReadingTwinSettingsForm,
    TwoFactorCodeForm,
)
from .models import ReadingGoal, User
from .permissions import (
    AdminRequiredMixin,
    MemberRequiredMixin,
    RoleRequiredMixin,
    StaffRequiredMixin,
    admin_required,
    safe_redirect,
    staff_required,
    user_has_role,
)
from .year_review import get_year_in_review_context, render_year_in_review_png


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
    """Render login page and authenticate users (challenging 2FA when enabled)."""

    template_name = 'accounts/login.html'
    authentication_form = CustomAuthenticationForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        posted_username = (request.POST.get('username') or '').strip()
        if is_login_locked(request, posted_username, scope='login'):
            form = self.get_form()
            form.add_error(
                None,
                'Too many failed login attempts. Your login is temporarily locked for 15 minutes.',
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        posted_username = (self.request.POST.get('username') or '').strip()
        attempts, locked = record_failed_login(self.request, posted_username, scope='login')
        if locked:
            form.add_error(
                None,
                'Too many failed login attempts. Your login is temporarily locked for 15 minutes.',
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        remaining = max(0, LOGIN_MAX_ATTEMPTS - attempts)
        if remaining <= 2:
            form.add_error(
                None,
                f'Warning: {remaining} attempt(s) remaining before temporary lockout.',
            )
        return super().form_invalid(form)

    def form_valid(self, form):
        user = form.get_user()
        clear_login_failures(self.request, user.username, scope='login')
        clear_login_failures(self.request, self.request.POST.get('username', ''), scope='login')
        if user.requires_two_factor():
            self.request.session['_2fa_user_id'] = user.pk
            self.request.session['_2fa_backend'] = getattr(
                user,
                'backend',
                'django.contrib.auth.backends.ModelBackend',
            )
            next_url = self.get_redirect_url()
            if next_url:
                self.request.session['_2fa_next'] = next_url
            return redirect('accounts:two_factor_verify')

        response = super().form_valid(form)
        user = self.request.user
        if (
            getattr(settings, 'REQUIRE_ADMIN_2FA', False)
            and (user.is_superuser or user.role == User.Role.ADMIN)
            and not user.requires_two_factor()
        ):
            messages.warning(
                self.request,
                'Two-factor authentication is mandatory for administrators. Please complete setup first.',
            )
            return redirect('accounts:two_factor_setup')

        messages.success(
            self.request,
            f'Welcome back, {user.get_full_name() or user.username}!',
        )
        return response


def two_factor_verify_view(request):
    """Verify TOTP or single-use backup code for a pending password-authenticated login."""
    if request.user.is_authenticated:
        return redirect('accounts:home')

    user_id = request.session.get('_2fa_user_id')
    if not user_id:
        return redirect('accounts:login')

    user = get_object_or_404(User, pk=user_id, is_active=True)

    if request.method == 'POST':
        if is_login_locked(request, user.username, scope='2fa'):
            request.session.pop('_2fa_user_id', None)
            request.session.pop('_2fa_backend', None)
            request.session.pop('_2fa_next', None)
            messages.error(
                request,
                'Too many failed 2FA verification attempts. Please try logging in again later.',
            )
            return redirect('accounts:login')

        form = TwoFactorCodeForm(request.POST)
        if form.is_valid():
            raw_code = form.cleaned_data['code']
            used_backup = False
            valid = user.verify_totp(raw_code)
            if not valid:
                valid = user.consume_backup_code(raw_code)
                used_backup = valid

            if valid:
                clear_login_failures(request, user.username, scope='2fa')
                backend = request.session.pop(
                    '_2fa_backend',
                    'django.contrib.auth.backends.ModelBackend',
                )
                request.session.pop('_2fa_user_id', None)
                next_url = request.session.pop('_2fa_next', None)
                login(request, user, backend=backend)
                if used_backup:
                    messages.info(
                        request,
                        f'Signed in with a backup code ({len(user.backup_codes)} backup code(s) remaining).',
                    )
                else:
                    messages.success(
                        request,
                        f'Welcome back, {user.get_full_name() or user.username}!',
                    )
                if next_url and url_has_allowed_host_and_scheme(
                    next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                ):
                    return redirect(next_url)
                return redirect('accounts:home')

            _, locked = record_failed_login(request, user.username, scope='2fa')
            if locked:
                request.session.pop('_2fa_user_id', None)
                request.session.pop('_2fa_backend', None)
                request.session.pop('_2fa_next', None)
                form.add_error(None, 'Too many invalid verification attempts. Please wait and sign in again.')
                return render(
                    request,
                    'accounts/two_factor_verify.html',
                    {'form': form, 'pending_user': user},
                    status=429,
                )
            form.add_error('code', 'Invalid authenticator code or backup code.')
    else:
        form = TwoFactorCodeForm()

    return render(
        request,
        'accounts/two_factor_verify.html',
        {'form': form, 'pending_user': user},
    )


@login_required
def two_factor_setup_view(request):
    """Enable, manage, regenerate backup codes for, or disable TOTP 2FA."""
    user = request.user
    is_admin_mandatory = bool(
        getattr(settings, 'REQUIRE_ADMIN_2FA', False)
        and (user.is_superuser or user.role == User.Role.ADMIN)
    )
    fresh_backup_codes = None

    if request.method == 'POST':
        action = request.POST.get('action', 'enable')

        if action == 'enable':
            pending_secret = request.session.get('_2fa_setup_secret')
            form = TwoFactorCodeForm(request.POST)
            if not pending_secret:
                messages.error(request, 'Your 2FA setup session expired. Please scan the new QR code.')
                return redirect('accounts:two_factor_setup')

            if form.is_valid():
                cleaned = re.sub(r'[\s-]+', '', form.cleaned_data['code'])
                if cleaned.isdigit() and pyotp.TOTP(pending_secret).verify(cleaned, valid_window=1):
                    user.totp_secret = pending_secret
                    user.is_2fa_enabled = True
                    user.save(update_fields=['totp_secret', 'is_2fa_enabled'])
                    fresh_backup_codes = user.generate_backup_codes(count=8)
                    request.session.pop('_2fa_setup_secret', None)
                    messages.success(
                        request,
                        'Two-factor authentication is now enabled. Save your backup codes securely.',
                    )
                else:
                    form.add_error('code', 'Code did not match. Ensure your device clock is accurate.')

        elif action == 'regenerate_backup':
            if not user.requires_two_factor():
                messages.error(request, 'Enable two-factor authentication before generating backup codes.')
                return redirect('accounts:two_factor_setup')
            fresh_backup_codes = user.generate_backup_codes(count=8)
            messages.success(request, 'Generated 8 new backup codes. Old backup codes are now invalid.')

        elif action == 'disable':
            if is_admin_mandatory:
                messages.error(
                    request,
                    'Administrator accounts cannot disable two-factor authentication while REQUIRE_ADMIN_2FA is active.',
                )
                return redirect('accounts:two_factor_setup')
            confirm_code = request.POST.get('confirm_code', '').strip()
            if (
                user.verify_totp(confirm_code)
                or user.consume_backup_code(confirm_code)
                or user.check_password(confirm_code)
            ):
                user.is_2fa_enabled = False
                user.totp_secret = ''
                user.backup_codes = []
                user.save(update_fields=['is_2fa_enabled', 'totp_secret', 'backup_codes'])
                messages.info(request, 'Two-factor authentication has been disabled.')
                return redirect('accounts:two_factor_setup')
            messages.error(
                request,
                'Enter your current 6-digit authenticator code, a backup code, or your password to disable 2FA.',
            )

    qr_data_uri = ''
    manual_secret = ''
    if not user.requires_two_factor():
        pending_secret = request.session.get('_2fa_setup_secret')
        if not pending_secret:
            pending_secret = pyotp.random_base32()
            request.session['_2fa_setup_secret'] = pending_secret
        manual_secret = pending_secret
        issuer = getattr(settings, 'TWO_FACTOR_ISSUER_NAME', 'LibraryHub')
        uri = pyotp.TOTP(pending_secret).provisioning_uri(
            name=user.username,
            issuer_name=issuer,
        )
        qr_b64 = base64.b64encode(_build_qr_png_bytes(uri)).decode('ascii')
        qr_data_uri = f'data:image/png;base64,{qr_b64}'

    return render(
        request,
        'accounts/two_factor_setup.html',
        {
            'is_2fa_enabled': user.requires_two_factor(),
            'is_admin_mandatory': is_admin_mandatory,
            'qr_data_uri': qr_data_uri,
            'manual_secret': manual_secret,
            'backup_codes_remaining': len(user.backup_codes or []),
            'fresh_backup_codes': fresh_backup_codes,
            'verify_form': TwoFactorCodeForm(),
        },
    )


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


def help_faq_view(request):
    """Render Help, borrowing/fine rules FAQ, keyboard shortcuts, and tour replay."""
    return render(request, 'accounts/help.html')


class AdminDashboardView(AdminRequiredMixin, TemplateView):
    """Landing dashboard for administrators with analytics widgets."""

    template_name = 'accounts/dashboard_admin.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(get_staff_dashboard_context(viewer=self.request.user))
        return context


class LibrarianDashboardView(StaffRequiredMixin, TemplateView):
    """Landing dashboard for librarians with analytics widgets."""

    template_name = 'accounts/dashboard_librarian.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(get_staff_dashboard_context(viewer=self.request.user))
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
    """Show the logged-in member's paginated borrowing history."""

    template_name = 'accounts/member_history.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        history_qs = _get_member_borrowing_history(self.request.user)
        paginator = Paginator(history_qs, 15)
        page_obj = paginator.get_page(self.request.GET.get('page'))
        context['borrowing_history'] = page_obj
        context['page_obj'] = page_obj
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
        past_list = [
            r for r in reservations
            if r.status in ('fulfilled', 'cancelled')
        ]
        past_paginator = Paginator(past_list, 12)
        past_page_obj = past_paginator.get_page(self.request.GET.get('page'))
        context['past_reservations'] = past_page_obj
        context['past_page_obj'] = past_page_obj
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
    is_admin_viewer = bool(
        request.user.is_superuser or request.user.role == User.Role.ADMIN
    )
    reading_goal = get_member_reading_goal_progress(member)
    community_goal = get_community_goal_context(member=member)
    return render(
        request,
        'accounts/member_detail.html',
        {
            'member': member,
            'borrowing_history': borrowing_history,
            'reading_timeline': reading_timeline,
            'is_staff_viewer': is_staff_viewer,
            'is_admin_viewer': is_admin_viewer,
            'plan_form': MemberPlanForm(instance=member) if is_admin_viewer else None,
            'plan_max_books': member.max_borrowing_limit(),
            'plan_loan_days': member.loan_duration_days(),
            'plan_is_expired': member.is_membership_expired(),
            'is_own_profile': request.user.pk == member.pk,
            'badges': get_member_badges(member),
            'reading_goal': reading_goal,
            'community_badges': community_goal['earned_community_badges'],
        },
    )


@admin_required
@require_POST
def member_plan_update_view(request, pk):
    """Allow admins to change a member's plan (Basic/Premium) and expiry date."""
    member = get_object_or_404(User, pk=pk, role=User.Role.MEMBER)
    form = MemberPlanForm(request.POST, instance=member)
    if form.is_valid():
        updated = form.save()
        exp_text = (
            f' (expires {updated.membership_expires_at:%b %d, %Y})'
            if updated.membership_expires_at
            else ' (no expiry set)'
        )
        messages.success(
            request,
            f'Updated {updated.username} to {updated.get_membership_plan_display()} plan{exp_text}.',
        )
    else:
        messages.error(request, 'Please select a valid membership plan and expiry date.')
    return safe_redirect(request, reverse('accounts:member_detail', args=[member.pk]))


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


@login_required
def reading_twin_view(request):
    """Opt-in Reading Twin matching settings and privacy-safe top 3 matches."""
    if request.method == 'POST':
        form = ReadingTwinSettingsForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            if request.user.reading_twin_opt_in:
                messages.success(
                    request,
                    f'Reading Twin enabled under nickname "{request.user.reading_twin_nickname}".',
                )
            else:
                messages.info(request, 'Reading Twin matching is turned off.')
            return safe_redirect(request, 'accounts:reading_twin')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = ReadingTwinSettingsForm(instance=request.user)

    reading_twins = get_reading_twins(request.user, limit=3)
    return render(
        request,
        'accounts/reading_twin.html',
        {
            'form': form,
            'reading_twins': reading_twins,
        },
    )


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


@login_required
@require_GET
def command_palette_search_view(request):
    """Role-aware JSON search for the Ctrl+K command palette (books, members for staff, pages & actions)."""
    allowed, _ = check_rate_limit(
        'command_search',
        get_rate_limit_identity(request),
        limit=45,
        window_seconds=60,
    )
    if not allowed:
        return JsonResponse(
            {'error': 'Too many search requests. Please wait a minute and try again.'},
            status=429,
        )

    q = (request.GET.get('q') or '').strip()
    q_lower = q.lower()
    user = request.user
    is_admin = bool(user.is_superuser or user.role == User.Role.ADMIN)
    is_staff = bool(is_admin or user.role == User.Role.LIBRARIAN)

    if is_staff:
        dashboard_url = reverse(
            'accounts:admin_dashboard' if is_admin else 'accounts:librarian_dashboard'
        )
        actions = [
            {
                'label': 'Issue Book',
                'hint': 'Checkout copy to member',
                'icon': 'bi-journal-plus',
                'url': reverse('circulation:issue_book'),
                'group': 'Actions',
            },
            {
                'label': 'Return Book',
                'hint': 'Check in return & calculate fine',
                'icon': 'bi-journal-check',
                'url': reverse('circulation:return_book'),
                'group': 'Actions',
            },
            {
                'label': 'Add Book',
                'hint': 'Register a new catalog volume',
                'icon': 'bi-plus-square',
                'url': reverse('catalog:book_create'),
                'group': 'Actions',
            },
            {
                'label': 'Add Member',
                'hint': 'Create member & generate code',
                'icon': 'bi-person-plus',
                'url': reverse('accounts:member_create'),
                'group': 'Actions',
            },
        ]
        pages = [
            {'label': 'Dashboard', 'hint': 'Insights & bento metrics', 'icon': 'bi-speedometer2', 'url': dashboard_url},
            {'label': 'Catalog', 'hint': 'Browse & manage catalog books', 'icon': 'bi-book', 'url': reverse('catalog:book_list')},
            {'label': 'Active Issues', 'hint': 'Currently checked-out books', 'icon': 'bi-hourglass-split', 'url': reverse('circulation:active_issues')},
            {'label': 'Overdue Issues', 'hint': 'Send reminders & inspect late items', 'icon': 'bi-exclamation-triangle', 'url': reverse('circulation:overdue_issues')},
            {'label': 'Full History', 'hint': 'Circulation ledger & fines', 'icon': 'bi-clock-history', 'url': reverse('circulation:issue_history')},
            {'label': 'Members', 'hint': 'Directory, cards & profiles', 'icon': 'bi-people', 'url': reverse('accounts:manage_members')},
            {'label': 'Categories', 'hint': 'Taxonomy & subjects', 'icon': 'bi-tags', 'url': reverse('catalog:category_list')},
            {'label': 'Book Requests', 'hint': 'Member acquisition requests', 'icon': 'bi-inbox', 'url': reverse('catalog:book_request_manage')},
            {'label': 'Book Donations', 'hint': 'Approve donated volumes', 'icon': 'bi-gift', 'url': reverse('catalog:donation_manage')},
            {'label': 'Study Rooms', 'hint': 'Schedule & room bookings', 'icon': 'bi-door-open', 'url': reverse('circulation:room_schedule')},
            {'label': 'Reports & Exports', 'hint': 'CSV, Excel & PDF exports', 'icon': 'bi-file-earmark-spreadsheet', 'url': reverse('analytics:reports')},
            {'label': 'Lost & Damaged', 'hint': 'Incident report & replacement fines', 'icon': 'bi-exclamation-octagon', 'url': reverse('analytics:lost_damaged_report')},
            {'label': 'Visual Shelf Map', 'hint': 'SVG floor plan & heatmap', 'icon': 'bi-map', 'url': reverse('analytics:shelf_map')},
            {'label': 'Review Moderation', 'hint': 'Moderate reader reviews', 'icon': 'bi-chat-square-quote', 'url': reverse('catalog:review_list')},
            {'label': 'Help & FAQ', 'hint': 'Rules, shortcuts & documentation', 'icon': 'bi-question-circle', 'url': reverse('help_faq')},
        ]
        if is_admin:
            pages.extend([
                {'label': 'Bulk Import Books', 'hint': 'CSV or Excel batch import with preview', 'icon': 'bi-file-earmark-arrow-up', 'url': reverse('catalog:bulk_import')},
                {'label': 'Inventory Health', 'hint': 'Stale & low-stock holdings', 'icon': 'bi-heart-pulse', 'url': reverse('analytics:inventory_health')},
                {'label': 'Audit Logs', 'hint': 'System audit trail', 'icon': 'bi-journal-text', 'url': reverse('analytics:audit_logs')},
                {'label': 'Manage Rooms', 'hint': 'Configure study rooms', 'icon': 'bi-sliders', 'url': reverse('circulation:room_manage')},
                {'label': 'Django Admin', 'hint': 'Database administration', 'icon': 'bi-shield-lock', 'url': '/admin/'},
            ])
        pages.insert(2, {'label': 'Barcode & QR Labels', 'hint': 'Printable A4 shelf sticker sheet', 'icon': 'bi-upc-scan', 'url': reverse('catalog:barcode_labels')})
    else:
        actions = [
            {
                'label': 'Discover Books',
                'hint': 'Search catalog, filters & voice search',
                'icon': 'bi-compass',
                'url': reverse('catalog:book_list'),
                'group': 'Actions',
            },
            {
                'label': 'My QR Library Card',
                'hint': 'Show or print your library ID',
                'icon': 'bi-qr-code',
                'url': reverse('accounts:member_card', args=[user.pk]),
                'group': 'Actions',
            },
            {
                'label': 'Request a Book',
                'hint': 'Suggest a title for acquisition',
                'icon': 'bi-journal-plus',
                'url': reverse('catalog:book_request_list'),
                'group': 'Actions',
            },
            {
                'label': 'Mystery Pick',
                'hint': 'Blind Date With a Book',
                'icon': 'bi-gift',
                'url': reverse('circulation:blind_date'),
                'group': 'Actions',
            },
        ]
        pages = [
            {'label': 'My Shelf (Home)', 'hint': 'Currently reading, holds & goals', 'icon': 'bi-house-door', 'url': reverse('accounts:member_dashboard')},
            {'label': 'Browse Books', 'hint': 'Full catalog & recommendations', 'icon': 'bi-book', 'url': reverse('catalog:book_list')},
            {'label': 'Reservations', 'hint': 'Active holds & queue position', 'icon': 'bi-bookmark-check', 'url': reverse('circulation:my_reservations')},
            {'label': 'Wishlist', 'hint': 'Saved titles & stock alerts', 'icon': 'bi-heart', 'url': reverse('circulation:wishlist')},
            {'label': 'My History', 'hint': 'Returned books & pass-it-on notes', 'icon': 'bi-clock-history', 'url': reverse('accounts:my_history')},
            {'label': 'Time Capsules', 'hint': 'Sealed & delivered notes', 'icon': 'bi-hourglass-split', 'url': reverse('circulation:my_capsules')},
            {'label': 'Year in Review', 'hint': 'Shareable reading year PNG card', 'icon': 'bi-stars', 'url': reverse('accounts:year_in_review')},
            {'label': 'Reading Twin', 'hint': 'Opt-in literary matches', 'icon': 'bi-people-fill', 'url': reverse('accounts:reading_twin')},
            {'label': 'Study Rooms', 'hint': 'Reserve a quiet study room', 'icon': 'bi-door-open', 'url': reverse('circulation:room_schedule')},
            {'label': 'Donate a Book', 'hint': 'Submit book donation for points', 'icon': 'bi-gift-fill', 'url': reverse('catalog:donation_list')},
            {'label': 'Help & FAQ', 'hint': 'Borrowing rules, shortcuts & onboarding tour', 'icon': 'bi-question-circle', 'url': reverse('help_faq')},
            {'label': 'My Profile', 'hint': 'Timeline, badges & reading goal', 'icon': 'bi-person-vcard', 'url': reverse('accounts:my_profile')},
        ]

    if q_lower:
        actions = [
            a for a in actions
            if q_lower in a['label'].lower() or q_lower in a['hint'].lower()
        ]
        pages = [
            p for p in pages
            if q_lower in p['label'].lower() or q_lower in p['hint'].lower()
        ]
    else:
        pages = pages[:6]

    book_model = apps.get_model('catalog', 'Book')
    books_qs = book_model.objects.select_related('category')
    if q:
        books_qs = books_qs.filter(
            Q(title__icontains=q)
            | Q(author__icontains=q)
            | Q(isbn__icontains=q)
            | Q(category__name__icontains=q)
        ).order_by('title')[:6]
    else:
        books_qs = books_qs.order_by('-created_at', 'title')[:4]

    books = [
        {
            'label': b.title,
            'hint': f'{b.author} · {b.available_copies}/{b.total_copies} avail',
            'badge': 'AVAILABLE' if b.is_available else 'ISSUED',
            'available': b.is_available,
            'icon': 'bi-journal-bookmark',
            'url': reverse('catalog:book_detail', args=[b.pk]),
        }
        for b in books_qs
    ]

    members = []
    if is_staff:
        members_qs = User.objects.filter(role=User.Role.MEMBER)
        if q:
            members_qs = members_qs.filter(
                Q(username__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(member_code__icontains=q)
                | Q(email__icontains=q)
            )
        members_qs = members_qs.order_by('username')[:5]
        members = [
            {
                'label': m.get_full_name() or m.username,
                'hint': m.member_code or m.username,
                'icon': 'bi-person-badge',
                'url': reverse('accounts:member_detail', args=[m.pk]),
            }
            for m in members_qs
        ]

    return JsonResponse({
        'actions': actions,
        'pages': pages,
        'books': books,
        'members': members,
    })


def _parse_review_year(raw_year: str | None) -> int:
    current_year = timezone.localdate().year
    try:
        parsed = int((raw_year or '').strip() or current_year)
    except (TypeError, ValueError):
        return current_year
    if parsed < 2000 or parsed > current_year + 1:
        return current_year
    return parsed


@login_required
def year_in_review_view(request):
    """Display the member's shareable Year in Review summary card."""
    target_year = _parse_review_year(request.GET.get('year'))
    review = get_year_in_review_context(request.user, year=target_year)
    return render(
        request,
        'accounts/year_in_review.html',
        {
            'review': review,
            'catalog_url': reverse('catalog:book_list'),
        },
    )


@login_required
def year_in_review_download_view(request):
    """Download the Year in Review summary card rendered as a PNG image."""
    target_year = _parse_review_year(request.GET.get('year'))
    review = get_year_in_review_context(request.user, year=target_year)
    png_bytes = render_year_in_review_png(review)
    response = HttpResponse(png_bytes, content_type='image/png')
    response['Content-Disposition'] = f'attachment; filename="libraryhub-reading-year-{target_year}.png"'
    return response
