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

    def test_deactivated_member_blocked_from_login(self):
        self.member_one.is_active_member = False
        self.member_one.save(update_fields=['is_active_member'])

        resp = self.client.post(
            reverse('accounts:login'),
            {'username': self.member_one.username, 'password': 'Password123!'},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.wsgi_request.user.is_authenticated)
        self.assertContains(resp, 'deactivated')

    def test_qa_permission_boundaries_member_and_librarian(self):
        cat = Category.objects.create(name='Perm Genre')
        book = Book.objects.create(
            title='Permission Guide',
            author='Sec Author',
            isbn='9780444555666',
            category=cat,
        )

        # Member must get 403 on all staff/admin endpoints
        self.client.force_login(self.member_one)
        member_forbidden_urls = [
            reverse('catalog:book_create'),
            reverse('catalog:book_update', args=[book.pk]),
            reverse('catalog:book_delete', args=[book.pk]),
            reverse('catalog:review_list'),
            reverse('circulation:issue_book'),
            reverse('circulation:return_book'),
            reverse('analytics:reports'),
            reverse('analytics:audit_logs'),
            reverse('analytics:shelf_map'),
            reverse('analytics:inventory_health'),
            reverse('accounts:admin_dashboard'),
            reverse('accounts:librarian_dashboard'),
            reverse('accounts:manage_members'),
            reverse('catalog:donation_manage'),
            reverse('circulation:room_manage'),
        ]
        for url in member_forbidden_urls:
            self.assertEqual(
                self.client.get(url).status_code,
                403,
                msg=f'Expected 403 for member on {url}',
            )

        # Member & non-superuser librarian cannot access Django Admin
        member_admin = self.client.get('/admin/')
        self.assertNotEqual(member_admin.status_code, 200)

        self.client.force_login(self.librarian)
        lib_admin = self.client.get('/admin/')
        self.assertNotEqual(lib_admin.status_code, 200)

        # Librarian must get 403 on admin-only pages
        librarian_forbidden_urls = [
            reverse('accounts:admin_dashboard'),
            reverse('analytics:audit_logs'),
            reverse('analytics:inventory_health'),
            reverse('analytics:set_community_goal'),
            reverse('circulation:room_manage'),
            reverse('catalog:donation_manage'),
        ]
        for url in librarian_forbidden_urls:
            self.assertEqual(
                self.client.get(url).status_code,
                403,
                msg=f'Expected 403 for librarian on {url}',
            )

    def test_qa_reading_twin_loved_books_render_on_member_home(self):
        cat = Category.objects.create(name='Twin Genre')
        books = [
            Book.objects.create(
                title=f'Twin Book {idx}',
                author='Twin Author',
                isbn=f'978055566600{idx}',
                category=cat,
            )
            for idx in range(7)
        ]
        twin_user = User.objects.create_user(
            username='twin_optin',
            password='Password123!',
            first_name='Hidden',
            last_name='Name',
            email='hidden_twin@example.com',
            role=User.Role.MEMBER,
            reading_twin_opt_in=True,
            reading_twin_nickname='MidnightOwl',
        )
        self.member_one.reading_twin_opt_in = True
        self.member_one.reading_twin_nickname = 'PaperFox'
        self.member_one.save(update_fields=['reading_twin_opt_in', 'reading_twin_nickname'])

        today = timezone.localdate()
        # Share 5 books so they qualify as reading twins (>= 5 books each)
        for b in books[:5]:
            Issue.objects.create(book=b, member=self.member_one, due_date=today, return_date=today)
            Issue.objects.create(book=b, member=twin_user, due_date=today, return_date=today)
        # Twin also borrowed books[5] -> should surface under loved_books cleanly
        Issue.objects.create(book=books[5], member=twin_user, due_date=today, return_date=today)

        self.client.force_login(self.member_one)
        dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'MidnightOwl')
        self.assertContains(dash, 'Twin Book 5')
        self.assertNotContains(dash, 'Hidden Name')
        self.assertNotContains(dash, 'hidden_twin@example.com')

    def test_qa_double_submit_and_csrf_protection_rendered(self):
        self.client.force_login(self.librarian)
        issue_page = self.client.get(reverse('circulation:issue_book'))
        self.assertEqual(issue_page.status_code, 200)
        self.assertContains(issue_page, 'js/motion.js')
        self.assertContains(issue_page, 'csrfmiddlewaretoken')

        ret_page = self.client.get(reverse('circulation:return_book'))
        self.assertEqual(ret_page.status_code, 200)
        self.assertContains(ret_page, 'lms-empty-state')

    def test_production_login_lockout_and_strong_password_policy(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.cache import cache
        from django.core.exceptions import ValidationError

        cache.clear()
        try:
            # 1. Weak passwords fail StrongPasswordValidator / MinimumLengthValidator
            for weak in ('short1!', 'alllowercase123!', 'NoDigitsSpecial!', 'NoSpecialChar123'):
                with self.assertRaises(ValidationError):
                    validate_password(weak, user=self.member_one)
            validate_password('ValidPass123!', user=self.member_one)

            # 2. Saving a plaintext password directly still hashes it on model save
            raw_user = User(username='raw_pass_user', role=User.Role.MEMBER)
            raw_user.password = 'UnHashedTemp123!'
            raw_user.save()
            raw_user.refresh_from_db()
            self.assertNotEqual(raw_user.password, 'UnHashedTemp123!')
            self.assertTrue(raw_user.check_password('UnHashedTemp123!'))

            # 3. 5 failed login attempts lock out further attempts (HTTP 429)
            for idx in range(4):
                fail_resp = self.client.post(
                    reverse('accounts:login'),
                    {'username': self.member_one.username, 'password': f'WrongPass{idx}!'},
                )
                self.assertEqual(fail_resp.status_code, 200)

            fifth_resp = self.client.post(
                reverse('accounts:login'),
                {'username': self.member_one.username, 'password': 'WrongPass4!'},
            )
            self.assertEqual(fifth_resp.status_code, 429)
            self.assertContains(fifth_resp, 'temporarily locked', status_code=429)

            # Even with the correct password, locked user stays blocked
            blocked_ok = self.client.post(
                reverse('accounts:login'),
                {'username': self.member_one.username, 'password': 'Password123!'},
            )
            self.assertEqual(blocked_ok.status_code, 429)
            self.assertFalse(blocked_ok.wsgi_request.user.is_authenticated)
        finally:
            cache.clear()

    def test_command_search_rate_limit_and_backup_db_retention_7(self):
        import sqlite3
        import tempfile
        from io import StringIO
        from pathlib import Path
        from unittest.mock import patch

        from django.conf import settings
        from django.core.cache import cache
        from django.core.management import call_command

        self.assertEqual(settings.X_FRAME_OPTIONS, 'DENY')
        self.assertTrue(settings.SECURE_CONTENT_TYPE_NOSNIFF)

        cache.clear()
        try:
            self.client.force_login(self.member_one)
            for _ in range(45):
                ok = self.client.get(reverse('accounts:command_search'), {'q': 'cat'})
                self.assertEqual(ok.status_code, 200)
            limited = self.client.get(reverse('accounts:command_search'), {'q': 'cat'})
            self.assertEqual(limited.status_code, 429)
        finally:
            cache.clear()

        # backup_db creates atomic integrity-verified SQLite snapshots & retains newest 7
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            source_db = tmp_path / 'test_live.sqlite3'
            backup_dir = tmp_path / 'backups'
            conn = sqlite3.connect(str(source_db))
            conn.execute('CREATE TABLE sample_check (id INTEGER PRIMARY KEY, label TEXT);')
            conn.execute("INSERT INTO sample_check (label) VALUES ('archive-ok');")
            conn.commit()
            conn.close()

            with (
                patch.dict(settings.DATABASES['default'], {'NAME': source_db}),
                override_settings(BACKUP_DIR=backup_dir),
            ):
                for _ in range(9):
                    out = StringIO()
                    call_command('backup_db', keep=7, stdout=out)
                    self.assertIn('Backup created:', out.getvalue())

            backups = sorted(backup_dir.glob('libraryhub-db-*.sqlite3'))
            self.assertEqual(len(backups), 7)
            verify_conn = sqlite3.connect(str(backups[-1]))
            try:
                self.assertEqual(verify_conn.execute('PRAGMA integrity_check;').fetchone()[0], 'ok')
                row = verify_conn.execute('SELECT label FROM sample_check;').fetchone()
                self.assertEqual(row[0], 'archive-ok')
            finally:
                verify_conn.close()

    def test_caching_invalidation_gzip_and_versioned_service_worker(self):
        from django.core.cache import cache
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from circulation.services import issue_book, return_book

        cache.clear()
        try:
            cat = Category.objects.create(name='Perf Genre')
            book = Book.objects.create(
                title='Speed Handbook',
                author='Perf Author',
                isbn='9780112233445',
                category=cat,
                total_copies=2,
                available_copies=2,
            )

            # 1. Staff dashboard warms cache and sharply cuts repeated SQL queries
            self.client.force_login(self.librarian)
            with CaptureQueriesContext(connection) as cold_ctx:
                r1 = self.client.get(reverse('accounts:librarian_dashboard'))
            with CaptureQueriesContext(connection) as warm_ctx:
                r2 = self.client.get(reverse('accounts:librarian_dashboard'))
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(r2.status_code, 200)
            self.assertLess(len(warm_ctx), len(cold_ctx))
            self.assertEqual(r2.context['currently_issued'], 0)

            # 2. Issuing & returning a book immediately invalidates cached dashboard stats
            issue = issue_book(book_id=book.pk, member_id=self.member_one.pk, actor=self.librarian)
            after_issue = self.client.get(reverse('accounts:librarian_dashboard'))
            self.assertEqual(after_issue.context['currently_issued'], 1)

            return_book(issue_id=issue.pk, actor=self.librarian)
            after_return = self.client.get(reverse('accounts:librarian_dashboard'))
            self.assertEqual(after_return.context['currently_issued'], 0)

            # 3. GZipMiddleware compresses responses cleanly when client accepts gzip
            gz_resp = self.client.get(
                reverse('accounts:librarian_dashboard'),
                HTTP_ACCEPT_ENCODING='gzip',
            )
            self.assertEqual(gz_resp.status_code, 200)
            self.assertEqual(gz_resp.headers.get('Content-Encoding'), 'gzip')

            # 4. Versioned service worker bypasses stale HTTP caches & sets no-store navigation
            sw_resp = self.client.get(reverse('pwa_sw'))
            self.assertEqual(sw_resp.status_code, 200)
            self.assertIn('no-store', sw_resp.headers.get('Cache-Control', ''))
            self.assertContains(sw_resp, "cache: 'no-store'")
            self.assertContains(sw_resp, 'self.skipWaiting()')
            self.assertContains(sw_resp, 'self.clients.claim()')
        finally:
            cache.clear()

    def test_ui_polish_help_onboarding_500_toasts_and_confirm_dialogs(self):
        from django.test import RequestFactory

        from config.urls import custom_500_view

        # 1. Custom 500 error page matches Living Archive theme
        req = RequestFactory().get('/broken/')
        err_500 = custom_500_view(req)
        self.assertEqual(err_500.status_code, 500)
        self.assertIn(b'Internal Server Error (500)', err_500.content)
        self.assertIn(b'Something slipped in the stacks', err_500.content)

        # 2. Help / FAQ page accessible cleanly for guests and authenticated members
        guest_help = self.client.get(reverse('help_faq'))
        self.assertEqual(guest_help.status_code, 200)
        self.assertContains(guest_help, 'Help & Frequently Asked Questions')
        self.assertContains(guest_help, 'Rs 2 per day')
        self.assertContains(guest_help, 'Ctrl+K')

        # 3. Member gets live toast region, confirm modal, onboarding tour, and replay button
        self.client.force_login(self.member_one)
        m_help = self.client.get(reverse('accounts:help'))
        self.assertContains(m_help, 'data-open-onboarding-tour')

        m_dash = self.client.get(reverse('accounts:member_dashboard'))
        self.assertContains(m_dash, 'id="lmsToastContainer"')
        self.assertContains(m_dash, 'aria-live="polite"')
        self.assertContains(m_dash, 'id="lmsConfirmModal"')
        self.assertContains(m_dash, 'id="lmsOnboardingModal"')

        # 4. Staff receives confirmation attributes on destructive actions and does NOT see member tour
        from catalog.models import BookReview

        rev_cat = Category.objects.create(name='Moderation Cat')
        rev_book = Book.objects.create(
            title='Moderated Book',
            author='Mod Author',
            isbn='9780888999000',
            category=rev_cat,
        )
        BookReview.objects.create(book=rev_book, member=self.member_one, rating=4, comment='Clean review')

        self.client.force_login(self.librarian)
        s_dash = self.client.get(reverse('accounts:librarian_dashboard'))
        self.assertNotContains(s_dash, 'id="lmsOnboardingModal"')
        members_page = self.client.get(reverse('accounts:manage_members'))
        self.assertContains(members_page, 'data-lms-confirm=')
        reviews_page = self.client.get(reverse('catalog:review_list'))
        self.assertContains(reviews_page, 'data-lms-confirm=')
