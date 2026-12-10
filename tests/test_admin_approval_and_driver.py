import unittest
from unittest.mock import MagicMock, patch
import uuid
import re
import requests

from app import app, db
from models import User
from turso_driver import LibsqlConnection, OperationalError


class TestAdminApprovalAndDriver(unittest.TestCase):
    """Unit tests for admin approval JSON safety, AJAX CSRF/auth handlers, and Turso socket retry."""

    def setUp(self):
        self.app = app
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.admin = User.query.filter_by(role='admin').first()
        self.assertIsNotNone(self.admin, 'Admin user must exist for tests')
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

    def _create_temp_user(self, approved=False):
        suffix = uuid.uuid4().hex[:8]
        u = User(
            username=f'unit_app_{suffix}',
            email=f'unit_app_{suffix}@example.com',
            full_name='Unit Approval Seeker',
            purpose='Unit test spiritual sadhana purpose for approval flow verification.',
            role='user',
            is_approved=approved,
            is_active=True,
        )
        u.set_password('TestPass123!')
        db.session.add(u)
        db.session.commit()
        self.created_user_ids.append(u.id)
        return u

    def _login_admin_session(self):
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True

    def _get_csrf_for_user_detail(self, user_id):
        res = self.client.get(f'/auth/admin/users/{user_id}')
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        m = re.search(r"const csrfToken = '([^']+)';", html)
        self.assertIsNotNone(m, 'CSRF token must be rendered in user_detail.html')
        return m.group(1), html

    def test_01_approve_user_success_and_invalid_id_returns_json(self):
        """Approving a pending user unlocks Purva Mandala 1 and invalid user_id returns 400 JSON."""
        temp_user = self._create_temp_user(approved=False)
        self._login_admin_session()
        csrf_token, _ = self._get_csrf_for_user_detail(temp_user.id)

        resp = self.client.post(
            '/auth/admin/approve_user',
            data={
                'user_id': str(temp_user.id),
                'action': 'approve',
                'notes': 'Approved by unit test',
                'csrf_token': csrf_token,
            },
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertIsNotNone(payload)
        self.assertTrue(payload.get('success'))

        db.session.refresh(temp_user)
        self.assertTrue(temp_user.is_approved)
        self.assertTrue(temp_user.mandala_1_access)
        self.assertIsNotNone(temp_user.mandala_1_started_at)
        self.assertEqual(temp_user.approved_by, self.admin.id)

        bad_resp = self.client.post(
            '/auth/admin/approve_user',
            data={
                'user_id': 'not-an-int',
                'action': 'approve',
                'notes': '',
                'csrf_token': csrf_token,
            },
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(bad_resp.status_code, 400)
        bad_payload = bad_resp.get_json()
        self.assertFalse(bad_payload.get('success'))
        self.assertIn('Invalid user ID', bad_payload.get('message', ''))

    def test_02_approve_user_commit_exception_returns_json_500(self):
        """Database/commit failures inside approve_user must return JSON 500 instead of 500.html."""
        temp_user = self._create_temp_user(approved=False)
        self._login_admin_session()
        csrf_token, _ = self._get_csrf_for_user_detail(temp_user.id)

        with patch.object(db.session, 'commit', side_effect=RuntimeError('Simulated Turso commit drop')):
            resp = self.client.post(
                '/auth/admin/approve_user',
                data={
                    'user_id': str(temp_user.id),
                    'action': 'approve',
                    'notes': 'Should trigger 500 JSON',
                    'csrf_token': csrf_token,
                },
                headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
            )
        db.session.rollback()

        self.assertEqual(resp.status_code, 500)
        self.assertIn('application/json', resp.content_type)
        payload = resp.get_json()
        self.assertFalse(payload.get('success'))
        self.assertIn('Simulated Turso commit drop', payload.get('message', ''))

    def test_03_ajax_csrf_and_unauthorized_return_json(self):
        """Expired/invalid CSRF and unauthenticated AJAX calls must return JSON, never HTML redirects."""
        # Unauthenticated AJAX GET -> 401 JSON (login_manager.unauthorized_handler)
        anon_client = self.app.test_client()
        unauth_resp = anon_client.get(
            '/auth/admin/users/1',
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(unauth_resp.status_code, 401)
        self.assertIn('application/json', unauth_resp.content_type)
        self.assertFalse(unauth_resp.get_json().get('success'))

        # Logged-in AJAX request with invalid CSRF -> 400 JSON (handle_csrf_error)
        self._login_admin_session()
        csrf_resp = self.client.post(
            '/auth/admin/approve_user',
            data={'user_id': '1', 'action': 'approve', 'csrf_token': 'invalid-stale-token'},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(csrf_resp.status_code, 400)
        self.assertIn('application/json', csrf_resp.content_type)
        csrf_payload = csrf_resp.get_json()
        self.assertFalse(csrf_payload.get('success'))
        self.assertIn('Security token expired', csrf_payload.get('message', ''))

    def test_04_admin_templates_include_xhr_header_and_safe_json_parser(self):
        """Admin user_detail and users templates must send X-Requested-With and use parseAjaxJson."""
        temp_user = self._create_temp_user(approved=False)
        self._login_admin_session()

        _, detail_html = self._get_csrf_for_user_detail(temp_user.id)
        self.assertIn("'X-Requested-With': 'XMLHttpRequest'", detail_html)
        self.assertIn('parseAjaxJson', detail_html)

        users_res = self.client.get('/auth/admin/users')
        self.assertEqual(users_res.status_code, 200)
        users_html = users_res.get_data(as_text=True)
        self.assertIn("'X-Requested-With': 'XMLHttpRequest'", users_html)
        self.assertIn('parseAjaxJson', users_html)

    def test_05_turso_driver_retries_once_on_dropped_stateless_socket(self):
        """LibsqlConnection._execute_stmt rebuilds session and retries once on ConnectionError when baton is None."""
        conn = LibsqlConnection('https://example.turso.io', auth_token='test-token')

        ok_response = MagicMock()
        ok_response.status_code = 200
        ok_response.json.return_value = {
            'results': [{'type': 'ok', 'response': {'result': {'cols': [], 'rows': []}}}]
        }

        first_session = MagicMock()
        first_session.post.side_effect = requests.exceptions.ConnectionError('RemoteDisconnected')
        second_session = MagicMock()
        second_session.post.return_value = ok_response

        conn.session = first_session
        with patch.object(conn, '_build_session', return_value=second_session) as mock_build:
            result = conn._execute_stmt('SELECT 1', [])

        self.assertEqual(result, {'cols': [], 'rows': []})
        mock_build.assert_called_once()
        first_session.close.assert_called_once()
        second_session.post.assert_called_once()

        # When mid-transaction baton exists, do not silently retry an unknown statement outcome
        conn.baton = 'active-baton-123'
        failing_session = MagicMock()
        failing_session.post.side_effect = requests.exceptions.ConnectionError('Mid-tx drop')
        conn.session = failing_session
        with self.assertRaises(OperationalError):
            conn._execute_stmt('UPDATE foo SET bar=1', [])
        self.assertEqual(failing_session.post.call_count, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
