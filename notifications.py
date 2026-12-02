"""
Notification & Email Placeholder Service for Bhairava Anugraha.
Creates in-app AppNotification alerts for Admins and Sadhakas and dispatches
emails when SMTP env vars are configured (otherwise acts as a structured placeholder).
"""

import os
import sys
import smtplib
from email.message import EmailMessage
from datetime import datetime
from models import db, AppNotification, User


def send_email_placeholder(to_email, subject, body, html_body=None, metadata=None):
    """
    Send an email if SMTP credentials are configured in environment variables;
    otherwise log a structured placeholder entry and return 'placeholder_skipped'.
    """
    if not to_email:
        return 'placeholder_skipped'

    mail_server = (os.getenv('MAIL_SERVER') or '').strip()
    mail_port = int(os.getenv('MAIL_PORT') or 587)
    mail_user = (os.getenv('MAIL_USERNAME') or '').strip()
    mail_pass = (os.getenv('MAIL_PASSWORD') or '').strip()
    mail_sender = (os.getenv('MAIL_DEFAULT_SENDER') or mail_user or 'noreply@bhairavaanugraha.org').strip()
    use_tls = os.getenv('MAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')

    if not mail_server or not mail_user or not mail_pass:
        print(
            f"[EMAIL PLACEHOLDER] To={to_email} | Subject={subject} | Meta={metadata or {}} | "
            f"Configure MAIL_SERVER, MAIL_USERNAME, MAIL_PASSWORD to enable live SMTP.",
            file=sys.stderr,
        )
        return 'placeholder_skipped'

    try:
        msg = EmailMessage()
        msg['Subject'] = subject
        msg['From'] = mail_sender
        msg['To'] = to_email
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype='html')

        with smtplib.SMTP(mail_server, mail_port, timeout=10) as server:
            if use_tls:
                server.starttls()
            server.login(mail_user, mail_pass)
            server.send_message(msg)
        return 'sent'
    except Exception as exc:
        print(f"[EMAIL ERROR] Failed sending to {to_email}: {exc}", file=sys.stderr)
        return 'failed'


def _admin_alert_emails():
    """Return configured ADMIN_ALERT_EMAIL or all admin user email addresses."""
    override = (os.getenv('ADMIN_ALERT_EMAIL') or '').strip()
    if override:
        return [e.strip() for e in override.split(',') if e.strip()]
    try:
        admins = User.query.filter_by(role='admin', is_active=True).all()
        return [a.email for a in admins if a.email]
    except Exception:
        return []


def create_in_app_notification(
    recipient_role,
    category,
    title,
    body,
    link_url=None,
    recipient_id=None,
    related_user_id=None,
    related_entity_id=None,
    email_status='placeholder_skipped',
    commit=False,
):
    """Create and stage an AppNotification row."""
    notif = AppNotification(
        recipient_id=recipient_id,
        recipient_role=recipient_role,
        category=category,
        title=title[:200],
        body=body,
        link_url=link_url,
        related_user_id=related_user_id,
        related_entity_id=related_entity_id,
        is_read=False,
        email_status=email_status,
        created_at=datetime.utcnow(),
    )
    db.session.add(notif)
    if commit:
        db.session.commit()
    return notif


def notify_admins_charana_submitted(user, submission, commit=False):
    """Notify administrators when a Sadhaka submits a Charana for completion & Guruji review."""
    charana_label = (submission.charana or '').replace('_', ' ').title()
    seeker_name = user.full_name or user.username
    title = f"Charana Submitted: {seeker_name} ({charana_label})"
    body = (
        f"{seeker_name} (@{user.username}) submitted {charana_label} after completing "
        f"{submission.completed_mandalas_count} Mandalas. Review their journey, experiences, "
        f"and transformation to communicate Guruji's decision."
    )
    link_url = f"/auth/admin/users/{user.id}#charana-submissions-section"

    statuses = []
    for email in _admin_alert_emails():
        statuses.append(
            send_email_placeholder(
                to_email=email,
                subject=f"[Bhairava Anugraha] {title}",
                body=body,
                metadata={'category': 'charana_submission', 'user_id': user.id, 'submission_id': submission.id},
            )
        )
    email_status = statuses[0] if statuses else 'placeholder_skipped'

    return create_in_app_notification(
        recipient_role='admin',
        category='charana_submission',
        title=title,
        body=body,
        link_url=link_url,
        recipient_id=None,
        related_user_id=user.id,
        related_entity_id=submission.id,
        email_status=email_status,
        commit=commit,
    )


def notify_admins_sadhana_query(user, query_obj, commit=False):
    """Notify administrators when a Sadhaka raises a query during a Mandala period."""
    seeker_name = user.full_name or user.username
    ctx = ""
    if query_obj.charana:
        ctx = f"{query_obj.charana.replace('_', ' ').title()}"
        if query_obj.mandala_number:
            ctx += f" · Mandala {query_obj.mandala_number}"
    title = f"New Sadhana Query: {seeker_name}" + (f" ({ctx})" if ctx else "")
    body = query_obj.question[:300]
    link_url = f"/auth/admin/users/{user.id}#sadhana-queries-section"

    statuses = []
    for email in _admin_alert_emails():
        statuses.append(
            send_email_placeholder(
                to_email=email,
                subject=f"[Bhairava Anugraha] {title}",
                body=f"{title}\n\nQuestion:\n{query_obj.question}",
                metadata={'category': 'sadhana_query', 'user_id': user.id, 'query_id': query_obj.id},
            )
        )
    email_status = statuses[0] if statuses else 'placeholder_skipped'

    return create_in_app_notification(
        recipient_role='admin',
        category='sadhana_query',
        title=title,
        body=body,
        link_url=link_url,
        recipient_id=None,
        related_user_id=user.id,
        related_entity_id=query_obj.id,
        email_status=email_status,
        commit=commit,
    )


def notify_sadhaka_charana_decision(user, submission, commit=False):
    """Notify a Sadhaka when Guruji/Admin communicates a Charana decision & subsequent Paddhati details."""
    charana_label = (submission.charana or '').replace('_', ' ').title()
    decision_label = "Approved & Completed" if submission.status == 'approved' else submission.status.replace('_', ' ').title()
    title = f"Guruji's Decision on {charana_label}: {decision_label}"
    body = submission.guruji_decision_notes or f"Your {charana_label} submission status is now: {decision_label}."
    if submission.subsequent_paddhati_details:
        body += f"\n\nSubsequent Sadhana Paddhati:\n{submission.subsequent_paddhati_details}"
    link_url = "/sadhana-paddhati#guruji-decisions-section"

    email_status = send_email_placeholder(
        to_email=user.email,
        subject=f"[Bhairava Anugraha] {title}",
        body=body,
        metadata={'category': 'charana_decision', 'user_id': user.id, 'submission_id': submission.id},
    )

    return create_in_app_notification(
        recipient_role='user',
        category='charana_decision',
        title=title,
        body=body,
        link_url=link_url,
        recipient_id=user.id,
        related_user_id=user.id,
        related_entity_id=submission.id,
        email_status=email_status,
        commit=commit,
    )


def notify_sadhaka_query_reply(user, query_obj, commit=False):
    """Notify a Sadhaka when Guruji/Admin replies to their Sadhana query."""
    ctx = ""
    if query_obj.charana:
        ctx = f" ({query_obj.charana.replace('_', ' ').title()}" + (f" · M{query_obj.mandala_number}" if query_obj.mandala_number else "") + ")"
    title = f"Blessed Guidance Received{ctx}"
    body = query_obj.admin_reply or "Guruji / Administration has responded to your query."
    link_url = "/sadhana-paddhati"

    email_status = send_email_placeholder(
        to_email=user.email,
        subject=f"[Bhairava Anugraha] {title}",
        body=f"Your Query:\n{query_obj.question}\n\nGuidance:\n{body}",
        metadata={'category': 'query_reply', 'user_id': user.id, 'query_id': query_obj.id},
    )

    return create_in_app_notification(
        recipient_role='user',
        category='query_reply',
        title=title,
        body=body,
        link_url=link_url,
        recipient_id=user.id,
        related_user_id=user.id,
        related_entity_id=query_obj.id,
        email_status=email_status,
        commit=commit,
    )
