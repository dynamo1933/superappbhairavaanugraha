import unittest
from datetime import datetime, timedelta
from app import app, db
from models import User, UserCustomMandala, CharanaSubmission

class TestSadhanaPaddhatiFeatures(unittest.TestCase):
    def setUp(self):
        self.app = app
        self.app_context = self.app.app_context()
        self.app_context.push()
        self.client = self.app.test_client()
        
        # Identify admin and test user
        self.admin = User.query.filter_by(role='admin').first()
        self.test_user = User.query.filter(User.role != 'admin').first()

    def tearDown(self):
        # Clean up any test custom mandalas or submissions created during testing
        try:
            if self.test_user:
                UserCustomMandala.query.filter_by(user_id=self.test_user.id, title='Unit Test Mandala').delete()
                CharanaSubmission.query.filter_by(user_id=self.test_user.id, journey_summary='Unit Test Purva Journey').delete()
                db.session.commit()
        except Exception:
            db.session.rollback()
        self.app_context.pop()

    def test_01_purva_charan_minimum_three_mandalas(self):
        """Feature 1: Purva Charan has a minimum of 3 base mandalas"""
        user = self.test_user or self.admin
        mandalas = user.get_charana_mandalas('purva')
        self.assertGreaterEqual(len(mandalas), 3, "Purva Charan must have at least 3 mandalas")
        self.assertEqual(mandalas[0]['mandala_number'], 1)
        self.assertEqual(mandalas[1]['mandala_number'], 2)
        self.assertEqual(mandalas[2]['mandala_number'], 3)

    def test_02_all_charanas_have_minimum_three_mandalas(self):
        """Feature 2: All 7 stages (Purva, Pratham, 8 Mukhi, 11 Mukhi, Dutiya, 14 Mukhi, Tritiya) have min 3 mandalas each"""
        user = self.test_user or self.admin
        stages = ['purva', 'pratham', 'rudraksha_8', 'rudraksha_11', 'dutiya', 'rudraksha_14', 'tritiya']
        for stage in stages:
            mandalas = user.get_charana_mandalas(stage)
            self.assertGreaterEqual(len(mandalas), 3, f"{stage} must have at least 3 mandalas")
            self.assertEqual(mandalas[0]['mandala_number'], 1, f"{stage} first mandala must be #1")
            self.assertEqual(mandalas[1]['mandala_number'], 2, f"{stage} second mandala must be #2")
            self.assertEqual(mandalas[2]['mandala_number'], 3, f"{stage} third mandala must be #3")

    def test_03_forty_eight_day_rule_enforcement(self):
        """Feature 3: Seeker can only request next Mandala after 48 elapsed days"""
        user = self.test_user
        if not user:
            self.skipTest("No non-admin test user found in DB")
        
        # Test normal user requesting mandala 2 when mandala 1 was never completed or started
        user.mandala_1_access = True
        user.mandala_1_started_at = datetime.utcnow() - timedelta(days=10) # Only 10 days in
        user.mandala_1_completed_at = None
        db.session.commit()

        can_req, elapsed, remaining, msg = user.can_request_mandala_access('purva', 2)
        self.assertFalse(can_req, "User with only 10 days on Mandala 1 must NOT be eligible for Mandala 2")
        self.assertEqual(elapsed, 10)
        self.assertEqual(remaining, 38)
        self.assertIn("48 days", msg)

        # After 48 days
        user.mandala_1_started_at = datetime.utcnow() - timedelta(days=49)
        db.session.commit()
        can_req_48, elapsed_48, remaining_48, msg_48 = user.can_request_mandala_access('purva', 2)
        self.assertTrue(can_req_48, "User with 49 days on Mandala 1 MUST be eligible for Mandala 2")
        self.assertEqual(remaining_48, 0)

    def test_04_admin_bypass_rule(self):
        """Feature 4: Administrator can access or grant access at any time"""
        self.assertTrue(self.admin.is_admin())
        can_req, elapsed, remaining, msg = self.admin.can_request_mandala_access('purva', 3)
        self.assertTrue(can_req, "Administrator must have instant access bypass anytime")
        self.assertEqual(remaining, 0)

    def test_05_exploding_gateways_unlock_logic(self):
        """Feature 5: Charana unlocks next Charana upon Guruji approval (or admin bypass)"""
        user = self.test_user
        if not user:
            self.skipTest("No test user found")

        prev_pratham_acc = user.pratham_charana_diksha_access
        prev_m1, prev_m2, prev_m3 = user.mandala_1_completed_at, user.mandala_2_completed_at, user.mandala_3_completed_at
        try:
            # Purva Charan is always unlocked
            self.assertTrue(user.is_charana_unlocked('purva'))

            # Pratham Charana is locked when Purva Charan is not completed/approved
            user.pratham_charana_diksha_access = False
            user.mandala_1_completed_at = None
            user.mandala_2_completed_at = None
            user.mandala_3_completed_at = None
            CharanaSubmission.query.filter_by(user_id=user.id, charana='purva').delete()
            db.session.commit()
            self.assertFalse(user.are_mandalas_completed('purva'))
            self.assertFalse(user.is_charana_completed('purva'))
            self.assertFalse(user.is_charana_unlocked('pratham'))

            # Complete Purva Charan 3 Mandalas -> ready for Guruji submission, still locked until approved
            user.mandala_1_completed_at = datetime.utcnow()
            user.mandala_2_completed_at = datetime.utcnow()
            user.mandala_3_completed_at = datetime.utcnow()
            db.session.commit()
            self.assertTrue(user.are_mandalas_completed('purva'))
            self.assertFalse(user.is_charana_unlocked('pratham'))

            # Guruji approves CharanaSubmission -> Purva marked completed & Pratham unlocks
            sub = CharanaSubmission(
                user_id=user.id,
                charana='purva',
                completed_mandalas_count=3,
                journey_summary='Unit Test Purva Journey',
                experiences='Steady Japa',
                transformation_notes='Deep stillness',
                status='approved'
            )
            db.session.add(sub)
            db.session.commit()
            self.assertTrue(user.is_charana_completed('purva'))
            self.assertTrue(user.is_charana_unlocked('pratham'))
        finally:
            CharanaSubmission.query.filter_by(user_id=user.id, journey_summary='Unit Test Purva Journey').delete()
            user.pratham_charana_diksha_access = prev_pratham_acc
            user.mandala_1_completed_at = prev_m1
            user.mandala_2_completed_at = prev_m2
            user.mandala_3_completed_at = prev_m3
            db.session.commit()

    def test_06_admin_add_custom_mandala_model(self):
        """Feature 6: Admin can add custom mandala cards to any charana for specific user"""
        user = self.test_user
        if not user:
            self.skipTest("No test user found")

        initial_count = len(user.get_charana_mandalas('purva'))

        # Create custom mandala
        custom_m = UserCustomMandala(
            user_id=user.id,
            charana='purva',
            mandala_number=initial_count + 1,
            title='Unit Test Mandala',
            essence='Spiritual concentration test',
            duration_days=48,
            is_accessible=True
        )
        db.session.add(custom_m)
        db.session.commit()

        updated_mandalas = user.get_charana_mandalas('purva')
        self.assertEqual(len(updated_mandalas), initial_count + 1)
        titles = [m['title'] for m in updated_mandalas]
        self.assertIn('Unit Test Mandala', titles)

    def test_07_api_admin_add_mandala_endpoint(self):
        """Feature 7: POST /admin/user/<id>/add-mandala API works correctly"""
        if not self.admin or not self.test_user:
            self.skipTest("Missing admin or test user")

        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True

        resp = self.client.post(
            f'/admin/user/{self.test_user.id}/add-mandala',
            json={
                'charana': 'purva',
                'mandala_number': 99,
                'title': 'Unit Test Mandala',
                'essence': 'API creation test',
                'duration_days': 48,
                'is_accessible': True
            }
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data.get('success'))
        self.assertEqual(data.get('mandala', {}).get('title'), 'Unit Test Mandala')

    def test_08_sadhana_paddhati_view_renders_ok(self):
        """Feature 8: /sadhana-paddhati endpoint renders 200 with all 7 stages having 3 mandalas each"""
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.admin.id)
            sess['_fresh'] = True

        resp = self.client.get('/sadhana-paddhati')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')
        self.assertIn('Purva Charan', html)
        self.assertIn('Pratham Charana Diksha', html)
        self.assertIn('8 Mukhi Rudraksha Diksha', html)
        self.assertIn('11 Mukhi Rudraksha Diksha', html)
        self.assertIn('Dutiya Charana', html)
        self.assertIn('14 Mukhi Rudraksha Diksha', html)
        self.assertIn('Tritiya Charana', html)
        self.assertIn('add-mandala-modal', html)

if __name__ == '__main__':
    unittest.main()
