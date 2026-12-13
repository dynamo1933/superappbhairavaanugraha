from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime
from sqlalchemy.orm import synonym

db = SQLAlchemy()

CHARANA_SEQUENCE = [
    'purva', 'pratham', 'rudraksha_8', 'rudraksha_11', 'dutiya', 'rudraksha_14', 'tritiya'
]

CHARANA_LABELS = {
    'purva': 'Purva Charan',
    'pratham': 'Pratham Charana Diksha',
    'rudraksha_8': '8 Mukhi Rudraksha Diksha',
    'rudraksha_11': '11 Mukhi Rudraksha Diksha',
    'dutiya': 'Dutiya Charana',
    'rudraksha_14': '14 Mukhi Rudraksha Diksha',
    'tritiya': 'Tritiya Charana',
}

ASHTAMI_VOW_CHOICE = (
    'Aṣṭamī Sādhana',
    'Aṣṭamī Sādhana (Sacred observance on Krishna Paksha Aṣṭamī)',
)

CHARANA_VOW_CHOICE_MAP = {
    'purva': ('Purva Charaṇa', 'Purva Charaṇa (Foundational Purva Charana Mandala)'),
    'pratham': ('Prathama Charaṇa', 'Prathama Charaṇa (First foundational cycle of Sādhana)'),
    'rudraksha_8': ('Rudrākṣa Anugraha Sādhana', '8 Mukhi Rudraksha Diksha · Rudrākṣa Anugraha Sādhana'),
    'rudraksha_11': ('Rudrākṣa Anugraha Sādhana', '11 Mukhi Rudraksha Diksha · Rudrākṣa Anugraha Sādhana'),
    'dutiya': ('Dvitīya Charaṇa', 'Dvitīya Charaṇa (Second deepening cycle of discipline and devotion)'),
    'rudraksha_14': ('Rudrākṣa Anugraha Sādhana', '14 Mukhi Rudraksha Diksha · Rudrākṣa Anugraha Sādhana'),
    'tritiya': ('Tṛtīya Charaṇa', 'Tṛtīya Charaṇa (Third, the offering of self in full surrender)'),
}

STAGE_ID_TO_CHARANA_MANDALA = {
    1: ('purva', 1), 2: ('purva', 2), 3: ('purva', 3),
    7: ('pratham', 1), 72: ('pratham', 2), 73: ('pratham', 3),
    4: ('rudraksha_8', 1), 42: ('rudraksha_8', 2), 43: ('rudraksha_8', 3),
    5: ('rudraksha_11', 1), 52: ('rudraksha_11', 2), 53: ('rudraksha_11', 3),
    8: ('dutiya', 1), 82: ('dutiya', 2), 83: ('dutiya', 3),
    6: ('rudraksha_14', 1), 62: ('rudraksha_14', 2), 63: ('rudraksha_14', 3),
    9: ('tritiya', 1), 92: ('tritiya', 2), 93: ('tritiya', 3),
}

LEGACY_CHARANA_MANDALA_COLUMNS = {
    ('purva', 1): ('mandala_1_access', 'mandala_1_started_at', 'mandala_1_completed_at'),
    ('purva', 2): ('mandala_2_access', 'mandala_2_started_at', 'mandala_2_completed_at'),
    ('purva', 3): ('mandala_3_access', 'mandala_3_started_at', 'mandala_3_completed_at'),
    ('pratham', 1): ('pratham_charana_diksha_access', 'pratham_charana_diksha_started_at', 'pratham_charana_diksha_completed_at'),
    ('rudraksha_8', 1): ('rudraksha_8_mukhi_access', 'rudraksha_8_mukhi_started_at', 'rudraksha_8_mukhi_completed_at'),
    ('rudraksha_11', 1): ('rudraksha_11_mukhi_access', 'rudraksha_11_mukhi_started_at', 'rudraksha_11_mukhi_completed_at'),
    ('dutiya', 1): ('dutiya_charana_access', 'dutiya_charana_started_at', 'dutiya_charana_completed_at'),
    ('rudraksha_14', 1): ('rudraksha_14_mukhi_access', 'rudraksha_14_mukhi_started_at', 'rudraksha_14_mukhi_completed_at'),
    ('tritiya', 1): ('tritiya_charana_access', 'tritiya_charana_started_at', 'tritiya_charana_completed_at'),
}


def grant_mandala_access_and_start(user, charana, mandala_number, now=None, created_by=None):
    """Unlock a specific Charana Mandala for a user and start its 48-day attempt timer if not already started."""
    now = now or datetime.utcnow()
    charana = (charana or 'purva').lower().strip()
    mandala_number = int(mandala_number or 1)

    cols = LEGACY_CHARANA_MANDALA_COLUMNS.get((charana, mandala_number))
    if cols:
        acc_col, start_col, _ = cols
        setattr(user, acc_col, True)
        if not getattr(user, start_col, None):
            setattr(user, start_col, now)

    custom_m = UserCustomMandala.query.filter_by(
        user_id=user.id, charana=charana, mandala_number=mandala_number
    ).first()
    if custom_m:
        custom_m.is_accessible = True
        if not custom_m.started_at:
            custom_m.started_at = now

    existing_att = MandalaAttempt.query.filter_by(
        user_id=user.id, charana=charana, mandala_number=mandala_number
    ).order_by(MandalaAttempt.attempt_number.desc(), MandalaAttempt.id.desc()).first()
    if not existing_att:
        start_val = getattr(user, cols[1], None) if cols else (custom_m.started_at if custom_m else now)
        db.session.add(MandalaAttempt(
            user_id=user.id,
            charana=charana,
            mandala_number=mandala_number,
            attempt_number=1,
            status='in_progress',
            started_at=start_val or now,
        ))
    user.clear_journey_cache()


def _mark_mandala_completed_by_bypass(user, charana, m_info, now, cache):
    """Mark one Mandala completed during Admin bypass so no parallel active line remains."""
    m_num = m_info['mandala_number']
    cols = LEGACY_CHARANA_MANDALA_COLUMNS.get((charana, m_num))
    if cols:
        acc_col, start_col, comp_col = cols
        setattr(user, acc_col, True)
        if not getattr(user, start_col, None):
            setattr(user, start_col, m_info.get('started_at') or now)
        if not getattr(user, comp_col, None):
            setattr(user, comp_col, now)

    for c_row in cache['custom_by_charana'].get(charana, []):
        if c_row.mandala_number == m_num:
            c_row.is_accessible = True
            if not c_row.started_at:
                c_row.started_at = now
            if not c_row.is_completed:
                c_row.is_completed = True
                c_row.completed_at = now

    m_attempts = cache['attempts_by_charana_num'].get((charana, m_num), [])
    has_completed = any(a.status == 'completed' for a in m_attempts)
    in_prog = [a for a in m_attempts if a.status == 'in_progress']
    if in_prog:
        for att in in_prog:
            att.status = 'completed'
            att.ended_at = att.ended_at or now
            if not att.experience_text:
                att.experience_text = 'Completed via Administrator progression bypass.'
        has_completed = True
    if not has_completed:
        next_num = (m_attempts[-1].attempt_number + 1) if m_attempts else 1
        db.session.add(MandalaAttempt(
            user_id=user.id,
            charana=charana,
            mandala_number=m_num,
            attempt_number=next_num,
            status='completed',
            started_at=m_info.get('started_at') or now,
            ended_at=now,
            experience_text='Completed via Administrator progression bypass.',
        ))

    for vow in cache['vows']:
        v_c = (vow.charana or 'purva').lower().strip()
        if v_c == charana and vow.mandala_number == m_num and vow.status == 'active':
            vow.status = 'completed'


def complete_preceding_progress(user, target_charana, target_mandala_number=1, now=None, admin_id=None):
    """
    When Admin grants/bypasses access to a later Charana or Mandala, automatically mark all
    preceding Mandalas and Charanas as completed/approved to prevent parallel active timelines.
    """
    now = now or datetime.utcnow()
    target_c = (target_charana or 'purva').lower().strip()
    target_m = int(target_mandala_number or 1)
    if target_c not in CHARANA_SEQUENCE:
        return

    cache = user.preload_journey_data()
    target_idx = CHARANA_SEQUENCE.index(target_c)
    completed_stage_ids = set()

    # 1. Mark all earlier Charanas & their Mandalas completed + approved
    for c_key in CHARANA_SEQUENCE[:target_idx]:
        mandalas = user.get_charana_mandalas(c_key)
        for m_info in mandalas:
            _mark_mandala_completed_by_bypass(user, c_key, m_info, now, cache)
            if m_info.get('stage_id'):
                completed_stage_ids.add(m_info['stage_id'])

        if c_key not in cache['approved_charanas']:
            latest_sub = cache['latest_sub_by_charana'].get(c_key)
            if latest_sub and latest_sub.status == 'pending':
                latest_sub.status = 'approved'
                latest_sub.reviewed_at = now
                latest_sub.reviewed_by = admin_id
                if not latest_sub.guruji_decision_notes:
                    latest_sub.guruji_decision_notes = 'Preceding Charana marked completed via Admin bypass.'
            else:
                db.session.add(CharanaSubmission(
                    user_id=user.id,
                    charana=c_key,
                    completed_mandalas_count=len(mandalas),
                    journey_summary='Preceding Charana completed via Administrator progression bypass.',
                    experiences='Progressed directly by Administrator.',
                    transformation_notes='Approved automatically on Admin bypass to keep a single active path.',
                    status='approved',
                    submitted_at=now,
                    reviewed_at=now,
                    reviewed_by=admin_id,
                    guruji_decision_notes='Preceding Charana marked completed via Admin bypass.',
                ))

    # 2. Mark earlier Mandalas within target_c completed
    target_mandalas = user.get_charana_mandalas(target_c)
    for m_info in target_mandalas:
        if m_info['mandala_number'] < target_m:
            _mark_mandala_completed_by_bypass(user, target_c, m_info, now, cache)
            if m_info.get('stage_id'):
                completed_stage_ids.add(m_info['stage_id'])

    # 3. Resolve any stale pending stage requests for those completed stages
    if completed_stage_ids:
        pending_reqs = StageAccessRequest.query.filter_by(user_id=user.id, status='pending').all()
        for req in pending_reqs:
            if req.stage_number in completed_stage_ids:
                req.status = 'approved'
                req.reviewed_at = now
                req.reviewed_by = admin_id

    user.clear_journey_cache()


def unlock_next_mandala_sequentially(user, charana, completed_mandala_num, now=None, created_by=None):
    """Upon completing Mandala N, unlock and start ONLY Mandala N+1 in the same Charana."""
    now = now or datetime.utcnow()
    charana = (charana or 'purva').lower().strip()
    user.clear_journey_cache()
    mandalas = user.get_charana_mandalas(charana)
    next_m = next((m for m in mandalas if m['mandala_number'] > completed_mandala_num), None)
    if not next_m:
        return None
    next_num = next_m['mandala_number']
    grant_mandala_access_and_start(user, charana, next_num, now=now, created_by=created_by)
    return next_num


def _parse_dt(val):
    """Parse datetime or ISO/SQLite timestamp string into naive UTC datetime."""
    if not val:
        return None
    if isinstance(val, str):
        for p in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
            try:
                val = datetime.strptime(val, p)
                break
            except Exception:
                pass
        if isinstance(val, str):
            return None
    if hasattr(val, 'tzinfo') and val.tzinfo:
        val = val.replace(tzinfo=None)
    return val


def _compute_elapsed_days(start, comp=None, now=None):
    """Calculate elapsed days between start and completion (or now)."""
    s_dt = _parse_dt(start)
    if not s_dt:
        return 0
    ref_dt = _parse_dt(comp) or _parse_dt(now) or datetime.utcnow()
    return max(0, (ref_dt - s_dt).days)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=True)
    address = db.Column(db.Text, nullable=True)
    role = db.Column(db.String(20), default='user')  # 'admin' or 'user'
    is_approved = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_active = db.Column(db.DateTime, nullable=True)  # Last activity timestamp
    approved_at = db.Column(db.DateTime, nullable=True)
    approved_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    
    # Additional fields for spiritual practice
    practice_level = db.Column(db.String(50), nullable=True)  # Beginner, Intermediate, Advanced
    purpose = db.Column(db.Text, nullable=False)  # Purpose for starting sadhana
    
    # Profile picture
    profile_picture = db.Column(db.String(255), nullable=True)  # Path to profile picture
    
    # New registration fields
    date_of_birth = db.Column(db.Date, nullable=True)
    gender = db.Column(db.String(20), nullable=False, default='Other')
    country_code = db.Column(db.String(10), nullable=True, default='+91')
    city = db.Column(db.String(100), nullable=True)
    state = db.Column(db.String(100), nullable=True)
    country = db.Column(db.String(100), nullable=True, default='India')
    location = db.Column(db.String(255), nullable=True)  # Combined location: City, State, Country
    preferred_language = db.Column(db.String(50), nullable=True)
    referral_source = db.Column(db.String(100), nullable=True)
    
    # Mandala access permissions
    mandala_1_access = db.Column(db.Boolean, default=True)  # All users get access to Mandala 1
    mandala_2_access = db.Column(db.Boolean, default=False)  # Admin must approve
    mandala_3_access = db.Column(db.Boolean, default=False)  # Admin must approve

    # Rudraksha access permissions
    rudraksha_8_mukhi_access = db.Column(db.Boolean, default=False)  # Admin must approve
    rudraksha_11_mukhi_access = db.Column(db.Boolean, default=False)  # Admin must approve
    rudraksha_14_mukhi_access = db.Column(db.Boolean, default=False)  # Admin must approve
    
    # Pratham Charana Diksha (Stage 7) - Introduction to Rudraksha Diksha
    pratham_charana_diksha_access = db.Column(db.Boolean, default=False)  # Admin must approve
    
    # Dutiya Charana (Stage 8) - Second Phase
    dutiya_charana_access = db.Column(db.Boolean, default=False)  # Admin must approve
    
    # Tritiya Charana (Stage 9) - Third Phase
    tritiya_charana_access = db.Column(db.Boolean, default=False)  # Admin must approve

    # Devi Mandala access permissions (for Devi Padathi - Kamakhya Sadhana)
    devi_mandala_1_access = db.Column(db.Boolean, default=True)  # All approved users get access
    devi_mandala_2_access = db.Column(db.Boolean, default=False)  # Admin must approve
    devi_mandala_3_access = db.Column(db.Boolean, default=False)  # Admin must approve

    # Stage completion dates
    mandala_1_completed_at = db.Column(db.DateTime, nullable=True)
    mandala_2_completed_at = db.Column(db.DateTime, nullable=True)
    mandala_3_completed_at = db.Column(db.DateTime, nullable=True)
    rudraksha_8_mukhi_completed_at = db.Column(db.DateTime, nullable=True)
    rudraksha_11_mukhi_completed_at = db.Column(db.DateTime, nullable=True)
    rudraksha_14_mukhi_completed_at = db.Column(db.DateTime, nullable=True)
    pratham_charana_diksha_completed_at = db.Column(db.DateTime, nullable=True)
    dutiya_charana_completed_at = db.Column(db.DateTime, nullable=True)
    tritiya_charana_completed_at = db.Column(db.DateTime, nullable=True)

    # Stage start dates (for duration calculation)
    mandala_1_started_at = db.Column(db.DateTime, nullable=True)
    mandala_2_started_at = db.Column(db.DateTime, nullable=True)
    mandala_3_started_at = db.Column(db.DateTime, nullable=True)
    rudraksha_8_mukhi_started_at = db.Column(db.DateTime, nullable=True)
    rudraksha_11_mukhi_started_at = db.Column(db.DateTime, nullable=True)
    rudraksha_14_mukhi_started_at = db.Column(db.DateTime, nullable=True)
    pratham_charana_diksha_started_at = db.Column(db.DateTime, nullable=True)
    dutiya_charana_started_at = db.Column(db.DateTime, nullable=True)
    tritiya_charana_started_at = db.Column(db.DateTime, nullable=True)
    approval_notes = db.Column(db.Text, nullable=True)
    
    def set_password(self, password):
        self.password_hash = generate_password_hash(password)
    
    def check_password(self, password):
        return check_password_hash(self.password_hash, password)
    
    def is_admin(self):
        return self.role == 'admin'
    
    def can_login(self):
        return self.is_active and (self.is_admin() or self.is_approved)
    
    def has_mandala_access(self, stage_number):
        """Check if user has access to a specific stage (consistent with 7-Charana sequential state)."""
        if self.is_admin():
            return True
        if stage_number and stage_number > 1000:
            cm = UserCustomMandala.query.get(stage_number - 1000)
            if not cm or cm.user_id != self.id:
                return False
            mandalas = self.get_charana_mandalas(cm.charana)
            item = next((m for m in mandalas if m['stage_id'] == stage_number), None)
            return bool(item and item.get('is_accessible'))
        pair = STAGE_ID_TO_CHARANA_MANDALA.get(stage_number)
        if pair:
            charana, m_num = pair
            mandalas = self.get_charana_mandalas(charana)
            item = next((m for m in mandalas if m['mandala_number'] == m_num), None)
            return bool(item and item.get('is_accessible'))
        return False

    def has_devi_mandala_access(self, mandala_number):
        """Check if user has access to a Devi mandala"""
        if self.is_admin():
            return True
        if mandala_number == 1:
            return bool(self.devi_mandala_1_access)
        elif mandala_number == 2:
            return bool(self.devi_mandala_2_access)
        elif mandala_number == 3:
            return bool(self.devi_mandala_3_access)
        return False

    def get_current_stage(self):
        """Get the current stage the user is on (1-6)"""
        stages = [1, 2, 3, 4, 5, 6]
        for stage in stages:
            if not self.has_mandala_access(stage):
                return stage - 1 if stage > 1 else 1
        return 6  # All stages completed

    def get_next_required_stage(self):
        """Get the next stage that needs to be completed"""
        current = self.get_current_stage()
        if current < 6:
            return current + 1
        return None  # All stages completed

    def is_stage_completed(self, stage_number):
        """Check if a specific stage is completed"""
        completion_dates = {
            1: self.mandala_1_completed_at,
            2: self.mandala_2_completed_at,
            3: self.mandala_3_completed_at,
            4: self.rudraksha_8_mukhi_completed_at,
            5: self.rudraksha_11_mukhi_completed_at,
            6: self.rudraksha_14_mukhi_completed_at,
            7: self.pratham_charana_diksha_completed_at,
            8: self.dutiya_charana_completed_at,
            9: self.tritiya_charana_completed_at
        }
        return completion_dates.get(stage_number) is not None

    def get_stage_duration_days(self, stage_number):
        """Get duration spent on a specific stage in days"""
        start_dates = {
            1: self.mandala_1_started_at,
            2: self.mandala_2_started_at,
            3: self.mandala_3_started_at,
            4: self.rudraksha_8_mukhi_started_at,
            5: self.rudraksha_11_mukhi_started_at,
            6: self.rudraksha_14_mukhi_started_at,
            7: self.pratham_charana_diksha_started_at,
            8: self.dutiya_charana_started_at,
            9: self.tritiya_charana_started_at
        }
        completion_dates = {
            1: self.mandala_1_completed_at,
            2: self.mandala_2_completed_at,
            3: self.mandala_3_completed_at,
            4: self.rudraksha_8_mukhi_completed_at,
            5: self.rudraksha_11_mukhi_completed_at,
            6: self.rudraksha_14_mukhi_completed_at,
            7: self.pratham_charana_diksha_completed_at,
            8: self.dutiya_charana_completed_at,
            9: self.tritiya_charana_completed_at
        }

        start_date = start_dates.get(stage_number)
        completion_date = completion_dates.get(stage_number)

        try:
            if isinstance(start_date, str):
                for p in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
                    try:
                        start_date = datetime.strptime(start_date, p)
                        break
                    except Exception:
                        pass
            if isinstance(completion_date, str):
                for p in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
                    try:
                        completion_date = datetime.strptime(completion_date, p)
                        break
                    except Exception:
                        pass

            if hasattr(start_date, 'tzinfo') and start_date and start_date.tzinfo:
                start_date = start_date.replace(tzinfo=None)
            if hasattr(completion_date, 'tzinfo') and completion_date and completion_date.tzinfo:
                completion_date = completion_date.replace(tzinfo=None)

            if start_date and completion_date:
                return max(0, (completion_date - start_date).days)
            elif start_date and not completion_date:
                # Stage started but not completed
                return max(0, (datetime.utcnow() - start_date).days)
        except Exception:
            return 0
        return 0

    def complete_stage(self, stage_number):
        """Mark a stage as completed and set completion date"""
        from datetime import datetime

        completion_dates = {
            1: 'mandala_1_completed_at',
            2: 'mandala_2_completed_at',
            3: 'mandala_3_completed_at',
            4: 'rudraksha_8_mukhi_completed_at',
            5: 'rudraksha_11_mukhi_completed_at',
            6: 'rudraksha_14_mukhi_completed_at',
            7: 'pratham_charana_diksha_completed_at',
            8: 'dutiya_charana_completed_at',
            9: 'tritiya_charana_completed_at'
        }

        field_name = completion_dates.get(stage_number)
        if field_name:
            setattr(self, field_name, datetime.utcnow())
        self.clear_journey_cache()

    def start_stage(self, stage_number):
        """Mark a stage as started and set start date"""
        from datetime import datetime

        start_dates = {
            1: 'mandala_1_started_at',
            2: 'mandala_2_started_at',
            3: 'mandala_3_started_at',
            4: 'rudraksha_8_mukhi_started_at',
            5: 'rudraksha_11_mukhi_started_at',
            6: 'rudraksha_14_mukhi_started_at',
            7: 'pratham_charana_diksha_started_at',
            8: 'dutiya_charana_started_at',
            9: 'tritiya_charana_started_at'
        }

        field_name = start_dates.get(stage_number)
        if field_name:
            setattr(self, field_name, datetime.utcnow())
        self.clear_journey_cache()

    def get_stage_info(self, stage_number):
        """Get comprehensive info about a stage"""
        stage_names = {
            1: 'Mandala 1',
            2: 'Mandala 2',
            3: 'Mandala 3',
            4: 'Rudraksha 8 Mukhi',
            5: 'Rudraksha 11 Mukhi',
            6: 'Rudraksha 14 Mukhi',
            7: 'Pratham Charana Diksha',
            8: 'Dutiya Charana',
            9: 'Tritiya Charana'
        }

        # Get completion and start dates based on stage number
        completion_dates = {
            1: self.mandala_1_completed_at,
            2: self.mandala_2_completed_at,
            3: self.mandala_3_completed_at,
            4: self.rudraksha_8_mukhi_completed_at,
            5: self.rudraksha_11_mukhi_completed_at,
            6: self.rudraksha_14_mukhi_completed_at,
            7: self.pratham_charana_diksha_completed_at,
            8: self.dutiya_charana_completed_at,
            9: self.tritiya_charana_completed_at
        }

        start_dates = {
            1: self.mandala_1_started_at,
            2: self.mandala_2_started_at,
            3: self.mandala_3_started_at,
            4: self.rudraksha_8_mukhi_started_at,
            5: self.rudraksha_11_mukhi_started_at,
            6: self.rudraksha_14_mukhi_started_at,
            7: self.pratham_charana_diksha_started_at,
            8: self.dutiya_charana_started_at,
            9: self.tritiya_charana_started_at
        }

        return {
            'stage_number': stage_number,
            'stage_name': stage_names.get(stage_number, 'Unknown'),
            'has_access': self.has_mandala_access(stage_number),
            'is_completed': self.is_stage_completed(stage_number),
            'completion_date': completion_dates.get(stage_number),
            'start_date': start_dates.get(stage_number),
            'duration_days': self.get_stage_duration_days(stage_number)
        }
    
    # =========================================================================
    # CHARANA & DYNAMIC MANDALA PROGRESSION SYSTEM (48-Day Discipline Rule)
    # =========================================================================
    def clear_journey_cache(self):
        """Clear any preloaded per-request journey cache on this User instance."""
        if hasattr(self, '_preloaded_journey'):
            self._preloaded_journey = None

    def preload_journey_data(self):
        """Load all Charana journey tables for this user in 4 queries instead of 40+."""
        if not self.id:
            self._preloaded_journey = {
                'custom_by_charana': {},
                'attempts': [],
                'attempts_by_charana_num': {},
                'vows': [],
                'vows_by_charana_num': {},
                'submissions': [],
                'latest_sub_by_charana': {},
                'approved_charanas': set(),
            }
            return self._preloaded_journey

        custom_by_charana = {}
        try:
            customs = UserCustomMandala.query.filter_by(user_id=self.id).order_by(
                UserCustomMandala.mandala_number.asc()
            ).all()
            for c in customs:
                c_key = (c.charana or 'purva').lower().strip()
                custom_by_charana.setdefault(c_key, []).append(c)
        except Exception:
            custom_by_charana = {}

        attempts = []
        attempts_by_charana_num = {}
        try:
            attempts = MandalaAttempt.query.filter_by(user_id=self.id).order_by(
                MandalaAttempt.attempt_number.asc(), MandalaAttempt.id.asc()
            ).all()
            for att in attempts:
                c_key = (att.charana or 'purva').lower().strip()
                attempts_by_charana_num.setdefault((c_key, att.mandala_number), []).append(att)
        except Exception:
            attempts = []
            attempts_by_charana_num = {}

        vows = []
        vows_by_charana_num = {}
        try:
            vows = MandalaSadhanaRegistration.query.filter_by(user_id=self.id).order_by(
                MandalaSadhanaRegistration.id.desc()
            ).all()
            for v in vows:
                c_key = (v.charana or 'purva').lower().strip()
                if v.mandala_number is not None and (c_key, v.mandala_number) not in vows_by_charana_num:
                    vows_by_charana_num[(c_key, v.mandala_number)] = v
        except Exception:
            vows = []
            vows_by_charana_num = {}

        submissions = []
        latest_sub_by_charana = {}
        approved_charanas = set()
        try:
            submissions = CharanaSubmission.query.filter_by(user_id=self.id).order_by(
                CharanaSubmission.id.desc()
            ).all()
            for s in submissions:
                c_key = (s.charana or 'purva').lower().strip()
                if c_key not in latest_sub_by_charana:
                    latest_sub_by_charana[c_key] = s
                if s.status == 'approved':
                    approved_charanas.add(c_key)
        except Exception:
            submissions = []
            latest_sub_by_charana = {}
            approved_charanas = set()

        self._preloaded_journey = {
            'custom_by_charana': custom_by_charana,
            'attempts': attempts,
            'attempts_by_charana_num': attempts_by_charana_num,
            'vows': vows,
            'vows_by_charana_num': vows_by_charana_num,
            'submissions': submissions,
            'latest_sub_by_charana': latest_sub_by_charana,
            'approved_charanas': approved_charanas,
        }
        return self._preloaded_journey

    def get_charana_mandalas(self, charana):
        """
        Returns all mandalas for a given charana ('purva', 'pratham', 'dutiya', 'tritiya').
        Guarantees minimum 3 mandalas (Mandala 1, 2, 3) + any extra custom mandalas added by Admin.
        Calculates days_elapsed and days_remaining based on the 48-day discipline rule.
        """
        now = datetime.utcnow()
        charana = (charana or 'purva').lower().strip()

        # Base 3 Mandalas definition per Charana
        base_configs = {
            'purva': [
                {
                    'mandala_number': 1,
                    'stage_id': 1,
                    'title': 'Mandala 1 · Inception & Dawn',
                    'duration_days': 48,
                    'essence': 'Asana Siddhi & Prana Stillness',
                    'image': '/static/images/stage_headers/mandala_1_header.jpg',
                    'is_accessible': self.is_admin() or (not self.id) or (bool(self.is_approved) and bool(self.mandala_1_access)),
                    'is_completed': self.is_stage_completed(1),
                    'started_at': self.mandala_1_started_at or self.created_at,
                    'completed_at': self.mandala_1_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 2,
                    'title': 'Mandala 2 · Divine Deepening',
                    'duration_days': 48,
                    'essence': 'Internal Purification & Spanda',
                    'image': '/static/images/stage_headers/mandala_2_header.jpg',
                    'is_accessible': self.is_admin() or bool(self.mandala_2_access),
                    'is_completed': self.is_stage_completed(2),
                    'started_at': self.mandala_2_started_at,
                    'completed_at': self.mandala_2_completed_at
                },
                {
                    'mandala_number': 3,
                    'stage_id': 3,
                    'title': 'Mandala 3 · Purva Charan Completion',
                    'duration_days': 48,
                    'essence': 'Foundational Mastery & Grounding',
                    'image': '/static/images/stage_headers/mandala_3_header.jpg',
                    'is_accessible': self.is_admin() or bool(self.mandala_3_access),
                    'is_completed': self.is_stage_completed(3),
                    'started_at': self.mandala_3_started_at,
                    'completed_at': self.mandala_3_completed_at
                }
            ],
            'pratham': [
                {
                    'mandala_number': 1,
                    'stage_id': 7,
                    'title': 'Mandala 1 · Pratham Charana Inception',
                    'duration_days': 48,
                    'essence': 'Guru Sankalpa & Lineage Transmission',
                    'image': '/static/images/pratam_charana_header.jpg',
                    'is_accessible': self.is_admin() or bool(self.pratham_charana_diksha_access),
                    'is_completed': self.is_stage_completed(7),
                    'started_at': self.pratham_charana_diksha_started_at,
                    'completed_at': self.pratham_charana_diksha_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 72,
                    'title': 'Mandala 2 · Pratham Charana Deepening',
                    'duration_days': 48,
                    'essence': 'Anusthana Sthirata & Mantra Absorption',
                    'image': '/static/images/pratam_charana_header.jpg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 73,
                    'title': 'Mandala 3 · Pratham Charana Purnata',
                    'duration_days': 48,
                    'essence': 'Lineage Siddhi & Foundational Diksha Completion',
                    'image': '/static/images/pratam_charana_header.jpg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ],
            'rudraksha_8': [
                {
                    'mandala_number': 1,
                    'stage_id': 4,
                    'title': 'Mandala 1 · 8 Mukhi Ashta Murti Invocation',
                    'duration_days': 48,
                    'essence': 'Obstacle Dissolution & Grounding',
                    'image': '/static/images/8 Mukhi _ Achtgesicht Rudraksha Nepal 20-22 mm.jpeg',
                    'is_accessible': self.is_admin() or bool(self.rudraksha_8_mukhi_access),
                    'is_completed': self.is_stage_completed(4),
                    'started_at': self.rudraksha_8_mukhi_started_at,
                    'completed_at': self.rudraksha_8_mukhi_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 42,
                    'title': 'Mandala 2 · 8 Mukhi Tapasya Deepening',
                    'duration_days': 48,
                    'essence': 'Pranic Stability & Vighna Nashana',
                    'image': '/static/images/8 Mukhi _ Achtgesicht Rudraksha Nepal 20-22 mm.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 43,
                    'title': 'Mandala 3 · 8 Mukhi Bhairava Grounding',
                    'duration_days': 48,
                    'essence': 'Kala Bhairava Protective Seal',
                    'image': '/static/images/8 Mukhi _ Achtgesicht Rudraksha Nepal 20-22 mm.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ],
            'rudraksha_11': [
                {
                    'mandala_number': 1,
                    'stage_id': 5,
                    'title': 'Mandala 1 · 11 Mukhi Ekadasha Rudra Awakening',
                    'duration_days': 48,
                    'essence': 'Fearlessness & Psychic Protection',
                    'image': '/static/images/rudraksha/rudrakha_11_mukhi.jpeg',
                    'is_accessible': self.is_admin() or bool(self.rudraksha_11_mukhi_access),
                    'is_completed': self.is_stage_completed(5),
                    'started_at': self.rudraksha_11_mukhi_started_at,
                    'completed_at': self.rudraksha_11_mukhi_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 52,
                    'title': 'Mandala 2 · 11 Mukhi Prana Fortification',
                    'duration_days': 48,
                    'essence': 'Ten Directional Shield & Subtle Channel Alignment',
                    'image': '/static/images/rudraksha/rudrakha_11_mukhi.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 53,
                    'title': 'Mandala 3 · 11 Mukhi Supreme Psychic Protection',
                    'duration_days': 48,
                    'essence': 'Indestructible Armor of Consciousness',
                    'image': '/static/images/rudraksha/rudrakha_11_mukhi.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ],
            'dutiya': [
                {
                    'mandala_number': 1,
                    'stage_id': 8,
                    'title': 'Mandala 1 · Dutiya Charana Deep Antar-Sadhana',
                    'duration_days': 48,
                    'essence': 'Inner Mouna & Cave of the Heart',
                    'image': '/static/images/bhairava_black.jpg',
                    'is_accessible': self.is_admin() or bool(self.dutiya_charana_access),
                    'is_completed': self.is_stage_completed(8),
                    'started_at': self.dutiya_charana_started_at,
                    'completed_at': self.dutiya_charana_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 82,
                    'title': 'Mandala 2 · Dutiya Charana Mouna & Stillness',
                    'duration_days': 48,
                    'essence': 'Dissolution of Vaikhari & Awakening of Madhyama',
                    'image': '/static/images/bhairava_black.jpg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 83,
                    'title': 'Mandala 3 · Dutiya Charana Spanda Realization',
                    'duration_days': 48,
                    'essence': 'Pashyanti Vision & Divine Heart Space',
                    'image': '/static/images/bhairava_black.jpg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ],
            'rudraksha_14': [
                {
                    'mandala_number': 1,
                    'stage_id': 6,
                    'title': 'Mandala 1 · 14 Mukhi Deva Mani Gateway',
                    'duration_days': 48,
                    'essence': 'Ajna Awakening & Direct Lineage Eye',
                    'image': '/static/images/rudraksha/rudarakha_14_muki.jpeg',
                    'is_accessible': self.is_admin() or bool(self.rudraksha_14_mukhi_access),
                    'is_completed': self.is_stage_completed(6),
                    'started_at': self.rudraksha_14_mukhi_started_at,
                    'completed_at': self.rudraksha_14_mukhi_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 62,
                    'title': 'Mandala 2 · 14 Mukhi Third Eye Illumination',
                    'duration_days': 48,
                    'essence': 'Subtle Drishti & Awakening of the Inner Eye',
                    'image': '/static/images/rudraksha/rudarakha_14_muki.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 63,
                    'title': 'Mandala 3 · 14 Mukhi Ajna Siddhi & Intuition',
                    'duration_days': 48,
                    'essence': 'Unclouded Witness Consciousness',
                    'image': '/static/images/rudraksha/rudarakha_14_muki.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ],
            'tritiya': [
                {
                    'mandala_number': 1,
                    'stage_id': 9,
                    'title': 'Mandala 1 · Tritiya Charana Sahaja Samadhi',
                    'duration_days': 48,
                    'essence': 'Spontaneous Natural Awakening & Supreme Union',
                    'image': '/static/images/bhairava_eight_hands.jpeg',
                    'is_accessible': self.is_admin() or bool(self.tritiya_charana_access),
                    'is_completed': self.is_stage_completed(9),
                    'started_at': self.tritiya_charana_started_at,
                    'completed_at': self.tritiya_charana_completed_at
                },
                {
                    'mandala_number': 2,
                    'stage_id': 92,
                    'title': 'Mandala 2 · Tritiya Charana Non-Dual Drishti',
                    'duration_days': 48,
                    'essence': 'Perception of Living Cosmic Vibration',
                    'image': '/static/images/bhairava_eight_hands.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                },
                {
                    'mandala_number': 3,
                    'stage_id': 93,
                    'title': 'Mandala 3 · Tritiya Charana Sarvam Bhairava Swaroopam',
                    'duration_days': 48,
                    'essence': 'Supreme Realization of Infinite Light & Mahasamadhi',
                    'image': '/static/images/bhairava_eight_hands.jpeg',
                    'is_accessible': self.is_admin(),
                    'is_completed': False,
                    'started_at': None,
                    'completed_at': None
                }
            ]
        }

        mandalas = [dict(m) for m in base_configs.get(charana, base_configs['purva'])]
        cache = getattr(self, '_preloaded_journey', None)

        # Load extra custom mandalas added by Admin for this user and charana
        if self.id:
            try:
                if cache is not None:
                    custom_items = cache['custom_by_charana'].get(charana, [])
                else:
                    custom_items = UserCustomMandala.query.filter_by(user_id=self.id, charana=charana).order_by(UserCustomMandala.mandala_number.asc()).all()
                existing_numbers = {m['mandala_number'] for m in mandalas}
                for c in custom_items:
                    c_dict = {
                        'custom_id': c.id,
                        'mandala_number': c.mandala_number,
                        'stage_id': c.id + 1000,  # distinct identifier for custom stages
                        'title': c.title,
                        'duration_days': c.duration_days or 48,
                        'essence': c.essence or 'Special Anusthana & Spiritual Deepening',
                        'image': c.image_url or '/static/images/logo.jpeg',
                        'is_accessible': self.is_admin() or bool(c.is_accessible),
                        'is_completed': bool(c.is_completed),
                        'started_at': c.started_at,
                        'completed_at': c.completed_at,
                        'is_custom': True
                    }
                    if c.mandala_number in existing_numbers:
                        # Update base with custom attributes if overridden
                        for idx, m in enumerate(mandalas):
                            if m['mandala_number'] == c.mandala_number:
                                mandalas[idx].update(c_dict)
                                break
                    else:
                        mandalas.append(c_dict)
            except Exception:
                pass

        # Sort cleanly by mandala_number
        mandalas.sort(key=lambda x: x['mandala_number'])

        # Hydrate attempt lifecycle & mapped vows when persisted user exists
        attempts_by_num = {}
        vows_by_num = {}
        if self.id:
            if cache is not None:
                for m in mandalas:
                    m_num = m['mandala_number']
                    att_list = cache['attempts_by_charana_num'].get((charana, m_num))
                    if att_list:
                        attempts_by_num[m_num] = att_list
                    vow_item = cache['vows_by_charana_num'].get((charana, m_num))
                    if vow_item is not None:
                        vows_by_num[m_num] = vow_item
            else:
                try:
                    attempts = MandalaAttempt.query.filter_by(
                        user_id=self.id, charana=charana
                    ).order_by(MandalaAttempt.attempt_number.asc(), MandalaAttempt.id.asc()).all()
                    for att in attempts:
                        attempts_by_num.setdefault(att.mandala_number, []).append(att)
                except Exception:
                    attempts_by_num = {}

                try:
                    vows = MandalaSadhanaRegistration.query.filter_by(
                        user_id=self.id, charana=charana
                    ).order_by(MandalaSadhanaRegistration.id.desc()).all()
                    for v in vows:
                        if v.mandala_number is not None and v.mandala_number not in vows_by_num:
                            vows_by_num[v.mandala_number] = v
                except Exception:
                    vows_by_num = {}

        # Calculate 48-day duration, attempt state, vows & countdowns for each mandala
        for m in mandalas:
            m_num = m['mandala_number']
            m_attempts = attempts_by_num.get(m_num, [])
            incomplete_attempts = [a for a in m_attempts if a.status == 'incomplete']
            latest_attempt = m_attempts[-1] if m_attempts else None
            linked_vow = vows_by_num.get(m_num)

            if latest_attempt:
                m['attempt_id'] = latest_attempt.id
                m['attempt_number'] = latest_attempt.attempt_number
                m['attempt_status'] = latest_attempt.status
                m['experience_text'] = latest_attempt.experience_text
                if latest_attempt.status == 'completed':
                    m['is_completed'] = True
                    m['started_at'] = latest_attempt.started_at
                    m['completed_at'] = latest_attempt.ended_at
                elif latest_attempt.status == 'in_progress':
                    m['is_completed'] = False
                    m['started_at'] = latest_attempt.started_at
                    m['completed_at'] = None
                elif latest_attempt.status == 'incomplete':
                    m['is_completed'] = False
                    m['started_at'] = None
                    m['completed_at'] = None
            else:
                m['attempt_id'] = None
                m['attempt_number'] = 1 if m.get('started_at') or m.get('is_completed') else 0
                m['attempt_status'] = 'completed' if m.get('is_completed') else ('in_progress' if m.get('started_at') else 'not_started')
                m['experience_text'] = None

            m['incomplete_attempts_count'] = len(incomplete_attempts)
            m['vow_taken'] = bool(linked_vow and linked_vow.status != 'incomplete')
            m['vow_id'] = linked_vow.id if linked_vow else None
            m['vow_start_date'] = linked_vow.sadhana_start_date.strftime('%Y-%m-%d') if (linked_vow and linked_vow.sadhana_start_date) else None

            m['own_days_elapsed'] = _compute_elapsed_days(m.get('started_at'), m.get('completed_at'), now)

        # Enforce sequential M1 -> M2 -> M3 -> ... progression within the Charana
        charana_unlocked = self.is_charana_unlocked(charana)
        for idx, m in enumerate(mandalas):
            if idx == 0:
                if charana != 'purva' and self.id and charana_unlocked:
                    m['is_accessible'] = True
                if not self.is_admin() and self.id and not charana_unlocked:
                    m['is_accessible'] = False
            else:
                prev_m = mandalas[idx - 1]
                # Completing Mandala N unlocks Mandala N+1 only (unless explicitly granted earlier)
                if prev_m.get('is_completed') or m.get('attempt_id') is not None or m.get('started_at') is not None:
                    m['is_accessible'] = True
                if not self.is_admin() and self.id and not charana_unlocked:
                    m['is_accessible'] = False

        # Compute display progress and request/completion gates for each card
        for idx, m in enumerate(mandalas):
            dur = m.get('duration_days', 48) or 48
            own_elapsed = m.get('own_days_elapsed', 0)

            if m.get('is_accessible') or m.get('is_completed'):
                m['days_elapsed'] = own_elapsed
                m['days_remaining'] = max(0, dur - own_elapsed) if not m.get('is_completed') else 0
                m['prereq_title'] = None
                m['prereq_completed'] = True
                m['prereq_stage_id'] = None
                m['can_request_next'] = True
                m['can_submit_completion'] = (not m.get('is_completed')) and bool(m.get('is_accessible')) and ((own_elapsed >= dur) or self.is_admin())
            else:
                # Locked card: report the preceding Mandala's 48-day progress so the modal & badge stay accurate
                prev_m = mandalas[idx - 1] if idx > 0 else None
                if prev_m:
                    p_dur = prev_m.get('duration_days', 48) or 48
                    p_elapsed = prev_m.get('own_days_elapsed', 0) if (prev_m.get('is_accessible') or prev_m.get('is_completed')) else 0
                    m['days_elapsed'] = p_elapsed
                    m['days_remaining'] = 0 if prev_m.get('is_completed') else max(0, p_dur - p_elapsed)
                    m['prereq_title'] = prev_m.get('title')
                    m['prereq_completed'] = bool(prev_m.get('is_completed'))
                    m['prereq_stage_id'] = prev_m.get('stage_id')
                    m['can_request_next'] = self.is_admin() or bool(
                        (prev_m.get('is_accessible') or prev_m.get('is_completed'))
                        and (prev_m.get('is_completed') or p_elapsed >= p_dur)
                    )
                else:
                    m['days_elapsed'] = 0
                    m['days_remaining'] = dur
                    m['prereq_title'] = None
                    m['prereq_completed'] = False
                    m['prereq_stage_id'] = None
                    m['can_request_next'] = self.is_admin()
                m['can_submit_completion'] = False

        return mandalas

    def are_mandalas_completed(self, charana):
        """Check if at least the minimum 3 mandalas and all assigned mandalas in a charana are completed."""
        charana = (charana or 'purva').lower().strip()
        mandalas = self.get_charana_mandalas(charana)
        if len(mandalas) < 3:
            return False
        return all(m.get('is_completed') for m in mandalas)

    def get_charana_submission(self, charana):
        """Return latest CharanaSubmission for this user and charana, if any."""
        if not self.id:
            return None
        charana = (charana or 'purva').lower().strip()
        cache = getattr(self, '_preloaded_journey', None)
        if cache is not None:
            return cache['latest_sub_by_charana'].get(charana)
        try:
            return CharanaSubmission.query.filter_by(
                user_id=self.id, charana=charana
            ).order_by(CharanaSubmission.id.desc()).first()
        except Exception:
            return None

    def is_charana_approved(self, charana):
        """Check if Guruji/Admin has approved completion of this charana."""
        if not self.id:
            return False
        charana = (charana or 'purva').lower().strip()
        cache = getattr(self, '_preloaded_journey', None)
        if cache is not None:
            return charana in cache['approved_charanas']
        try:
            sub = CharanaSubmission.query.filter_by(
                user_id=self.id, charana=charana, status='approved'
            ).first()
            return sub is not None
        except Exception:
            return False

    def is_charana_completed(self, charana):
        """Charana is marked completed upon Guruji/Admin approval (or admin role)."""
        if self.is_admin():
            return True
        return self.is_charana_approved(charana)

    def is_charana_unlocked(self, charana):
        """
        Exploding Charana Gateways:
        - Purva Charan: Always unlocked post-approval
        - Subsequent Charanas unlock once the preceding Charana is approved by Guruji/Admin,
          OR when Admin explicitly bypasses and grants the Charana's access flag.
        """
        if self.is_admin():
            return True
        charana = (charana or 'purva').lower().strip()
        if charana == 'purva':
            return True
        elif charana == 'pratham':
            return self.is_charana_completed('purva') or bool(self.pratham_charana_diksha_access)
        elif charana == 'rudraksha_8':
            return self.is_charana_completed('pratham') or bool(self.rudraksha_8_mukhi_access)
        elif charana == 'rudraksha_11':
            return self.is_charana_completed('rudraksha_8') or bool(self.rudraksha_11_mukhi_access)
        elif charana == 'dutiya':
            return self.is_charana_completed('rudraksha_11') or bool(self.dutiya_charana_access)
        elif charana == 'rudraksha_14':
            return self.is_charana_completed('dutiya') or bool(self.rudraksha_14_mukhi_access)
        elif charana == 'tritiya':
            return self.is_charana_completed('rudraksha_14') or bool(self.tritiya_charana_access)
        return False

    def get_current_charana(self):
        """Return the user's single active Charana key (the highest unlocked, not-yet-approved Charana)."""
        if self.is_admin():
            return 'tritiya'
        latest_unlocked = 'purva'
        for c_key in CHARANA_SEQUENCE:
            if self.is_charana_unlocked(c_key):
                latest_unlocked = c_key
                if not self.is_charana_approved(c_key):
                    return c_key
        return latest_unlocked

    def can_request_mandala_access(self, charana, mandala_number):
        """
        Enforce the 48-day rule:
        A seeker can request access to the next mandala ONLY after 48 days of being on the current mandala.
        Admin can provide access anytime.
        Returns: (can_request: bool, days_elapsed: int, days_remaining: int, message: str)
        """
        if self.is_admin():
            return True, 48, 0, "Admin privilege: access can be granted anytime."

        charana = (charana or 'purva').lower().strip()
        mandalas = self.get_charana_mandalas(charana)
        target = next((m for m in mandalas if m['mandala_number'] == mandala_number), None)

        if not target:
            return False, 0, 48, "Mandala not found."

        if target['is_accessible']:
            return True, 48, 0, "Stage is already accessible."

        # If it's the very first mandala of a Charana
        if mandala_number == 1:
            if charana == 'purva':
                return True, 48, 0, "Purva Charan Mandala 1 is accessible to all seekers."
            prev_charana_map = {
                'pratham': 'purva',
                'rudraksha_8': 'pratham',
                'rudraksha_11': 'rudraksha_8',
                'dutiya': 'rudraksha_11',
                'rudraksha_14': 'dutiya',
                'tritiya': 'rudraksha_14'
            }
            prev_c = prev_charana_map.get(charana)
            if prev_c and not self.is_charana_completed(prev_c):
                return False, 0, 48, f"You must complete all mandalas in {prev_c.replace('_', ' ').title()} first."
            return True, 48, 0, "Eligible to request initiation."

        # Check the preceding mandala (mandala_number - 1)
        preceding = next((m for m in mandalas if m['mandala_number'] == mandala_number - 1), None)
        if not preceding or not preceding['is_accessible']:
            return False, 0, 48, f"You must unlock and practice on Mandala {mandala_number - 1} first."

        days_elapsed = preceding.get('days_elapsed', 0)
        dur = preceding.get('duration_days', 48) or 48

        if days_elapsed >= dur or preceding.get('is_completed'):
            return True, days_elapsed, 0, f"Sacred 48-day cycle fulfilled ({days_elapsed} days completed). Eligible to request access."
        else:
            days_left = max(0, dur - days_elapsed)
            return False, days_elapsed, days_left, f"A minimum of {dur} days of continuous practice is required before requesting the next mandala. Currently on Day {days_elapsed} of {dur} ({days_left} days remaining)."

    def __repr__(self):
        return f'<User {self.username}>'

class DonationPurpose(db.Model):
    """Model for donation purposes/categories"""
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, default=1)
    
    # Relationships
    creator = db.relationship('User', foreign_keys=[created_by], backref='created_purposes')
    
    def __repr__(self):
        return f'<DonationPurpose {self.name}>'

class OfflineDonation(db.Model):
    """Model for tracking offline donations"""
    id = db.Column(db.Integer, primary_key=True)
    donor_id = db.Column(db.String(50), nullable=True)  # Donor ID from Google Sheets (not unique)
    worksheet = db.Column(db.String(100), nullable=True)  # Worksheet name from Google Sheets
    donor_name = db.Column(db.String(100), nullable=False)
    donor_email = db.Column(db.String(120), nullable=True)
    donor_phone = db.Column(db.String(20), nullable=True)
    amount = db.Column(db.Float, nullable=False)
    currency = db.Column(db.String(3), default='INR')
    purpose_id = db.Column(db.Integer, db.ForeignKey('donation_purpose.id'), nullable=False)
    donation_date = db.Column(db.Date, nullable=False)
    payment_method = db.Column(db.String(50), nullable=False)  # Cash, Bank Transfer, UPI, etc.
    reference_number = db.Column(db.String(100), nullable=True)  # Transaction reference
    notes = db.Column(db.Text, nullable=True)
    is_verified = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    verified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    
    # Relationships
    purpose = db.relationship('DonationPurpose', backref='donations')
    creator = db.relationship('User', foreign_keys=[created_by], backref='created_donations')
    verifier = db.relationship('User', foreign_keys=[verified_by], backref='verified_donations')
    
    def __repr__(self):
        return f'<OfflineDonation {self.donor_name} - {self.amount} {self.currency}>'

class MandalaSadhanaRegistration(db.Model):
    """Model for Mandala Sadhana registrations / vows"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    charana = db.Column(db.String(50), nullable=True, index=True)
    mandala_number = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(20), default='active')  # active, completed, incomplete
    email = db.Column(db.String(120), nullable=False)
    full_name = db.Column(db.String(200), nullable=False)  # Full Name & Geo Location
    mandala_48_commitment = db.Column(db.Boolean, nullable=False)  # 48-day Mandala commitment
    mandala_144_commitment = db.Column(db.String(50), nullable=False)  # 144-day Mandala commitment (Yes/No/Not Yet Ready)
    commitment_text = db.Column(db.Text, nullable=False)  # Sadhana commitment question
    sadhana_start_date = db.Column(db.Date, nullable=False)  # When did Sadhana begin
    sadhana_type = db.Column(db.String(100), nullable=False)  # Type of Sadhana
    send_copy = db.Column(db.Boolean, default=False)  # Send copy of responses
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('mandala_vows', lazy='dynamic'))
    
    def __repr__(self):
        return f'<MandalaSadhanaRegistration {self.full_name} - {self.sadhana_type}>'
    
    def to_dict(self):
        """Convert to dictionary for JSON serialization"""
        return {
            'id': self.id,
            'user_id': self.user_id,
            'charana': self.charana,
            'mandala_number': self.mandala_number,
            'status': self.status or 'active',
            'email': self.email,
            'full_name': self.full_name,
            'mandala_48_commitment': self.mandala_48_commitment,
            'mandala_144_commitment': self.mandala_144_commitment,
            'commitment_text': self.commitment_text,
            'sadhana_start_date': self.sadhana_start_date.strftime('%Y-%m-%d') if self.sadhana_start_date else None,
            'sadhana_type': self.sadhana_type,
            'send_copy': self.send_copy,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M:%S') if self.created_at else None,
            'updated_at': self.updated_at.strftime('%Y-%m-%d %H:%M:%S') if self.updated_at else None
        }

class StageAccessRequest(db.Model):
    """Model for tracking stage access requests from users"""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    stage_number = db.Column(db.Integer, nullable=False)  # Stage 1-6
    status = db.Column(db.String(20), default='pending')  # 'pending', 'approved', 'rejected'
    requested_at = db.Column(db.DateTime, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    notes = db.Column(db.Text, nullable=True)
    
    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref='stage_access_requests')
    reviewer = db.relationship('User', foreign_keys=[reviewed_by], backref='reviewed_requests')
    
    def get_stage_name(self):
        """Get human-readable stage name across all 7 Charanas, Devi Mandalas, and custom cards."""
        devi_names = {
            101: 'Devi Mandala 1 (33 days)',
            102: 'Devi Mandala 2 (33 days)',
            103: 'Devi Mandala 3 (33 days)',
        }
        if self.stage_number in devi_names:
            return devi_names[self.stage_number]
        if self.stage_number and self.stage_number > 1000:
            cm = UserCustomMandala.query.get(self.stage_number - 1000)
            if cm:
                c_label = CHARANA_LABELS.get(cm.charana, (cm.charana or '').replace('_', ' ').title())
                return f"{c_label} · {cm.title}"
        pair = STAGE_ID_TO_CHARANA_MANDALA.get(self.stage_number)
        if pair:
            charana, m_num = pair
            c_label = CHARANA_LABELS.get(charana, charana.replace('_', ' ').title())
            return f"{c_label} · Mandala {m_num}"
        return f'Stage {self.stage_number}'
    
    def __repr__(self):
        return f'<StageAccessRequest {self.user.username} - Stage {self.stage_number} - {self.status}>'

class ChatMessage(db.Model):
    """Model for chat messages between users and admin"""
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    # If recipient is null, it's a broadcast or general message, but for this app:
    # User -> Admin: recipient_id can be null (implies admin) or specific admin ID
    # Admin -> User: recipient_id is the user
    recipient_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    message = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    is_read = db.Column(db.Boolean, default=False)
    is_from_admin = db.Column(db.Boolean, default=False)

    # Synonyms for queries and serialization compatibility
    created_at = synonym('timestamp')
    is_admin_message = synonym('is_from_admin')
    
    # Relationships
    sender = db.relationship('User', foreign_keys=[sender_id], backref='sent_messages')
    recipient = db.relationship('User', foreign_keys=[recipient_id], backref='received_messages')

    def to_dict(self):
        return {
            'id': self.id,
            'sender_id': self.sender_id,
            'recipient_id': self.recipient_id,
            'message': self.message,
            'timestamp': self.timestamp.isoformat(),
            'is_read': self.is_read,
            'is_from_admin': self.is_from_admin,
            'sender_name': self.sender.full_name if self.sender else 'Unknown'
        }

class PasswordResetRequest(db.Model):
    """Model for tracking password reset requests from devotees"""
    __tablename__ = 'password_reset_request'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    status = db.Column(db.String(20), default='pending')  # 'pending', 'resolved', 'dismissed'
    requested_at = db.Column(db.DateTime, default=datetime.utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)
    resolved_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    note = db.Column(db.Text, nullable=True)

    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref='password_reset_requests')
    resolver = db.relationship('User', foreign_keys=[resolved_by], backref='resolved_password_resets')

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'username': self.user.username if self.user else None,
            'full_name': self.user.full_name if self.user else None,
            'email': self.user.email if self.user else None,
            'phone': self.user.phone if self.user else None,
            'status': self.status,
            'requested_at': self.requested_at.strftime('%Y-%m-%d %H:%M:%S') if self.requested_at else None,
            'note': self.note
        }

    def __repr__(self):
        return f'<PasswordResetRequest {self.user.username if self.user else self.user_id} - {self.status}>'

class UserCustomMandala(db.Model):
    """Model for extra mandalas dynamically assigned to a specific devotee in any Charana (Purva, Pratham, Dutiya, Tritiya)"""
    __tablename__ = 'user_custom_mandala'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    charana = db.Column(db.String(50), nullable=False)  # 'purva', 'pratham', 'dutiya', 'tritiya'
    mandala_number = db.Column(db.Integer, nullable=False)  # 4, 5, 6...
    title = db.Column(db.String(150), nullable=False)
    duration_days = db.Column(db.Integer, default=48)
    essence = db.Column(db.String(255), nullable=True)
    image_url = db.Column(db.String(255), nullable=True)
    is_accessible = db.Column(db.Boolean, default=False)
    is_completed = db.Column(db.Boolean, default=False)
    started_at = db.Column(db.DateTime, nullable=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    # Relationships
    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('custom_mandalas', lazy='dynamic', cascade='all, delete-orphan'))
    creator = db.relationship('User', foreign_keys=[created_by], backref='created_custom_mandalas')

    def to_dict(self):
        days_elapsed = 0
        if self.started_at:
            ref_end = self.completed_at or datetime.utcnow()
            days_elapsed = max(0, (ref_end - self.started_at).days)
        return {
            'id': self.id,
            'user_id': self.user_id,
            'charana': self.charana,
            'mandala_number': self.mandala_number,
            'title': self.title,
            'duration_days': self.duration_days or 48,
            'essence': self.essence,
            'image_url': self.image_url,
            'is_accessible': self.is_accessible,
            'is_completed': self.is_completed,
            'started_at': self.started_at.strftime('%Y-%m-%d %H:%M') if self.started_at else None,
            'completed_at': self.completed_at.strftime('%Y-%m-%d %H:%M') if self.completed_at else None,
            'days_elapsed': days_elapsed,
            'days_remaining': max(0, (self.duration_days or 48) - days_elapsed)
        }

    def __repr__(self):
        return f'<UserCustomMandala User={self.user_id} {self.charana} M{self.mandala_number}: {self.title}>'


class MandalaAttempt(db.Model):
    """Tracks each Mandala Sadhana attempt (in_progress, completed, or incomplete/reinitiated)."""
    __tablename__ = 'mandala_attempt'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    charana = db.Column(db.String(50), nullable=False, index=True)
    mandala_number = db.Column(db.Integer, nullable=False)
    attempt_number = db.Column(db.Integer, default=1, nullable=False)
    vow_id = db.Column(db.Integer, db.ForeignKey('mandala_sadhana_registration.id'), nullable=True)
    status = db.Column(db.String(20), default='in_progress', nullable=False)  # in_progress, completed, incomplete
    started_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    ended_at = db.Column(db.DateTime, nullable=True)
    experience_text = db.Column(db.Text, nullable=True)
    incomplete_reason = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('mandala_attempts', lazy='dynamic', cascade='all, delete-orphan'))
    vow = db.relationship('MandalaSadhanaRegistration', foreign_keys=[vow_id], backref='attempts')

    def to_dict(self):
        days_elapsed = 0
        if self.started_at:
            ref_end = self.ended_at or datetime.utcnow()
            days_elapsed = max(0, (ref_end - self.started_at).days)
        return {
            'id': self.id,
            'user_id': self.user_id,
            'charana': self.charana,
            'mandala_number': self.mandala_number,
            'attempt_number': self.attempt_number,
            'vow_id': self.vow_id,
            'status': self.status,
            'started_at': self.started_at.strftime('%Y-%m-%d %H:%M') if self.started_at else None,
            'ended_at': self.ended_at.strftime('%Y-%m-%d %H:%M') if self.ended_at else None,
            'days_elapsed': days_elapsed,
            'experience_text': self.experience_text,
            'incomplete_reason': self.incomplete_reason,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else None
        }


class CharanaSubmission(db.Model):
    """Tracks Sadhaka submission of minimum completed Mandalas for Guruji/Admin review and Charana approval."""
    __tablename__ = 'charana_submission'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    charana = db.Column(db.String(50), nullable=False, index=True)
    completed_mandalas_count = db.Column(db.Integer, nullable=False, default=3)
    journey_summary = db.Column(db.Text, nullable=False)
    experiences = db.Column(db.Text, nullable=False)
    transformation_notes = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), default='pending', nullable=False)  # pending, approved, revision_requested, rejected
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    guruji_decision_notes = db.Column(db.Text, nullable=True)
    subsequent_paddhati_details = db.Column(db.Text, nullable=True)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('charana_submissions', lazy='dynamic', cascade='all, delete-orphan'))
    reviewer = db.relationship('User', foreign_keys=[reviewed_by], backref='reviewed_charana_submissions')

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'charana': self.charana,
            'completed_mandalas_count': self.completed_mandalas_count,
            'journey_summary': self.journey_summary,
            'experiences': self.experiences,
            'transformation_notes': self.transformation_notes,
            'status': self.status,
            'submitted_at': self.submitted_at.strftime('%Y-%m-%d %H:%M') if self.submitted_at else None,
            'reviewed_at': self.reviewed_at.strftime('%Y-%m-%d %H:%M') if self.reviewed_at else None,
            'guruji_decision_notes': self.guruji_decision_notes,
            'subsequent_paddhati_details': self.subsequent_paddhati_details
        }


class SadhanaJournal(db.Model):
    """Personal spiritual journey journal entries maintained by a Sadhaka."""
    __tablename__ = 'sadhana_journal'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    charana = db.Column(db.String(50), nullable=True)
    mandala_number = db.Column(db.Integer, nullable=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('mandala_attempt.id'), nullable=True)
    entry_date = db.Column(db.Date, default=lambda: datetime.utcnow().date(), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('sadhana_journals', lazy='dynamic', cascade='all, delete-orphan'))
    attempt = db.relationship('MandalaAttempt', foreign_keys=[attempt_id], backref='journals')

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'charana': self.charana,
            'mandala_number': self.mandala_number,
            'attempt_id': self.attempt_id,
            'entry_date': self.entry_date.strftime('%Y-%m-%d') if self.entry_date else None,
            'title': self.title,
            'content': self.content,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else None
        }


class SadhanaQuery(db.Model):
    """Contextual queries raised by Sadhakas during a Mandala period with Guruji/Admin replies."""
    __tablename__ = 'sadhana_query'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    charana = db.Column(db.String(50), nullable=True, index=True)
    mandala_number = db.Column(db.Integer, nullable=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey('mandala_attempt.id'), nullable=True)
    subject = db.Column(db.String(200), nullable=True)
    question = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default='open', nullable=False)  # open, answered
    admin_reply = db.Column(db.Text, nullable=True)
    answered_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    answered_at = db.Column(db.DateTime, nullable=True)
    is_read_by_admin = db.Column(db.Boolean, default=False, nullable=False)
    is_read_by_user = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', foreign_keys=[user_id], backref=db.backref('sadhana_queries', lazy='dynamic', cascade='all, delete-orphan'))
    answerer = db.relationship('User', foreign_keys=[answered_by], backref='answered_sadhana_queries')
    attempt = db.relationship('MandalaAttempt', foreign_keys=[attempt_id], backref='queries')

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'user_name': (self.user.full_name or self.user.username) if self.user else 'Sadhak',
            'username': self.user.username if self.user else '',
            'charana': self.charana,
            'mandala_number': self.mandala_number,
            'attempt_id': self.attempt_id,
            'subject': self.subject,
            'question': self.question,
            'status': self.status,
            'admin_reply': self.admin_reply,
            'answered_at': self.answered_at.strftime('%Y-%m-%d %H:%M') if self.answered_at else None,
            'is_read_by_admin': self.is_read_by_admin,
            'is_read_by_user': self.is_read_by_user,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else None
        }


class AppNotification(db.Model):
    """Unified in-app alerts + email placeholder tracking for Admins and Sadhakas."""
    __tablename__ = 'app_notification'
    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    recipient_role = db.Column(db.String(20), default='user', nullable=False)  # 'admin' or 'user'
    category = db.Column(db.String(50), nullable=False)  # charana_submission, sadhana_query, charana_decision, query_reply, registration_pending
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    link_url = db.Column(db.String(255), nullable=True)
    related_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    related_entity_id = db.Column(db.Integer, nullable=True)
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    email_status = db.Column(db.String(30), default='placeholder_skipped', nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    recipient = db.relationship('User', foreign_keys=[recipient_id], backref=db.backref('notifications', lazy='dynamic'))
    related_user = db.relationship('User', foreign_keys=[related_user_id])

    def to_dict(self):
        return {
            'id': self.id,
            'recipient_id': self.recipient_id,
            'recipient_role': self.recipient_role,
            'category': self.category,
            'title': self.title,
            'body': self.body,
            'link_url': self.link_url,
            'related_user_id': self.related_user_id,
            'related_entity_id': self.related_entity_id,
            'is_read': self.is_read,
            'email_status': self.email_status,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else None
        }
