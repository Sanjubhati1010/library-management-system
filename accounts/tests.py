from datetime import timedelta

import pyotp
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalog.models import Book, Category
from circulation.models import Issue

User = get_user_model()


class AuthenticationAndRoleTests(TestCase):
    """Verify auth pages, role-based redirects, access rules, and layout elements."""

    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='admin_u',
            password='Password123!',
            email='admin_u@example.com',
            role=User.Role.ADMIN,
        )
        self.librarian_user = User.objects.create_user(
            username='librarian_u',
            password='Password123!',
            email='librarian_u@example.com',
            role=User.Role.LIBRARIAN,
        )
        self.member_user = User.objects.create_user(
            username='member_u',
            password='Password123!',
            first_name='Alice',
            last_name='Reader',
            email='member_u@example.com',
            role=User.Role.MEMBER,
            member_code=f'LIB-{timezone.now().year}-0001',
        )

    def test_login_and_register_pages_render(self):
        login_resp = self.client.get(reverse('accounts:login'))
        register_resp = self.client.get(reverse('accounts:register'))

        self.assertEqual(login_resp.status_code, 200)
        self.assertEqual(register_resp.status_code, 200)
        self.assertContains(login_resp, 'data-bs-theme')
        self.assertContains(login_resp, 'localStorage')
        self.assertContains(login_resp, 'themeToggle')

    def test_member_registration_defaults_to_member_role(self):
        resp = self.client.post(
            reverse('accounts:register'),
            {
                'username': 'newmember',
                'first_name': 'Ada',
                'last_name': 'Lovelace',
                'email': 'ada@example.com',
                'phone': '555-0199',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        created = User.objects.get(username='newmember')
        self.assertEqual(created.role, User.Role.MEMBER)
        self.assertTrue(created.is_active_member)
        self.assertRegex(created.member_code, rf'^LIB-{timezone.now().year}-\d{{4}}$')
        self.assertRedirects(resp, reverse('accounts:member_dashboard'))

    def test_home_redirects_by_role(self):
        self.client.force_login(self.admin_user)
        self.assertRedirects(
            self.client.get(reverse('home')),
            reverse('accounts:admin_dashboard'),
        )

        self.client.force_login(self.librarian_user)
        self.assertRedirects(
            self.client.get(reverse('home')),
            reverse('accounts:librarian_dashboard'),
        )

        self.client.force_login(self.member_user)
        self.assertRedirects(
            self.client.get(reverse('home')),
            reverse('accounts:member_dashboard'),
        )

    def test_member_access_control_and_navbar(self):
        self.client.force_login(self.member_user)

        for url_name in (
            'accounts:member_dashboard',
            'accounts:browse_books',
            'accounts:my_reservations',
            'accounts:my_history',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, url_name)

        dash_resp = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(dash_resp, 'Browse Books')
        self.assertContains(dash_resp, 'Reservations')
        self.assertNotContains(dash_resp, 'Manage Books')

        for forbidden_name in (
            'accounts:admin_dashboard',
            'accounts:librarian_dashboard',
            'accounts:manage_books',
            'accounts:manage_members',
            'accounts:manage_circulation',
        ):
            resp = self.client.get(reverse(forbidden_name))
            self.assertEqual(resp.status_code, 403, forbidden_name)

    def test_librarian_access_control(self):
        self.client.force_login(self.librarian_user)

        for url_name in (
            'accounts:librarian_dashboard',
            'accounts:manage_books',
            'accounts:manage_members',
            'accounts:manage_circulation',
            'accounts:browse_books',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, url_name)

        self.assertEqual(
            self.client.get(reverse('accounts:admin_dashboard')).status_code,
            403,
        )

    def test_admin_access_control_and_logout(self):
        self.client.force_login(self.admin_user)
        for url_name in (
            'accounts:admin_dashboard',
            'accounts:librarian_dashboard',
            'accounts:manage_books',
            'accounts:manage_members',
            'accounts:manage_circulation',
            'accounts:browse_books',
        ):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, url_name)

        logout_resp = self.client.post(reverse('accounts:logout'), follow=True)
        self.assertRedirects(logout_resp, reverse('accounts:login'))
        self.assertContains(logout_resp, 'You have been signed out.')


class MemberManagementAndQRCardTests(TestCase):
    """Test Phase 3 member CRUD, search/pagination, profile, and QR library card."""

    def setUp(self):
        self.year = timezone.now().year
        self.librarian = User.objects.create_user(
            username='staff_lib',
            password='Password123!',
            role=User.Role.LIBRARIAN,
        )
        self.member_one = User.objects.create_user(
            username='alice_m',
            password='Password123!',
            first_name='Alice',
            last_name='Smith',
            email='alice@example.com',
            phone='555-1111',
            role=User.Role.MEMBER,
            member_code=f'LIB-{self.year}-0001',
        )
        self.member_two = User.objects.create_user(
            username='bob_m',
            password='Password123!',
            first_name='Bob',
            last_name='Jones',
            email='bob@example.com',
            phone='555-2222',
            role=User.Role.MEMBER,
            member_code=f'LIB-{self.year}-0002',
        )

    def test_member_list_search_and_pagination(self):
        for i in range(3, 16):
            User.objects.create_user(
                username=f'member_{i}',
                password='Password123!',
                first_name=f'Member{i}',
                last_name='User',
                email=f'member{i}@example.com',
                role=User.Role.MEMBER,
                member_code=f'LIB-{self.year}-{i:04d}',
            )

        self.client.force_login(self.librarian)
        p1 = self.client.get(reverse('accounts:manage_members'))
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(len(p1.context['page_obj']), 12)

        p2 = self.client.get(reverse('accounts:manage_members'), {'page': 2})
        self.assertEqual(len(p2.context['page_obj']), 3)

        by_name = self.client.get(reverse('accounts:manage_members'), {'q': 'Alice Smith'})
        self.assertEqual(by_name.context['page_obj'].paginator.count, 1)

        by_email = self.client.get(reverse('accounts:manage_members'), {'q': 'bob@example.com'})
        self.assertEqual(by_email.context['page_obj'].paginator.count, 1)

        by_code = self.client.get(
            reverse('accounts:manage_members'),
            {'q': f'LIB-{self.year}-0002'},
        )
        self.assertEqual(by_code.context['page_obj'].paginator.count, 1)

    def test_staff_can_add_edit_and_deactivate_member(self):
        self.client.force_login(self.librarian)

        resp = self.client.post(
            reverse('accounts:member_create'),
            {
                'username': 'carol_m',
                'first_name': 'Carol',
                'last_name': 'Danvers',
                'email': 'carol@example.com',
                'phone': '555-3333',
                'is_active_member': 'on',
                'password1': 'StrongPass123!',
                'password2': 'StrongPass123!',
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        carol = User.objects.get(username='carol_m')
        self.assertEqual(carol.role, User.Role.MEMBER)
        self.assertEqual(carol.member_code, f'LIB-{self.year}-0003')

        edit_resp = self.client.post(
            reverse('accounts:member_edit', args=[carol.pk]),
            {
                'first_name': 'Carol',
                'last_name': 'Vance',
                'email': 'carol.v@example.com',
                'phone': '555-4444',
                'is_active_member': 'on',
            },
            follow=True,
        )
        self.assertEqual(edit_resp.status_code, 200)
        carol.refresh_from_db()
        self.assertEqual(carol.last_name, 'Vance')
        self.assertEqual(carol.phone, '555-4444')

        toggle_resp = self.client.post(
            reverse('accounts:member_toggle_active', args=[carol.pk]),
            follow=True,
        )
        self.assertEqual(toggle_resp.status_code, 200)
        carol.refresh_from_db()
        self.assertFalse(carol.is_active_member)

    def test_member_profile_and_qr_card_permissions(self):
        # Member can view own profile and QR card, not another member's
        self.client.force_login(self.member_one)
        own_profile = self.client.get(reverse('accounts:member_detail', args=[self.member_one.pk]))
        self.assertEqual(own_profile.status_code, 200)
        self.assertContains(own_profile, 'Borrowing History')

        own_card = self.client.get(reverse('accounts:member_card', args=[self.member_one.pk]))
        self.assertEqual(own_card.status_code, 200)
        self.assertContains(own_card, self.member_one.member_code)
        self.assertContains(own_card, 'data:image/png;base64,')
        self.assertContains(own_card, 'window.print()')

        own_qr = self.client.get(reverse('accounts:member_qr', args=[self.member_one.pk]))
        self.assertEqual(own_qr.status_code, 200)
        self.assertEqual(own_qr['Content-Type'], 'image/png')
        self.assertTrue(own_qr.content.startswith(b'\x89PNG'))

        self.assertEqual(
            self.client.get(reverse('accounts:member_detail', args=[self.member_two.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('accounts:member_card', args=[self.member_two.pk])).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('accounts:member_qr', args=[self.member_two.pk])).status_code,
            403,
        )

        # Librarian can view any member's profile and QR card
        self.client.force_login(self.librarian)
        self.assertEqual(
            self.client.get(reverse('accounts:member_detail', args=[self.member_two.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse('accounts:member_card', args=[self.member_two.pk])).status_code,
            200,
        )

    def test_member_can_edit_own_phone_and_change_password(self):
        self.client.force_login(self.member_one)

        phone_resp = self.client.post(
            reverse('accounts:profile_edit'),
            {'phone': '555-9876'},
            follow=True,
        )
        self.assertRedirects(phone_resp, reverse('accounts:my_profile'))
        self.member_one.refresh_from_db()
        self.assertEqual(self.member_one.phone, '555-9876')

        pw_resp = self.client.post(
            reverse('accounts:password_change'),
            {
                'old_password': 'Password123!',
                'new_password1': 'NewStrongPass456!',
                'new_password2': 'NewStrongPass456!',
            },
            follow=True,
        )
        self.assertRedirects(pw_resp, reverse('accounts:my_profile'))
        self.member_one.refresh_from_db()
        self.assertTrue(self.member_one.check_password('NewStrongPass456!'))

    def test_badges_reading_goal_and_open_redirect_protection(self):
        year = timezone.localdate().year
        cats = [Category.objects.create(name=f'Cat {i}') for i in range(5)]
        for i in range(10):
            book = Book.objects.create(
                title=f'Badge Book {i}',
                author='Author',
                isbn=f'9780999000{i:03d}',
                category=cats[i % 5],
            )
            Issue.objects.create(
                book=book,
                member=self.member_one,
                due_date=timezone.localdate() + timedelta(days=5),
                return_date=timezone.localdate(),
            )

        self.client.force_login(self.member_one)

        # Set reading goal and check progress bar
        goal_resp = self.client.post(
            reverse('accounts:set_reading_goal'),
            {'target_books': 20, 'next': 'https://evil.example.com/phish'},
            follow=True,
        )
        # External next URL must be ignored
        self.assertRedirects(goal_resp, reverse('accounts:member_dashboard'))
        self.assertContains(goal_resp, '10 / 20 (50%)')

        # Invalid goal shows validation error message
        bad_goal = self.client.post(
            reverse('accounts:set_reading_goal'),
            {'target_books': 0},
            follow=True,
        )
        self.assertContains(bad_goal, 'Invalid reading goal')

        # Profile displays all 3 earned badges
        profile = self.client.get(reverse('accounts:my_profile'))
        self.assertContains(profile, 'Bookworm')
        self.assertContains(profile, 'Early Bird')
        self.assertContains(profile, 'Explorer')
        self.assertEqual(profile.content.decode('utf-8').count('Earned'), 3)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=['testserver'])
    def test_custom_404_and_403_pages(self):
        self.client.force_login(self.member_one)
        r404 = self.client.get('/nonexistent-library-page/')
        self.assertEqual(r404.status_code, 404)
        self.assertContains(r404, 'Page Not Found (404)', status_code=404)

        r403 = self.client.get(reverse('accounts:admin_dashboard'))
        self.assertEqual(r403.status_code, 403)
        self.assertContains(r403, 'Access Restricted (403)', status_code=403)

    def test_reading_history_timeline_grouped_by_month(self):
        today = timezone.localdate()
        last_month_dt = today.replace(day=1) - timedelta(days=5)

        cat = Category.objects.create(name='Timeline Cat')
        b_recent = Book.objects.create(
            title='Recent On-Time Book',
            author='Alice Author',
            isbn='9780888000001',
            category=cat,
        )
        b_old = Book.objects.create(
            title='Earlier Late Book',
            author='Bob Author',
            isbn='9780888000002',
            category=cat,
        )

        # Returned on time in current month
        Issue.objects.create(
            book=b_recent,
            member=self.member_one,
            due_date=today + timedelta(days=5),
            return_date=today,
        )
        # Returned late in previous month
        old_issue = Issue.objects.create(
            book=b_old,
            member=self.member_one,
            due_date=last_month_dt + timedelta(days=2),
            return_date=last_month_dt + timedelta(days=5),
        )
        Issue.objects.filter(pk=old_issue.pk).update(issue_date=last_month_dt)

        self.client.force_login(self.member_one)
        resp = self.client.get(reverse('accounts:my_profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Reading History Timeline')
        self.assertContains(resp, today.strftime('%B %Y'))
        self.assertContains(resp, last_month_dt.strftime('%B %Y'))
        self.assertContains(resp, 'Recent On-Time Book')
        self.assertContains(resp, 'Earlier Late Book')
        self.assertContains(resp, 'On time')
        self.assertContains(resp, 'Late (3d)')
        self.assertContains(resp, b_recent.cover_image_url)

    def test_pwa_endpoints_and_accessibility_controls(self):
        manifest_resp = self.client.get('/manifest.json')
        self.assertEqual(manifest_resp.status_code, 200)
        self.assertIn('application/manifest+json', manifest_resp['Content-Type'])
        manifest_data = manifest_resp.json()
        self.assertEqual(manifest_data['display'], 'standalone')
        self.assertTrue(any(icon['sizes'] == '512x512' for icon in manifest_data['icons']))

        sw_resp = self.client.get('/sw.js')
        self.assertEqual(sw_resp.status_code, 200)
        self.assertIn('javascript', sw_resp['Content-Type'])
        self.assertEqual(sw_resp['Service-Worker-Allowed'], '/')
        self.assertContains(sw_resp, '/offline/')

        offline_resp = self.client.get('/offline/')
        self.assertEqual(offline_resp.status_code, 200)
        self.assertContains(offline_resp, 'The Reading Room is Offline')

        self.client.force_login(self.member_one)
        dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(dash, 'href="#main-content"')
        self.assertContains(dash, 'id="a11yToggleBtn"')
        self.assertContains(dash, 'Atkinson+Hyperlegible')
        self.assertContains(dash, 'rel="manifest"')

    def test_english_and_hindi_translation_switching(self):
        # Default English login page & language switcher
        login_en = self.client.get(reverse('accounts:login'))
        self.assertEqual(login_en.status_code, 200)
        self.assertContains(login_en, 'id="languageSwitcherBtn"')
        self.assertContains(login_en, 'Welcome Back')
        self.assertContains(login_en, 'Username')

        # Switch language to Hindi via Django set_language endpoint
        switch_resp = self.client.post(
            reverse('set_language'),
            {'language': 'hi', 'next': reverse('accounts:login')},
            follow=True,
        )
        self.assertEqual(switch_resp.status_code, 200)
        self.assertContains(switch_resp, 'पुनः स्वागत है')
        self.assertContains(switch_resp, 'उपयोगकर्ता नाम')
        self.assertContains(switch_resp, 'साइन इन')

        # Authenticated member dashboard in Hindi translates nav, labels & buttons
        self.client.force_login(self.member_one)
        dash_hi = self.client.get(reverse('accounts:member_dashboard'))
        self.assertEqual(dash_hi.status_code, 200)
        self.assertContains(dash_hi, 'पुस्तकें देखें')
        self.assertContains(dash_hi, 'वर्तमान उधार')
        self.assertContains(dash_hi, 'मेरे बैज')

        # Admin dashboard in Hindi translates admin labels
        admin_user = User.objects.create_user(
            username='i18n_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        self.client.force_login(admin_user)
        admin_hi = self.client.get(reverse('accounts:admin_dashboard'))
        self.assertEqual(admin_hi.status_code, 200)
        self.assertContains(admin_hi, 'डैशबोर्ड')
        self.assertContains(admin_hi, 'बढ़ती श्रेणियाँ')
        self.assertContains(admin_hi, 'सुझाई गई खरीद')

        # Switch back to English cleanly
        back_en = self.client.post(
            reverse('set_language'),
            {'language': 'en', 'next': reverse('accounts:admin_dashboard')},
            follow=True,
        )
        self.assertContains(back_en, 'Rising Categories')
        self.assertContains(back_en, 'Suggested Purchases')

    def test_two_factor_setup_login_backup_codes_and_mandatory_admin_setting(self):
        # 1. Member visits 2FA setup page and sees QR code
        self.client.force_login(self.member_one)
        setup_get = self.client.get(reverse('accounts:two_factor_setup'))
        self.assertEqual(setup_get.status_code, 200)
        self.assertContains(setup_get, 'data:image/png;base64,')
        secret = setup_get.context['manual_secret']
        self.assertTrue(secret)

        # Invalid TOTP code does not enable 2FA
        bad_enable = self.client.post(
            reverse('accounts:two_factor_setup'),
            {'action': 'enable', 'code': '000000'},
        )
        self.assertEqual(bad_enable.status_code, 200)
        self.member_one.refresh_from_db()
        self.assertFalse(self.member_one.is_2fa_enabled)

        # Valid TOTP enables 2FA and returns 8 single-use backup codes
        valid_code = pyotp.TOTP(secret).now()
        ok_enable = self.client.post(
            reverse('accounts:two_factor_setup'),
            {'action': 'enable', 'code': valid_code},
        )
        self.assertEqual(ok_enable.status_code, 200)
        self.member_one.refresh_from_db()
        self.assertTrue(self.member_one.is_2fa_enabled)
        backup_codes = ok_enable.context['fresh_backup_codes']
        self.assertEqual(len(backup_codes), 8)
        self.assertEqual(len(self.member_one.backup_codes), 8)

        # 2. Logging in with password routes to 2FA verification before session login
        self.client.logout()
        pw_login = self.client.post(
            reverse('accounts:login'),
            {'username': self.member_one.username, 'password': 'Password123!'},
        )
        self.assertRedirects(pw_login, reverse('accounts:two_factor_verify'))
        self.assertFalse(pw_login.wsgi_request.user.is_authenticated)

        # Wrong 2FA code rejects login
        bad_verify = self.client.post(
            reverse('accounts:two_factor_verify'),
            {'code': '999999'},
        )
        self.assertEqual(bad_verify.status_code, 200)
        self.assertContains(bad_verify, 'Invalid authenticator code')

        # Valid TOTP logs user in
        ok_verify = self.client.post(
            reverse('accounts:two_factor_verify'),
            {'code': pyotp.TOTP(secret).now()},
            follow=True,
        )
        self.assertRedirects(ok_verify, reverse('accounts:member_dashboard'))
        self.assertTrue(ok_verify.context['user'].is_authenticated)

        # 3. Backup code logs in once and cannot be reused
        self.client.logout()
        self.client.post(
            reverse('accounts:login'),
            {'username': self.member_one.username, 'password': 'Password123!'},
        )
        used_backup = self.client.post(
            reverse('accounts:two_factor_verify'),
            {'code': backup_codes[0]},
            follow=True,
        )
        self.assertRedirects(used_backup, reverse('accounts:member_dashboard'))
        self.member_one.refresh_from_db()
        self.assertEqual(len(self.member_one.backup_codes), 7)

        self.client.logout()
        self.client.post(
            reverse('accounts:login'),
            {'username': self.member_one.username, 'password': 'Password123!'},
        )
        reuse_backup = self.client.post(
            reverse('accounts:two_factor_verify'),
            {'code': backup_codes[0]},
        )
        self.assertContains(reuse_backup, 'Invalid authenticator code')

        # 4. Mandatory admin 2FA setting enforces setup redirect for admins without 2FA
        enforced_admin = User.objects.create_user(
            username='strict_admin',
            password='Password123!',
            role=User.Role.ADMIN,
        )
        with override_settings(REQUIRE_ADMIN_2FA=True):
            self.client.force_login(enforced_admin)
            blocked_dash = self.client.get(reverse('accounts:admin_dashboard'))
            self.assertRedirects(blocked_dash, reverse('accounts:two_factor_setup'))

    def test_staff_sidebar_breadcrumbs_member_bottom_bar_and_my_shelf_layout(self):
        # Staff view renders collapsible left sidebar with 5 drawer groups, breadcrumbs & search
        self.client.force_login(self.librarian)
        staff_dash = self.client.get(reverse('accounts:librarian_dashboard'))
        self.assertEqual(staff_dash.status_code, 200)
        self.assertContains(staff_dash, 'id="lmsSidebar"')
        self.assertContains(staff_dash, 'id="lmsSidebarToggle"')
        for group_label in ('Insights', 'Circulation', 'Catalog', 'People', 'System'):
            self.assertContains(staff_dash, group_label)
        self.assertContains(staff_dash, 'aria-label="Breadcrumb"')
        self.assertContains(staff_dash, 'id="lmsCommandPalette"')

        # Member view renders desktop topbar + mobile bottom tab bar + My Shelf sections + due slip
        cat = Category.objects.create(name='Archive Test Genre')
        book = Book.objects.create(
            title='Drawer Catalog Book',
            author='Archivist Author',
            isbn='9780999888777',
            category=cat,
        )
        Issue.objects.create(
            book=book,
            member=self.member_one,
            due_date=timezone.localdate() + timedelta(days=5),
        )
        self.client.force_login(self.member_one)
        member_dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertEqual(member_dash.status_code, 200)
        self.assertNotContains(member_dash, 'id="lmsSidebar"')
        self.assertContains(member_dash, 'class="lms-bottom-tabs')
        for tab_label in ('Home', 'Discover', 'My Shelf', 'Alerts', 'Me'):
            self.assertContains(member_dash, tab_label)
        for shelf_heading in (
            'Currently Reading',
            'Reserved',
            'Wishlist',
            'Mystery Pick',
            'Reading Twin',
            'Community Reading Goal',
            'Capsules',
        ):
            self.assertContains(member_dash, shelf_heading)
        self.assertContains(member_dash, 'lms-due-slip')
        self.assertContains(member_dash, 'lms-empty-state')

    def test_command_palette_search_endpoint_and_role_isolation(self):
        cat = Category.objects.create(name='Systems')
        Book.objects.create(
            title='Catalog Indexing Handbook',
            author='N. Dewy',
            isbn='9780111222333',
            category=cat,
        )
        # Anonymous redirected
        self.assertEqual(self.client.get(reverse('accounts:command_search')).status_code, 302)

        # Member sees books and member quick actions, NEVER member directory or staff actions
        self.client.force_login(self.member_one)
        m_resp = self.client.get(reverse('accounts:command_search'), {'q': 'Catalog'})
        self.assertEqual(m_resp.status_code, 200)
        m_payload = m_resp.json()
        self.assertEqual(m_payload['members'], [])
        self.assertTrue(any(b['label'] == 'Catalog Indexing Handbook' for b in m_payload['books']))
        m_all = self.client.get(reverse('accounts:command_search')).json()
        self.assertFalse(any(a['label'] == 'Issue Book' for a in m_all['actions']))
        self.assertFalse(any(a['label'] == 'Add Book' for a in m_all['actions']))

        # Staff sees books, members matching query, and staff quick actions (Issue Book, Add Book)
        self.client.force_login(self.librarian)
        s_resp = self.client.get(reverse('accounts:command_search'), {'q': self.member_one.username})
        self.assertEqual(s_resp.status_code, 200)
        s_payload = s_resp.json()
        self.assertTrue(len(s_payload['members']) >= 1)
        s_all = self.client.get(reverse('accounts:command_search')).json()
        action_labels = {a['label'] for a in s_all['actions']}
        self.assertIn('Issue Book', action_labels)
        self.assertIn('Add Book', action_labels)
