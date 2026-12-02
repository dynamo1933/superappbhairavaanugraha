import unittest
import uuid
from datetime import datetime, date, timedelta
from flask import g

from app import app, db
from models import (
    User, MandalaSadhanaRegistration, MandalaAttempt,
    CharanaSubmission, SadhanaJournal, SadhanaQuery, AppNotification
)


class TestSpiritualJourneyWorkflow(unittest.TestCase):
    """End-to-end unit & integration tests for the Sadhaka Spiritual Journey Workflow."""

    def setUp(self):
        self.app = app
        self.app.config['WTF_CSRF_ENABLED'] = False
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()

        self.admin = User.query.filter_by(role='admin').first()
        self.assertIsNotNone(self.admin, "Admin user must exist for workflow tests")

        uid = uuid.uuid4().hex[:8]
        self.sadhak = User(
            username=f'unit_sadhak_{uid}',
            email=f'unit_sadhak_{uid}@example.com',
            full_name='Arjuna Test Sadhaka',
            country_code='+91',
            phone='+91 9876543210',
            city='Varanasi',
            state='Uttar Pradesh',
            country='India',
            location='Varanasi, Uttar Pradesh, India',
            address='Dashashwamedh Road',
            gender='Male',
            date_of_birth=date(1994, 5, 15),
            preferred_language='Sanskrit',
            referral_source='YouTube Discourse',
            practice_level='Intermediate',
            purpose='Seeking steady devotion and inner stillness through Bhairava Sadhana.',
            role='user',
            is_approved=False,
            is_active=True,
            mandala_1_access=True,
            mandala_2_access=False,
            mandala_3_access=False,
        )
        self.sadhak.set_password('TestPass123!')
        db.session.add(self.sadhak)
        db.session.commit()

    def tearDown(self):
        try:
            if self.sadhak and self.sadhak.id:
                AppNotification.query.filter(
                    db.or_(
                        AppNotification.recipient_id == self.sadhak.id,
                        AppNotification.related_user_id == self.sadhak.id
                    )
                ).delete(synchronize_session=False)
                SadhanaQuery.query.filter_by(user_id=self.sadhak.id).delete()
                SadhanaJournal.query.filter_by(user_id=self.sadhak.id).delete()
                CharanaSubmission.query.filter_by(user_id=self.sadhak.id).delete()
                MandalaAttempt.query.filter_by(user_id=self.sadhak.id).delete()
                MandalaSadhanaRegistration.query.filter_by(user_id=self.sadhak.id).delete()
                db.session.delete(self.sadhak)
                db.session.commit()
        except Exception:
            db.session.rollback()
        self.app_context.pop()

    def _login_as(self, user):
        g.pop('_login_user', None)
        with self.client.session_transaction() as sess:
            sess.clear()
            sess['_user_id'] = str(user.id)
            sess['_fresh'] = True

    def test_01_post_registration_approval_and_purva_unlock(self):
        """Login stays gated until admin approval; post-approval Purva Charan & Paddhati are unlocked."""
        self.assertFalse(self.sadhak.can_login())

        self._login_as(self.admin)
        resp = self.client.post('/auth/admin/approve_user', data={
            'user_id': str(self.sadhak.id),
            'action': 'approve',
            'notes': 'Sincere sankalpa verified'
        })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()['success'])

        db.session.refresh(self.sadhak)
        self.assertTrue(self.sadhak.can_login())
        self.assertEqual(self.sadhak.approval_notes, 'Sincere sankalpa verified')
        self.assertTrue(self.sadhak.is_charana_unlocked('purva'))

        self._login_as(self.sadhak)
        res_pad = self.client.get('/sadhana-paddhati')
        self.assertEqual(res_pad.status_code, 200)
        pad_html = res_pad.data.decode('utf-8')
        self.assertIn('Purva Charan', pad_html)
        self.assertIn('Arjuna Test Sadhaka', pad_html)

        res_stage = self.client.get('/stage/1')
        self.assertEqual(res_stage.status_code, 200)

    def test_02_mandala_vow_mapping_48_day_completion_and_reinitiation(self):
        """Mandala Vow maps to Charana/Mandala, 48-day completion enforced, reinitiation logs incomplete attempt."""
        self.sadhak.is_approved = True
        db.session.commit()
        self._login_as(self.sadhak)

        # 1. Take mapped Mandala Vow
        start_recent = (datetime.utcnow() - timedelta(days=12)).strftime('%Y-%m-%d')
        vow_resp = self.client.post('/api/mandala-sadhana', json={
            'charana': 'purva',
            'mandala_number': 1,
            'commitment_text': 'I vow to practice Batuka Bhairava japa daily for 48 days.',
            'sadhana_start_date': start_recent,
            'mandala_48_commitment': 'Yes',
            'mandala_144_commitment': 'Yes',
            'sadhana_type': 'Purva Charaṇa'
        })
        self.assertEqual(vow_resp.status_code, 200)
        vow_data = vow_resp.get_json()
        self.assertTrue(vow_data['success'])
        self.assertEqual(vow_data['vow']['charana'], 'purva')
        self.assertEqual(vow_data['vow']['mandala_number'], 1)

        # 2. Completion before 48 days must be rejected
        early_comp = self.client.post('/api/sadhana/mandala/complete', json={
            'charana': 'purva',
            'mandala_number': 1,
            'experience_text': 'Trying early completion'
        })
        self.assertEqual(early_comp.status_code, 400)
        self.assertIn('48 days', early_comp.get_json()['error'])

        # 3. Reinitiate Mandala anytime -> logs incomplete attempt & starts attempt #2
        reinit_resp = self.client.post('/api/sadhana/mandala/reinitiate', json={
            'charana': 'purva',
            'mandala_number': 1,
            'reason': 'Travel interrupted daily Sandhya window'
        })
        self.assertEqual(reinit_resp.status_code, 200)
        reinit_data = reinit_resp.get_json()
        self.assertTrue(reinit_data['success'])
        self.assertEqual(reinit_data['incomplete_log']['status'], 'incomplete')
        self.assertEqual(reinit_data['new_attempt']['attempt_number'], 2)

        # Verify incomplete log shows on /sadhana-paddhati
        pad_html = self.client.get('/sadhana-paddhati').data.decode('utf-8')
        self.assertIn('Travel interrupted daily Sandhya window', pad_html)

        # 4. Simulate 49 elapsed days on attempt #2 -> completion succeeds with experience
        att2 = MandalaAttempt.query.get(reinit_data['new_attempt']['id'])
        att2.started_at = datetime.utcnow() - timedelta(days=49)
        db.session.commit()

        comp_resp = self.client.post('/api/sadhana/mandala/complete', json={
            'charana': 'purva',
            'mandala_number': 1,
            'experience_text': 'Deep calmness and steady focus throughout 48 days.'
        })
        self.assertEqual(comp_resp.status_code, 200)
        comp_data = comp_resp.get_json()
        self.assertTrue(comp_data['success'])
        self.assertEqual(comp_data['attempt']['status'], 'completed')

    def test_03_contextual_queries_and_notifications(self):
        """Sadhaka raises query during Mandala -> Admin alerted -> Admin replies -> Sadhaka notified."""
        self.sadhak.is_approved = True
        db.session.commit()
        self._login_as(self.sadhak)

        q_resp = self.client.post('/api/sadhana/queries', json={
            'charana': 'purva',
            'mandala_number': 1,
            'question': 'Should japa be done before sunrise if traveling?'
        })
        self.assertEqual(q_resp.status_code, 200)
        q_data = q_resp.get_json()
        self.assertTrue(q_data['success'])
        q_id = q_data['query']['id']

        admin_notif = AppNotification.query.filter_by(
            recipient_role='admin', category='sadhana_query', related_entity_id=q_id
        ).first()
        self.assertIsNotNone(admin_notif)

        # Admin replies
        self._login_as(self.admin)
        rep_resp = self.client.post(f'/auth/admin/query/{q_id}/reply', json={
            'reply': 'Yes, Brahma Muhurta before sunrise is ideal during travel.'
        })
        self.assertEqual(rep_resp.status_code, 200)
        self.assertTrue(rep_resp.get_json()['success'])

        user_notif = AppNotification.query.filter_by(
            recipient_role='user', recipient_id=self.sadhak.id, category='query_reply', related_entity_id=q_id
        ).first()
        self.assertIsNotNone(user_notif)

    def test_04_charana_submission_guruji_decision_and_next_charana_unlock(self):
        """3 Mandalas completed -> Sadhaka submits Charana -> Admin alerted & approves -> Next Charana unlocks."""
        self.sadhak.is_approved = True
        self.sadhak.mandala_2_access = True
        self.sadhak.mandala_3_access = True
        now = datetime.utcnow()
        past_50 = now - timedelta(days=50)
        for m_num in (1, 2, 3):
            db.session.add(MandalaAttempt(
                user_id=self.sadhak.id,
                charana='purva',
                mandala_number=m_num,
                attempt_number=1,
                status='completed',
                started_at=past_50,
                ended_at=now,
                experience_text=f'Completed Mandala {m_num} smoothly.'
            ))
        db.session.commit()

        self._login_as(self.sadhak)
        sub_resp = self.client.post('/api/sadhana/charana/submit', json={
            'charana': 'purva',
            'journey_summary': 'Completed 3 consecutive 48-day Mandalas in Purva Charan.',
            'experiences': 'Profound mental clarity and steady breath.',
            'transformation_notes': 'Greater patience, discipline, and devotion.'
        })
        self.assertEqual(sub_resp.status_code, 200)
        sub_id = sub_resp.get_json()['submission']['id']

        admin_notif = AppNotification.query.filter_by(
            recipient_role='admin', category='charana_submission', related_entity_id=sub_id
        ).first()
        self.assertIsNotNone(admin_notif)

        # Next Charana still locked before Guruji approval
        self.assertFalse(self.sadhak.is_charana_unlocked('pratham'))

        # Admin reviews & approves with subsequent Sadhana Paddhati details
        self._login_as(self.admin)
        dec_resp = self.client.post(f'/auth/admin/charana-submission/{sub_id}/decide', json={
            'decision': 'approved',
            'guruji_decision_notes': 'Blessed! Your Purva Charan discipline is accepted.',
            'subsequent_paddhati_details': 'Begin Pratham Charana Diksha with 2 hours daily Mauna and Guru Paduka dhyana.'
        })
        self.assertEqual(dec_resp.status_code, 200)
        dec_data = dec_resp.get_json()
        self.assertTrue(dec_data['success'])
        self.assertEqual(dec_data['next_charana_unlocked'], 'pratham')

        db.session.refresh(self.sadhak)
        self.assertTrue(self.sadhak.is_charana_completed('purva'))
        self.assertTrue(self.sadhak.is_charana_unlocked('pratham'))

        # Sadhaka sees Guruji's decision & can enter Pratham Charana
        self._login_as(self.sadhak)
        pad_html = self.client.get('/sadhana-paddhati').data.decode('utf-8')
        self.assertIn('Blessed! Your Purva Charan discipline is accepted.', pad_html)
        self.assertIn('Begin Pratham Charana Diksha', pad_html)
        self.assertEqual(self.client.get('/stage/7').status_code, 200)

        # Admin bypass unlock for Dutiya Charana
        self._login_as(self.admin)
        byp_resp = self.client.post(f'/auth/admin/user/{self.sadhak.id}/unlock-charana', json={'charana': 'dutiya'})
        self.assertEqual(byp_resp.status_code, 200)
        db.session.refresh(self.sadhak)
        self.assertTrue(self.sadhak.is_charana_unlocked('dutiya'))

    def test_05_spiritual_profile_journals_and_admin_profile_view(self):
        """Profile displays all registration fields + history + journals; Admin detail displays Sadhaka progress."""
        self.sadhak.is_approved = True
        db.session.commit()
        self._login_as(self.sadhak)

        j_resp = self.client.post('/auth/profile/journal', data={
            'charana': 'purva',
            'mandala_number': '1',
            'entry_date': date.today().strftime('%Y-%m-%d'),
            'title': 'Sandhya Reflection Day 15',
            'content': 'Mind settled easily during evening japa.'
        }, follow_redirects=True)
        self.assertEqual(j_resp.status_code, 200)
        prof_html = j_resp.data.decode('utf-8')
        self.assertIn('Varanasi', prof_html)
        self.assertIn('Uttar Pradesh', prof_html)
        self.assertIn('YouTube Discourse', prof_html)
        self.assertIn('1994', prof_html)
        self.assertIn('Sandhya Reflection Day 15', prof_html)

        # Admin user detail & users desk render cleanly
        self._login_as(self.admin)
        adm_users = self.client.get('/auth/admin/users')
        self.assertEqual(adm_users.status_code, 200)
        adm_detail = self.client.get(f'/auth/admin/users/{self.sadhak.id}')
        self.assertEqual(adm_detail.status_code, 200)
        detail_html = adm_detail.data.decode('utf-8')
        self.assertIn('Sadhaka Spiritual Progress', detail_html)
        self.assertIn('Sandhya Reflection Day 15', detail_html)


if __name__ == '__main__':
    unittest.main()
