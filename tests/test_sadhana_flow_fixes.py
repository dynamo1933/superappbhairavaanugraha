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
    CharanaSubmission,
    MandalaSadhanaRegistration,
    AppNotification,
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
                AppNotification.query.filter_by(user_id=uid).delete()
                MandalaSadhanaRegistration.query.filter_by(user_id=uid).delete()
                CharanaSubmission.query.filter_by(user_id=uid).delete()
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

        acust = admin_client.post(
            f'/auth/admin/approve_stage_request/{req_cust.id}',
            data={'action': 'approve', 'csrf_token': admin_csrf},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(acust.status_code, 200, acust.get_data(as_text=True))
        self.assertTrue(acust.get_json()['success'])

        a72 = admin_client.post(
            f'/auth/admin/approve_stage_request/{req72.id}',
            data={'action': 'approve', 'csrf_token': admin_csrf},
            headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'},
        )
        self.assertEqual(a72.status_code, 200, a72.get_data(as_text=True))
        self.assertTrue(a72.get_json()['success'])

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

    def test_07_js_fixes_routes_dom_and_safe_data_attributes(self):
        """Verify missing API endpoints, donations test DOM containers, and safe data-* sidebar buttons."""
        seeker = self._make_user(approved=True)
        seeker.phone = '+91 9876500000'
        db.session.commit()

        self._login_as(self.admin)

        # 1. /admin/api/user-details/<id>
        u_res = self.client.get(f'/admin/api/user-details/{seeker.id}')
        self.assertEqual(u_res.status_code, 200)
        u_data = u_res.get_json()
        self.assertEqual(u_data['email'], seeker.email)
        self.assertEqual(u_data['phone'], '+91 9876500000')

        # 2. /api/network-info
        n_res = self.client.get('/api/network-info')
        self.assertEqual(n_res.status_code, 200)
        n_data = n_res.get_json()
        self.assertEqual(n_data['status'], 'running')
        self.assertIn('url', n_data)

        # 3. /admin/donations has sheets-test-results and sheets-test-content
        d_html = self.client.get('/admin/donations').get_data(as_text=True)
        self.assertIn('id="sheets-test-results"', d_html)
        self.assertIn('id="sheets-test-content"', d_html)

        # 4. /auth/admin/users uses data-* delegation (no raw tojson in onclick="...")
        au_html = self.client.get('/auth/admin/users').get_data(as_text=True)
        self.assertNotRegex(au_html, r'onclick="[^"]*\|tojson')
        self.assertIn('btn-review-charana', au_html)
        self.assertIn('btn-reply-query', au_html)

    def test_08_admin_bypass_auto_completes_all_preceding_mandalas_and_charanas(self):
        """Admin bypass to a later Charana or Mandala marks all preceding stages completed (single active trend)."""
        seeker = self._make_user(approved=True)
        old_attempt = MandalaAttempt(
            user_id=seeker.id,
            charana='purva',
            mandala_number=1,
            attempt_number=1,
            status='in_progress',
            started_at=datetime.utcnow() - timedelta(days=5),
        )
        pending_req = StageAccessRequest(
            user_id=seeker.id,
            stage_number=2,
            status='pending',
            notes='Waiting for M2',
        )
        db.session.add(old_attempt)
        db.session.add(pending_req)
        db.session.commit()

        from flask import g
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        admin_client = self.app.test_client()
        with admin_client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True
        admin_html = admin_client.get(f'/auth/admin/users/{seeker.id}').get_data(as_text=True)
        admin_csrf = re.search(r"const csrfToken = '([^']+)';", admin_html).group(1)

        # 1. Bypass directly to 'dutiya' via /unlock-charana
        u_res = admin_client.post(
            f'/auth/admin/user/{seeker.id}/unlock-charana',
            json={'charana': 'dutiya'},
            headers={'X-CSRFToken': admin_csrf, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(u_res.status_code, 200, u_res.get_data(as_text=True))
        self.assertTrue(u_res.get_json()['success'])

        db.session.expire_all()
        seeker = User.query.get(seeker.id)
        seeker.clear_journey_cache()

        # Single active trend must be 'dutiya'
        self.assertEqual(seeker.get_current_charana(), 'dutiya')

        # All preceding Charanas & Mandalas must be completed
        for prev_ch in ('purva', 'pratham', 'rudraksha_8', 'rudraksha_11'):
            mandalas = seeker.get_charana_mandalas(prev_ch)
            for m in mandalas:
                self.assertTrue(m['is_accessible'], f'{prev_ch} M{m["mandala_number"]} must be accessible')
                self.assertTrue(m['is_completed'], f'{prev_ch} M{m["mandala_number"]} must be auto-completed')
            sub = CharanaSubmission.query.filter_by(user_id=seeker.id, charana=prev_ch).first()
            self.assertIsNotNone(sub, f'{prev_ch} must have an approved CharanaSubmission')
            self.assertEqual(sub.status, 'approved')

        # Prior attempt & pending stage request must no longer remain active/pending
        db.session.refresh(old_attempt)
        self.assertEqual(old_attempt.status, 'completed')
        db.session.refresh(pending_req)
        self.assertEqual(pending_req.status, 'approved')

        # Only M1 of dutiya should be open & active
        dutiya_mandalas = seeker.get_charana_mandalas('dutiya')
        self.assertTrue(dutiya_mandalas[0]['is_accessible'])
        self.assertFalse(dutiya_mandalas[0]['is_completed'])
        self.assertFalse(dutiya_mandalas[1]['is_accessible'])
        self.assertFalse(dutiya_mandalas[2]['is_accessible'])

        # 2. Bypass directly to dutiya Mandala 3 via /toggle-mandala -> M1 & M2 auto-complete
        t_res = admin_client.post(
            f'/auth/admin/user/{seeker.id}/toggle-mandala',
            json={'charana': 'dutiya', 'mandala_number': 3, 'grant': True},
            headers={'X-CSRFToken': admin_csrf, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(t_res.status_code, 200, t_res.get_data(as_text=True))
        self.assertTrue(t_res.get_json()['success'])

        db.session.expire_all()
        seeker = User.query.get(seeker.id)
        seeker.clear_journey_cache()
        dutiya_after = seeker.get_charana_mandalas('dutiya')
        self.assertTrue(dutiya_after[0]['is_completed'])
        self.assertTrue(dutiya_after[1]['is_completed'])
        self.assertTrue(dutiya_after[2]['is_accessible'])
        self.assertFalse(dutiya_after[2]['is_completed'])
        in_prog_attempts = MandalaAttempt.query.filter_by(user_id=seeker.id, status='in_progress').all()
        self.assertEqual([(a.charana, a.mandala_number) for a in in_prog_attempts], [('dutiya', 3)])

        # 3. Verify bulk stage-access bypass also auto-completes all earlier Charanas
        seeker2 = self._make_user(approved=True)
        sa_res = admin_client.post(
            f'/auth/admin/user/{seeker2.id}/stage-access',
            data={'csrf_token': admin_csrf, 'tritiya_charana_access': 'on'},
            follow_redirects=False,
        )
        self.assertEqual(sa_res.status_code, 302)
        db.session.expire_all()
        seeker2 = User.query.get(seeker2.id)
        seeker2.clear_journey_cache()
        self.assertEqual(seeker2.get_current_charana(), 'tritiya')
        for prev_ch in ('purva', 'pratham', 'rudraksha_8', 'rudraksha_11', 'dutiya', 'rudraksha_14'):
            for m in seeker2.get_charana_mandalas(prev_ch):
                self.assertTrue(m['is_completed'], f'stage-access bypass should complete {prev_ch} M{m["mandala_number"]}')

    def test_09_mandala_vow_restricted_to_current_charana_and_ashtami(self):
        """Mandala Vow UI & endpoints allow ONLY current active Charana + Ashtami Sadhana."""
        seeker = self._make_user(approved=True)
        m1_start = datetime.utcnow() - timedelta(days=7)
        seeker.mandala_1_started_at = m1_start
        db.session.commit()

        from flask import g
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        self._login_as(seeker)

        # 1. GET /mandala-sadhana while on 'purva' shows ONLY Choose, Purva Charana, Ashtami Sadhana
        get_res = self.client.get('/mandala-sadhana')
        self.assertEqual(get_res.status_code, 200)
        html = get_res.get_data(as_text=True)
        select_match = re.search(r'<select[^>]*name="sadhana_type"[^>]*>(.*?)</select>', html, re.S)
        self.assertIsNotNone(select_match)
        options_html = select_match.group(1)
        option_vals = re.findall(r'<option[^>]*value="([^"]*)"', options_html)
        self.assertEqual(option_vals, ['', 'Purva Charaṇa', 'Aṣṭamī Sādhana'])
        self.assertNotIn('Prathama Charaṇa', options_html)
        self.assertNotIn('Dvitīya Charaṇa', options_html)
        self.assertNotIn('Tṛtīya Charaṇa', options_html)
        self.assertNotIn('Rudrākṣa Anugraha Sādhana', options_html)

        # Querying another charana normalizes back to current 'purva'
        tampered_get = self.client.get('/mandala-sadhana?charana=tritiya&mandala=3').get_data(as_text=True)
        self.assertIn('name="charana" type="hidden" value="purva"', tampered_get)

        csrf_token = re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)

        # 2. Form POST with disallowed Charana stream or tampered charana is blocked
        bad_stream_post = self.client.post(
            '/mandala-sadhana',
            data={
                'csrf_token': csrf_token,
                'charana': 'purva',
                'mandala_number': '1',
                'email': seeker.email,
                'full_name': seeker.full_name,
                'sadhana_type': 'Tṛtīya Charaṇa',
                'sadhana_start_date': datetime.utcnow().strftime('%Y-%m-%d'),
                'mandala_48_commitment': 'Yes',
                'mandala_144_commitment': 'No',
                'commitment_text': 'Trying to submit a vow for another Charana.',
            },
        )
        self.assertEqual(bad_stream_post.status_code, 200)
        self.assertEqual(MandalaSadhanaRegistration.query.filter_by(user_id=seeker.id).count(), 0)

        bad_charana_post = self.client.post(
            '/mandala-sadhana',
            data={
                'csrf_token': csrf_token,
                'charana': 'tritiya',
                'mandala_number': '1',
                'email': seeker.email,
                'full_name': seeker.full_name,
                'sadhana_type': 'Purva Charaṇa',
                'sadhana_start_date': datetime.utcnow().strftime('%Y-%m-%d'),
                'mandala_48_commitment': 'Yes',
                'mandala_144_commitment': 'No',
                'commitment_text': 'Trying to spoof hidden charana field.',
            },
        )
        self.assertEqual(bad_charana_post.status_code, 403)
        self.assertEqual(MandalaSadhanaRegistration.query.filter_by(user_id=seeker.id).count(), 0)

        # 3. API POST rejects wrong charana, locked mandala, or mismatched sadhana_type
        api_headers = {'X-CSRFToken': csrf_token, 'X-Requested-With': 'XMLHttpRequest'}
        r_wrong_ch = self.client.post(
            '/api/mandala-sadhana',
            json={'charana': 'tritiya', 'mandala_number': 1, 'sadhana_type': 'Tṛtīya Charaṇa', 'commitment_text': 'Attempt on locked Charana.'},
            headers=api_headers,
        )
        self.assertEqual(r_wrong_ch.status_code, 403)

        r_locked_m = self.client.post(
            '/api/mandala-sadhana',
            json={'charana': 'purva', 'mandala_number': 2, 'sadhana_type': 'Purva Charaṇa', 'commitment_text': 'Attempt on locked M2.'},
            headers=api_headers,
        )
        self.assertEqual(r_locked_m.status_code, 403)

        r_wrong_type = self.client.post(
            '/api/mandala-sadhana',
            json={'charana': 'purva', 'mandala_number': 1, 'sadhana_type': 'Prathama Charaṇa', 'commitment_text': 'Attempt with wrong stream label.'},
            headers=api_headers,
        )
        self.assertEqual(r_wrong_type.status_code, 400)

        # 4. API POST succeeds for current Charana AND Ashtami Sadhana (without resetting M1 clock)
        r_ok_curr = self.client.post(
            '/api/mandala-sadhana',
            json={'charana': 'purva', 'mandala_number': 1, 'sadhana_type': 'Purva Charaṇa', 'commitment_text': 'Devoted daily practice for Purva M1.'},
            headers=api_headers,
        )
        self.assertEqual(r_ok_curr.status_code, 200, r_ok_curr.get_data(as_text=True))

        # Restore M1 started_at to 7 days ago, then submit Ashtami Sadhana vow -> clock must stay intact
        seeker_ref = User.query.get(seeker.id)
        seeker_ref.mandala_1_started_at = m1_start
        db.session.commit()

        r_ok_ashtami = self.client.post(
            '/api/mandala-sadhana',
            json={'sadhana_type': 'Aṣṭamī Sādhana', 'commitment_text': 'Observing Krishna Paksha Ashtami austerity.'},
            headers=api_headers,
        )
        self.assertEqual(r_ok_ashtami.status_code, 200, r_ok_ashtami.get_data(as_text=True))
        db.session.refresh(seeker_ref)
        self.assertEqual(seeker_ref.mandala_1_started_at.date(), m1_start.date())

        # 5. Bypass seeker to 'rudraksha_8' -> vow dropdown updates to Rudraksha + Ashtami only
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        admin_client = self.app.test_client()
        with admin_client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True
        admin_html = admin_client.get(f'/auth/admin/users/{seeker.id}').get_data(as_text=True)
        admin_csrf = re.search(r"const csrfToken = '([^']+)';", admin_html).group(1)
        u_r8 = admin_client.post(
            f'/auth/admin/user/{seeker.id}/unlock-charana',
            json={'charana': 'rudraksha_8'},
            headers={'X-CSRFToken': admin_csrf, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(u_r8.status_code, 200, u_r8.get_data(as_text=True))
        self.assertTrue(u_r8.get_json()['success'])

        db.session.expire_all()
        seeker_ref = User.query.get(seeker.id)
        seeker_ref.clear_journey_cache()
        self.assertEqual(seeker_ref.get_current_charana(), 'rudraksha_8')

        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        self._login_as(seeker_ref)
        r8_html = self.client.get('/mandala-sadhana').get_data(as_text=True)
        r8_select = re.search(r'<select[^>]*name="sadhana_type"[^>]*>(.*?)</select>', r8_html, re.S).group(1)
        r8_vals = re.findall(r'<option[^>]*value="([^"]*)"', r8_select)
        self.assertEqual(r8_vals, ['', 'Rudrākṣa Anugraha Sādhana', 'Aṣṭamī Sādhana'])
        self.assertIn('8 Mukhi Rudraksha Diksha', r8_select)
        self.assertNotIn('Purva Charaṇa', r8_select)

    def test_10_add_mandala_restricted_to_active_charana(self):
        """Admin Add Mandala button, modal dropdown, and API restrict to the devotee's current active Charana."""
        seeker = self._make_user(approved=True)
        self._login_as(self.admin)

        # 1. Seeker active in 'purva' -> modal select & Add Mandala button restricted to 'purva'
        res_purva = self.client.get(f'/sadhana-paddhati?user_id={seeker.id}')
        self.assertEqual(res_purva.status_code, 200)
        html_purva = res_purva.get_data(as_text=True)

        sel_purva = re.search(r'<select id="custom-charana"[^>]*>(.*?)</select>', html_purva, re.S).group(1)
        opts_purva = re.findall(r'<option value="([^"]+)"', sel_purva)
        self.assertEqual(opts_purva, ['purva'])
        self.assertIn("openAddMandalaModal('purva')", html_purva)
        self.assertNotIn("openAddMandalaModal('pratham')", html_purva)
        self.assertNotIn("openAddMandalaModal('dutiya')", html_purva)

        # 2. Bypass seeker to 'dutiya' -> only 'dutiya' has Add Mandala & modal dropdown option
        admin_csrf = re.search(r'<meta name="csrf-token" content="([^"]+)"', html_purva).group(1)
        u_res = self.client.post(
            f'/auth/admin/user/{seeker.id}/unlock-charana',
            json={'charana': 'dutiya'},
            headers={'X-CSRFToken': admin_csrf, 'X-Requested-With': 'XMLHttpRequest'},
        )
        self.assertEqual(u_res.status_code, 200)

        res_dutiya = self.client.get(f'/sadhana-paddhati?user_id={seeker.id}')
        self.assertEqual(res_dutiya.status_code, 200)
        html_dutiya = res_dutiya.get_data(as_text=True)

        sel_dutiya = re.search(r'<select id="custom-charana"[^>]*>(.*?)</select>', html_dutiya, re.S).group(1)
        opts_dutiya = re.findall(r'<option value="([^"]+)"', sel_dutiya)
        self.assertEqual(opts_dutiya, ['dutiya'])
        self.assertIn("openAddMandalaModal('dutiya')", html_dutiya)
        self.assertNotIn("openAddMandalaModal('purva')", html_dutiya)
        self.assertNotIn("openAddMandalaModal('pratham')", html_dutiya)

        # 3. Backend /add-mandala rejects another Charana (400) and allows current 'dutiya' (200)
        bad_add = self.client.post(
            f'/admin/user/{seeker.id}/add-mandala',
            json={'charana': 'purva', 'mandala_number': 4, 'title': 'Out-of-Stage Mandala', 'duration_days': 48},
        )
        self.assertEqual(bad_add.status_code, 400)
        self.assertFalse(bad_add.get_json()['success'])

        ok_add = self.client.post(
            f'/admin/user/{seeker.id}/add-mandala',
            json={'charana': 'dutiya', 'mandala_number': 4, 'title': 'Dutiya Extra Mandala', 'duration_days': 48, 'is_accessible': False},
        )
        self.assertEqual(ok_add.status_code, 200, ok_add.get_data(as_text=True))
        self.assertTrue(ok_add.get_json()['success'])

    def test_11_kalashtami_csv_ticker_and_api(self):
        """Kalashtami CSV drives SSR ticker, /ashtami highlight, and /api/next-ashtami rollover."""
        from app import ASHTAMI_DATES, IST_TZ, get_next_kalashtami

        self.assertEqual(len(ASHTAMI_DATES), 38)
        self.assertEqual(ASHTAMI_DATES[0]['date'], '2026-12-30')
        self.assertEqual(ASHTAMI_DATES[-1]['date'], '2029-12-28')

        # 1. Upcoming before start
        nxt1 = get_next_kalashtami(datetime(2026, 12, 18, 11, 22, tzinfo=IST_TZ))
        self.assertEqual(nxt1['date'], '2026-12-30')
        self.assertEqual(nxt1['start_iso'], '2026-12-30T12:37:00+05:30')
        self.assertEqual(nxt1['end_iso'], '2026-12-31T12:33:00+05:30')
        self.assertEqual(nxt1['display_ist'], 'Dec 30, 12:37 PM – Dec 31, 12:33 PM IST')

        # 2. Still active while before Ashtami_Ends_IST on Dec 31 morning
        nxt_during = get_next_kalashtami(datetime(2026, 12, 31, 9, 0, tzinfo=IST_TZ))
        self.assertEqual(nxt_during['date'], '2026-12-30')

        # 3. Automatically rolls over right after Ashtami_Ends_IST passes
        nxt_after = get_next_kalashtami(datetime(2026, 12, 31, 12, 34, tzinfo=IST_TZ))
        self.assertEqual(nxt_after['date'], '2027-01-29')
        self.assertEqual(nxt_after['display_ist'], 'Jan 29, 4:03 AM – Jan 30, 4:59 AM IST')

        # 4. API endpoints serve CSV dataset
        api_res = self.client.get('/api/next-ashtami')
        self.assertEqual(api_res.status_code, 200)
        api_json = api_res.get_json()
        expected_live = get_next_kalashtami()
        self.assertEqual(api_json['date'], expected_live['date'])
        self.assertEqual(api_json['start_iso'], expected_live['start_iso'])
        self.assertEqual(api_json['end_iso'], expected_live['end_iso'])

        all_res = self.client.get('/api/next-ashtami?all=true')
        self.assertEqual(all_res.status_code, 200)
        self.assertEqual(len(all_res.get_json()['ashtamis']), 38)

        # 5. SSR ticker across pages uses live CSV entry (not stale 2026-10-03)
        for path in ('/', '/ashtami', '/jnana-samvada'):
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn(expected_live['start_iso'], html, f'{path} missing live start_iso')
            self.assertIn(expected_live['end_iso'], html, f'{path} missing live end_iso')
            self.assertIn(expected_live['display_ist'], html, f'{path} missing live display_ist')
            self.assertNotIn('2026-10-03T08:00:00+05:30', html)

        # Profile dropdowns must not include Mandala Sadhana Vow link and load v5 timezone script
        from flask import g
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        seeker = self._make_user(approved=True)
        self._login_as(seeker)
        for path in ('/sadhana-paddhati', '/jnana-samvada'):
            page_html = self.client.get(path).get_data(as_text=True)
            dd_match = re.search(r'<div class="user-dropdown-menu">(.*?)Sign Out</a>', page_html, re.S)
            self.assertIsNotNone(dd_match, f'{path} missing user-dropdown-menu')
            self.assertNotIn('Mandala Sādhana Vow', dd_match.group(1))
            self.assertNotIn('/mandala-sadhana', dd_match.group(1))
            self.assertIn('/static/js/superapp.js?v=5', page_html)
            if path == '/sadhana-paddhati':
                self.assertNotIn('sadhak-status-banner', page_html)
                self.assertNotIn('Initiated Sadhak Status', page_html)

        js_res = self.client.get('/static/js/superapp.js?v=5')
        self.assertEqual(js_res.status_code, 200)
        js_txt = js_res.get_data(as_text=True)
        self.assertIn("localStorage.removeItem('bhairava_ashtami_user_tz')", js_txt)
        self.assertIn('bhairava_ashtami_user_tz_v2', js_txt)
        self.assertIn('Intl.DateTimeFormat().resolvedOptions().timeZone', js_txt)

        # /stage/7 defines all CSS custom properties so text has high contrast on dark-gold cards
        g.pop('_login_user', None)
        g.pop('csrf_token', None)
        self._login_as(self.admin)
        st7_res = self.client.get('/stage/7')
        self.assertEqual(st7_res.status_code, 200)
        st7_html = st7_res.get_data(as_text=True)
        self.assertIn('--primary-red: #f0d48a;', st7_html)
        self.assertIn('--text-dark: #f2ead9;', st7_html)
        self.assertNotIn('#fefaf6', st7_html)


if __name__ == '__main__':
    unittest.main(verbosity=2)
