import re
import unittest
import uuid
from datetime import datetime

from app import app, db
from models import User


class TestMobileAndReadability(unittest.TestCase):
    """Comprehensive verification of mobile responsiveness, viewport guards, and readable contrast across routes."""

    def setUp(self):
        self.app = app
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.admin = User.query.filter_by(role='admin').first()
        self.assertIsNotNone(self.admin, 'Admin account must exist for route audits')
        self.created_user_ids = []

    def tearDown(self):
        try:
            for uid in self.created_user_ids:
                u = User.query.get(uid)
                if u:
                    db.session.delete(u)
            db.session.commit()
        except Exception:
            db.session.rollback()
        self.app_context.pop()

    def _make_seeker(self):
        suffix = uuid.uuid4().hex[:8]
        u = User(
            username=f'unit_mob_{suffix}',
            email=f'unit_mob_{suffix}@example.com',
            full_name='Mobile Audit Seeker',
            purpose='Automated mobile responsiveness and contrast audit.',
            role='user',
            is_approved=True,
            is_active=True,
            mandala_1_access=True,
            mandala_1_started_at=datetime.utcnow(),
        )
        u.set_password('MobAudit123!')
        db.session.add(u)
        db.session.commit()
        self.created_user_ids.append(u.id)
        return u

    def _login_client(self, user):
        from flask import g
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        c = self.app.test_client()
        with c.session_transaction() as sess:
            sess['_user_id'] = str(user.id)
            sess['_fresh'] = True
        return c

    def test_01_master_css_tokens_and_mobile_rules(self):
        """Global stylesheet defines shared tokens, legible contrast alphas, and mobile layout rules."""
        css_res = self.client.get('/static/css/superapp.css?v=5')
        self.assertEqual(css_res.status_code, 200)
        css = css_res.get_data(as_text=True)

        required_tokens = [
            '--gold-bright:',
            '--accent-gold:',
            '--paper-3:',
            '--paper-dim:',
            '--card-bg:',
            '--text-dark:',
            '--text-muted:',
            '--border-color:',
            '--font-primary:',
            '--font-secondary:',
            '--font-sacred:',
        ]
        for token in required_tokens:
            self.assertIn(token, css, f'Missing global token {token}')

        self.assertIn('--ink-mute:    rgba(233, 223, 200, 0.82);', css)
        self.assertIn('--ink-dim:     rgba(233, 223, 200, 0.68);', css)
        self.assertIn('overflow-x: hidden !important;', css)
        self.assertIn('.table-wrapper-modern', css)
        self.assertIn('calc(100vw - 24px)', css)
        self.assertIn('@media (max-width: 768px)', css)
        self.assertIn('@media (max-width: 480px)', css)

    def test_02_public_routes_viewport_and_theme_contrast(self):
        """Public pages include viewport meta, load v5 assets, and avoid broken white-on-cream cards."""
        public_routes = [
            '/', '/about', '/vishesh-sadhana', '/prana-pratisthana',
            '/guru-bhairava', '/ashtami', '/bhiksha', '/jnana-samvada',
            '/auth/login', '/auth/register',
        ]
        for route in public_routes:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f'{route} returned {res.status_code}')
            html = res.get_data(as_text=True)
            self.assertRegex(
                html,
                r'<meta\s+name="viewport"\s+content="[^"]*width=device-width',
                f'{route} missing viewport meta',
            )
            self.assertIn('unified-header.css?v=5', html, f'{route} missing v5 unified-header.css')

        # /about contrast & mobile media query
        about_html = self.client.get('/about').get_data(as_text=True)
        self.assertNotIn('#fffcf8', about_html)
        self.assertIn('.sacred-text { text-align: left;', about_html)

        # devi.html & network_diagnostics.html template checks inside request context
        from flask import render_template
        with self.app.test_request_context('/'):
            devi_html = render_template('devi.html')
            self.assertNotIn('background: #fff;', devi_html)
            self.assertIn('minmax(240px, 1fr)', devi_html)

            net_html = render_template(
                'network_diagnostics.html',
                page_title='Network Diagnostics',
                system_info={'platform': 'Windows', 'hostname': 'host', 'python_version': '3.14', 'port_open': True},
                all_interfaces={'lo': '127.0.0.1'},
                connectivity_test={'external': True},
                network_info={'local_ip': '127.0.0.1', 'port': '5080', 'hostname': 'localhost'},
            )
            self.assertNotIn('#f8f9fa', net_html)
            self.assertIn('word-break: break-all;', net_html)

    def test_03_seeker_and_admin_pages_mobile_tables_and_readability(self):
        """Authenticated seeker and admin portals maintain readable dark-gold styles and mobile bounds."""
        seeker = self._make_seeker()
        s_client = self._login_client(seeker)
        for route in ('/sadhana-paddhati', '/mandala-sadhana', '/auth/profile', '/stage/1'):
            res = s_client.get(route)
            self.assertEqual(res.status_code, 200, f'Seeker {route} returned {res.status_code}')
            html = res.get_data(as_text=True)
            self.assertIn('width=device-width', html)
            self.assertIn('/static/css/superapp.css?v=5', html)

        a_client = self._login_client(self.admin)

        # /chaya_siddhi mobile hero stacking & dark card contrast (accessible after Mandala 3 / admin)
        chaya_res = a_client.get('/chaya_siddhi')
        self.assertEqual(chaya_res.status_code, 200)
        chaya_html = chaya_res.get_data(as_text=True)
        self.assertIn('flex-direction: column;', chaya_html)
        self.assertNotIn('#fff7ed', chaya_html)

        # Stage 7 contrast & tab visibility fix
        st7_html = a_client.get('/stage/7').get_data(as_text=True)
        self.assertIn('--primary-red: #f0d48a;', st7_html)
        self.assertIn('--text-dark: #f2ead9;', st7_html)
        self.assertNotIn('#fefaf6', st7_html)

        # Donation purposes dark-card legible labels
        dp_res = a_client.get('/admin/donation-purposes')
        self.assertEqual(dp_res.status_code, 200)
        dp_html = dp_res.get_data(as_text=True)
        self.assertNotIn('color: #1a1a1a;', dp_html)
        self.assertNotIn('text-dark', dp_html)

        # Donations ledger scrollable table container on mobile
        don_res = a_client.get('/admin/donations')
        self.assertEqual(don_res.status_code, 200)
        don_html = don_res.get_data(as_text=True)
        self.assertIn('overflow-x: auto !important;', don_html)

        # Admin chat & floating widget mobile responsiveness
        chat_res = a_client.get('/admin/chat')
        self.assertEqual(chat_res.status_code, 200)
        chat_html = chat_res.get_data(as_text=True)
        self.assertIn('@media (max-width: 900px)', chat_html)

        home_admin_html = a_client.get('/').get_data(as_text=True)
        self.assertIn('left: 12px;', home_admin_html)
        self.assertIn('right: 12px;', home_admin_html)

        for route in ('/admin/mandala-sadhana', '/auth/admin/users'):
            res = a_client.get(route)
            self.assertEqual(res.status_code, 200, f'Admin {route} returned {res.status_code}')
            self.assertIn('width=device-width', res.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main(verbosity=2)
