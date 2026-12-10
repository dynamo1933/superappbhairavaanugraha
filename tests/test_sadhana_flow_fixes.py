import json
import re
import unittest
import uuid
from datetime import datetime, timedelta

from app import app, db
from models import (
    User,
    UserCustomMandala,
    MandalaAttempt,
    StageAccessRequest,
)


class TestSadhanaFlowFixes(unittest.TestCase):
    """Comprehensive isolated tests for all 6 Sadhana Paddhati flow fixes."""

    def setUp(self):
        self.app = app
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        self.admin = User.query.filter_by(role='admin').first()
        self.assertIsNotNone(self.admin, 'Admin user must exist')
        self.created_user_ids = []

    def tearDown(self):
        try:
            for uid in self.created_user_ids:
                StageAccessRequest.query.filter_by(user_id=uid).delete()
                MandalaAttempt.query.filter_by(user_id=uid).delete()
                UserCustomMandala.query.filter_by(user_id=uid).delete()
                u = User.query.get(uid)
                if u:
                    db.session.delete(u)
            db.session.commit()
        except Exception:
            db.session.rollback()
        self.app_context.pop()

    def _make_user(self, approved=True):
        suffix = uuid.uuid4().hex[:8]
        u = User(
            username=f'unit_flow_{suffix}',
            email=f'unit_flow_{suffix}@example.com',
            full_name='Flow Audit Seeker',
            purpose='Isolated unit test seeker for Sadhana Paddhati flow verification.',
            role='user',
            is_approved=approved,
            is_active=True,
            mandala_1_access=bool(approved),
            mandala_1_started_at=datetime.utcnow() if approved else None,
        )
        u.set_password('FlowPass123!')
        db.session.add(u)
        db.session.commit()
        self.created_user_ids.append(u.id)
        return u

    def _login_as(self, user):
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(user.id)
            sess['_fresh'] = True

    def test_01_locked_card_shows_preceding_mandala_48_day_progress_in_ui(self):
        """Item 1: Locked M2 card & MANDALA_DISCIPLINE reflect M1's elapsed days (never stuck at 0/48)."""
        seeker = self._make_user(approved=True)
        seeker.mandala_1_started_at = datetime.utcnow() - timedelta(days=12)
        db.session.commit()

        purva = seeker.get_charana_mandalas('purva')
        self.assertFalse(purva[1]['is_accessible'])
        self.assertEqual(purva[1]['days_elapsed'], 12)
        self.assertEqual(purva[1]['days_remaining'], 36)
        self.assertFalse(purva[1]['can_request_next'])

        seeker.mandala_1_started_at = datetime.utcnow() - timedelta(days=50)
        db.session.commit()
        seeker.clear_journey_cache()

        purva_ready = seeker.get_charana_mandalas('purva')
        self.assertEqual(purva_ready[1]['days_elapsed'], 50)
        self.assertEqual(purva_ready[1]['days_remaining'], 0)
        self.assertTrue(purva_ready[1]['can_request_next'])

        self._login_as(seeker)
        resp = self.client.get('/sadhana-paddhati')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        m = re.search(r'2:\s*\{\s*charana:\s*\'purva\',\s*number:\s*2,\s*days_elapsed:\s*(\d+),\s*days_remaining:\s*(\d+).*?can_request:\s*(true|false)', html, re.S)
        self.assertIsNotNone(m, 'MANDALA_DISCIPLINE must emit stage 2 object')
        self.assertGreaterEqual(int(m.group(1)), 50)
        self.assertEqual(int(m.group(2)), 0)
        self.assertEqual(m.group(3), 'true')

    def test_02_sequential_mandala_completion_unlocks_only_next_and_starts_clock(self):
        """Items 3 & 4: Completing M1 in post-Purva Charana unlocks ONLY M2 with active clock; M3 stays locked."""
        seeker = self._make_user(approved=True)
        seeker.pratham_charana_diksha_access = True
        seeker.pratham_charana_diksha_started_at = datetime.utcnow() - timedelta(days=50)
        db.session.commit()

        # Before M1 completion: only M1 is accessible
        init_m = seeker.get_charana_mandalas('pratham')
        self.assertTrue(init_m[0]['is_accessible'])
        self.assertFalse(init_m[1]['is_accessible'])
        self.assertFalse(init_m[2]['is_accessible'])

        self._login_as(seeker)
        paddhati_html = self.client.get('/sadhana-paddhati').get_data(as_text=True)
        csrf_m = re.search(r'<meta name="csrf-token" content="([^"]+)"', paddhati_html)
        csrf_token = csrf_m.group(1) if csrf_m else ''

        # Complete M1 after 50 days -> ONLY M2 unlocks, M3 remains locked
        c1 = self.client.post(
            '/api/sadhana/mandala/complete',
            json={'charana': 'pratham', 'mandala_number': 1, 'experience_text': 'Deep stillness in M1'},
            headers={'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(c1.status_code, 200)
        c1_data = c1.get_json()
        self.assertTrue(c1_data['success'])
        self.assertEqual(c1_data['next_mandala_unlocked'], 2)

        seeker.clear_journey_cache()
        after_m1 = seeker.get_charana_mandalas('pratham')
        self.assertTrue(after_m1[0]['is_completed'])
        self.assertTrue(after_m1[1]['is_accessible'], 'M2 must unlock when M1 completes')
        self.assertIsNotNone(after_m1[1]['started_at'], 'M2 48-day clock must start automatically upon M1 completion')
        self.assertEqual(after_m1[1]['attempt_status'], 'in_progress')
        self.assertFalse(after_m1[2]['is_accessible'], 'M3 MUST stay locked until M2 completes')

        # Attempting to complete M2 immediately (Day 0) must be blocked by 48-day rule
        c2_early = self.client.post(
            '/api/sadhana/mandala/complete',
            json={'charana': 'pratham', 'mandala_number': 2},
            headers={'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(c2_early.status_code, 400)
        self.assertIn('48 days', c2_early.get_json()['error'])

        # Fast-forward M2 attempt start to 49 days ago -> complete M2 -> M3 unlocks & /stage/73 is accessible
        m2_att = MandalaAttempt.query.filter_by(user_id=seeker.id, charana='pratham', mandala_number=2, status='in_progress').first()
        self.assertIsNotNone(m2_att)
        m2_att.started_at = datetime.utcnow() - timedelta(days=49)
        db.session.commit()

        c2_ok = self.client.post(
            '/api/sadhana/mandala/complete',
            json={'charana': 'pratham', 'mandala_number': 2, 'experience_text': 'Steady M2'},
            headers={'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(c2_ok.status_code, 200)
        self.assertEqual(c2_ok.get_json()['next_mandala_unlocked'], 3)

        seeker.clear_journey_cache()
        after_m2 = seeker.get_charana_mandalas('pratham')
        self.assertTrue(after_m2[2]['is_accessible'], 'M3 must unlock when M2 completes')
        self.assertIsNotNone(after_m2[2]['started_at'])
        self.assertEqual(self.client.get('/stage/73').status_code, 200)

    def test_03_approve_stage_request_works_for_post_purva_and_custom_mandalas(self):
        """Item 2: StageAccessRequest submission + Admin approval works for 42..93 and custom >1000."""
        seeker = self._make_user(approved=True)
        seeker.pratham_charana_diksha_access = True
        seeker.pratham_charana_diksha_started_at = datetime.utcnow() - timedelta(days=50)
        custom_m = UserCustomMandala(
            user_id=seeker.id,
            charana='purva',
            mandala_number=4,
            title='Custom Tapasya 4',
            duration_days=48,
            is_accessible=False,
        )
        db.session.add(custom_m)
        db.session.commit()
        custom_stage_id = custom_m.id + 1000

        # Make Purva M3 unlocked & 50 days elapsed (not yet completed) so M4 is still locked but eligible to request
        now = datetime.utcnow()
        seeker.mandala_1_completed_at = now
        seeker.mandala_2_completed_at = now
        seeker.mandala_3_access = True
        seeker.mandala_3_started_at = now - timedelta(days=50)
        seeker.mandala_3_completed_at = None
        db.session.commit()

        # Login as seeker and request stage 72 (Pratham M2) and custom_stage_id
        self._login_as(seeker)
        html = self.client.get('/sadhana-paddhati').get_data(as_text=True)
        csrf_token = re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)

        r72 = self.client.post(
            '/auth/request-stage-access',
            json={'stage_number': 72},
            headers={'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(r72.status_code, 200, r72.get_data(as_text=True))
        self.assertIn('Pratham Charana Diksha', r72.get_json()['message'])

        rcust = self.client.post(
            '/auth/request-stage-access',
            json={'stage_number': custom_stage_id},
            headers={'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(rcust.status_code, 200, rcust.get_data(as_text=True))

        req72 = StageAccessRequest.query.filter_by(user_id=seeker.id, stage_number=72).first()
        req_cust = StageAccessRequest.query.filter_by(user_id=seeker.id, stage_number=custom_stage_id).first()
        self.assertEqual(req72.get_stage_name(), 'Pratham Charana Diksha · Mandala 2')
        self.assertIn('Custom Tapasya 4', req_cust.get_stage_name())

        # Switch client session cleanly (clear cached Flask-Login & CSRF values on shared test app_context g)
        from flask import g
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        admin_client = self.app.test_client()
        with admin_client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True
        admin_res = admin_client.get(f'/auth/admin/users/{seeker.id}')
        self.assertEqual(admin_res.status_code, 200)
        admin_html = admin_res.get_data(as_text=True)
        admin_csrf = re.search(r"const csrfToken = '([^']+)';", admin_html).group(1)

        a72 = admin_client.post(
            f'/auth/admin/approve_stage_request/{req72.id}',
            data={'action': 'approve', 'csrf_token': admin_csrf},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(a72.status_code, 200, a72.get_data(as_text=True))
        self.assertTrue(a72.get_json()['success'])

        acust = admin_client.post(
            f'/auth/admin/approve_stage_request/{req_cust.id}',
            data={'action': 'approve', 'csrf_token': admin_csrf},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(acust.status_code, 200, acust.get_data(as_text=True))
        self.assertEqual(acust.status_code, 200)
        self.assertTrue(acust.get_json()['success'])

        seeker.clear_journey_cache()
        self.assertTrue(seeker.has_mandala_access(72), 'Stage 72 must now be unlocked for seeker')
        self.assertTrue(seeker.has_mandala_access(custom_stage_id), 'Custom mandala must now be unlocked for seeker')
        db.session.refresh(custom_m)
        self.assertTrue(custom_m.is_accessible)

    def test_04_admin_viewing_devotee_receives_devotee_client_state(self):
        """Item 5: /sadhana-paddhati?user_id=<id> renders the selected devotee's lock states & unlock buttons."""
        seeker = self._make_user(approved=True)
        self._login_as(self.admin)

        resp = self.client.get(f'/sadhana-paddhati?user_id={seeker.id}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Locked gateway override button must be visible to Admin inspecting locked devotee
        self.assertIn("adminQuickUnlockCharana('pratham')", html)
        self.assertIn('/unlock-charana', html)

        # USER_ACCESS must reflect seeker (1: true, 2: false, 7: false), NOT admin all-true
        ua_block = re.search(r'const USER_ACCESS = \{(.*?)\};', html, re.S)
        self.assertIsNotNone(ua_block)
        ua_text = ua_block.group(1)
        self.assertIn('1: true,', ua_text)
        self.assertIn('2: false,', ua_text)
        self.assertIn('7: false,', ua_text)

    def test_05_purva_m1_requires_approval_and_stage_labels_match_charanas(self):
        """Item 7: Unapproved seekers cannot access Purva M1 or /stage/1; stage/phase labels are consistent."""
        unapproved = self._make_user(approved=False)
        self.assertFalse(unapproved.get_charana_mandalas('purva')[0]['is_accessible'])
        self.assertFalse(unapproved.has_mandala_access(1))

        self._login_as(unapproved)
        res = self.client.get('/stage/1', follow_redirects=False)
        self.assertEqual(res.status_code, 302, 'Unapproved user must not enter /stage/1')

        # Canonical StageAccessRequest labels
        self.assertEqual(StageAccessRequest(stage_number=4).get_stage_name(), '8 Mukhi Rudraksha Diksha · Mandala 1')
        self.assertEqual(StageAccessRequest(stage_number=5).get_stage_name(), '11 Mukhi Rudraksha Diksha · Mandala 1')
        self.assertEqual(StageAccessRequest(stage_number=6).get_stage_name(), '14 Mukhi Rudraksha Diksha · Mandala 1')
        self.assertEqual(StageAccessRequest(stage_number=72).get_stage_name(), 'Pratham Charana Diksha · Mandala 2')

        # Tritiya phase label matches Phase III across template & meta
        self._login_as(self.admin)
        p_html = self.client.get('/sadhana-paddhati').get_data(as_text=True)
        self.assertIn('PHASE III · SUPREME UNION', p_html)
        self.assertNotIn('PHASE IV · SUPREME UNION', p_html)

    def test_06_devi_mandalas_are_33_days_each(self):
        """Devi Mandala 1, 2, and 3 must all be 33 days across backend stages, labels, and templates."""
        self.assertEqual(StageAccessRequest(stage_number=101).get_stage_name(), 'Devi Mandala 1 (33 days)')
        self.assertEqual(StageAccessRequest(stage_number=102).get_stage_name(), 'Devi Mandala 2 (33 days)')
        self.assertEqual(StageAccessRequest(stage_number=103).get_stage_name(), 'Devi Mandala 3 (33 days)')

        self._login_as(self.admin)
        p_html = self.client.get('/sadhana-paddhati').get_data(as_text=True)
        self.assertIn('3 Devi Mandalas · 33 Days Each (99 Days Total)', p_html)
        self.assertNotIn('66 Days', p_html)
        self.assertNotIn('198 Days', p_html)

        for st_num in (1, 2, 3):
            res = self.client.get(f'/devi-stage/{st_num}')
            self.assertEqual(res.status_code, 200)
            html = res.get_data(as_text=True)
            self.assertIn('33 Days', html)
            self.assertNotIn('66 days', html.lower())
            self.assertNotIn('99 days', html.lower())


if __name__ == '__main__':
    unittest.main(verbosity=2)
