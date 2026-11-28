"""User-triggered alerts to assigned office managers, and the daily collection failure notice to superadmins."""
import re
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from html import escape, unescape
from . import catalog, config


def send_mail(subject, body_html, to=None):
    """sent=True는 메일 서버가 받아 줬다는 뜻이다. 받는 쪽 서버가 그 뒤에 거부하거나 격리한 것은 여기서 알 수 없다(반송은 보낸 계정 메일함으로 온다)."""
    if not config.smtp_ready():
        return {'sent': False, 'reason': '서버에 메일(SMTP) 설정이 없어 보내지 못했습니다.'}
    recipients = [a.strip() for a in (to or '').split(',') if a.strip()]
    if not recipients:
        return {'sent': False, 'reason': '이 사업소에는 메일을 받을 담당자가 없습니다.'}
    # 날짜·메시지 ID가 없거나 HTML만 있는 메일은 기관 메일 서버가 스팸으로 거르기 쉽다. 글자 본문은 HTML에서 태그만 걷어 만든다.
    text = re.sub(r'[ \t]+', ' ', unescape(re.sub(r'<[^>]+>', ' ', re.sub(r'</(?:tr|p|h2|h3|li)>', '\n', body_html)))).strip()
    msg = MIMEMultipart('alternative')
    msg.attach(MIMEText(text, 'plain', 'utf-8'))
    msg.attach(MIMEText(body_html, 'html', 'utf-8'))
    msg['Subject'] = subject
    msg['From'] = formataddr(('물샘이 (상수도 이상징후 관제)', config.ALERT_FROM))
    msg['To'] = ', '.join(recipients)
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=config.ALERT_FROM.rpartition('@')[2] or None)
    try:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(config.SMTP_USER, config.SMTP_PASS)
            refused = smtp.sendmail(config.ALERT_FROM, recipients, msg.as_string())
        return {'sent': not refused, 'to': [r for r in recipients if r not in refused],
                **({'reason': '일부 담당자에게는 보내지 못했습니다.'} if refused else {})}
    except smtplib.SMTPAuthenticationError:
        return {'sent': False, 'reason': '메일 서버 로그인에 실패해 보내지 못했습니다. 서버의 메일 계정 설정을 확인해야 합니다.'}
    except smtplib.SMTPRecipientsRefused:
        return {'sent': False, 'reason': '메일 서버가 받는 주소를 모두 거부했습니다. 담당자 메일 주소를 확인하세요.'}
    except (smtplib.SMTPException, OSError):
        return {'sent': False, 'reason': '메일 서버에 연결하지 못했거나 서버가 메일을 받지 않았습니다. 잠시 후 다시 시도하세요.'}


def _cause_html(analysis):
    """저장된 원인 분석을 메일에 싣는다. 화면의 원인 분석과 같은 순서다(원인, 근거, 관련 정보, 현장에서 확인할 것).
    관련 정보의 주소는 싣지 않는다: 바깥 링크가 든 메일은 기관 메일 서버가 거르기 쉽다. 주소는 관제 화면에서 본다."""
    def listed(tag, values):
        rows = ''.join(f'<li>{escape(v)}</li>' for v in values if isinstance(v, str) and v.strip())
        return f'<{tag}>{rows}</{tag}>' if rows else ''
    steps = analysis.get('recommendation') or []
    events = [f"{e.get('title', '')} ({e['date']})" if e.get('date') else e.get('title', '') for e in analysis.get('events') or [] if isinstance(e, dict)]
    confidence = f" (확신도 {escape(analysis['confidence'])})" if analysis.get('confidence') else ''
    parts = [('근거', listed('ul', analysis.get('reasons') or [])), ('관련 정보', listed('ul', events)),
             ('현장에서 먼저 확인할 것', listed('ol', [steps] if isinstance(steps, str) else steps))]
    return (f"<h3>원인 분석 (AI 추정)</h3><p><strong>{escape(str(analysis.get('primary_cause', '')))}</strong>{confidence}</p>"
            + ''.join(f'<p>{label}</p>{body}' for label, body in parts if body)
            + '<p>AI가 추정한 내용입니다. 실제 원인은 현장에서 확인하세요.</p>')


def build_alert_html(item, note='', analysis=None):
    """이상 알림 본문. analysis: 저장된 원인 분석(있을 때만 싣는다). note: 본문 끝에 덧붙일 한 문단(시험 메일 표시). 실제 알림에는 없다."""
    def safe(value):
        return escape(str(value if value is not None else '미확인'))
    rows = ''.join(f'<tr><th>{safe(k)}</th><td>{safe(v)}</td></tr>' for k, v in [
        ('역명', item.get('역명')), ('사업소', item.get('영업사업소')), ('고객번호', item.get('고객번호')),
        ('기준일', item.get('날짜')), ('심각도', item.get('심각도')), ('실제 사용량(톤)', item.get('actual_ton')),
        ('예측 사용량(톤)', item.get('predicted_ton')), ('예측 대비', catalog.signed_percent(item.get('pct')))])
    cause = _cause_html(analysis) if analysis and analysis.get('primary_cause') else ''
    return f'<html><body><h2>상수도 이상징후 확인 요청</h2><table>{rows}</table>{cause}<p>관제 화면에서 담당자가 보낸 알림입니다. 원인은 현장에서 확인해야 합니다.</p>{f"<p>{escape(note)}</p>" if note else ""}</body></html>'


def build_test_html(sent_at):
    """서버 관리자가 본인에게 보내는 시험 메일. 알림 메일과 같은 꼴(제목, 표, 한 문단)이라 받는 쪽 메일 서버가 같은 식으로 다룬다."""
    rows = ''.join(f'<tr><th>{escape(k)}</th><td>{escape(v)}</td></tr>' for k, v in [('보낸 시각', sent_at), ('보낸 주소', config.ALERT_FROM)])
    return (f'<html><body><h2>물샘이 메일 발송 시험</h2><table>{rows}</table>'
            '<p>서버 관리자가 알림 메일이 도착하는지 확인하려고 본인에게 보낸 시험 메일입니다. 이상징후 알림이 아닙니다.</p></body></html>')


def build_collection_alert_html(alert):
    labels = {'failed': '실패', 'partial': '일부 실패', 'interrupted': '중단', 'configuration_required': '설정 필요'}
    causes = {}
    for item in alert['items']:
        causes.setdefault((labels.get(item['status'], item['status']), item['message']), []).append(
            f"{catalog.with_line(item['display_name'])}({item['customer_number']})")
    rows = ''.join(f'<tr><th>{escape(label)} {len(names)}곳</th><td>{escape(message)}<br>{escape(", ".join(names))}</td></tr>'
                   for (label, message), names in causes.items())
    retried = f'과 30분 간격 재시도 {alert["retries"]}번' if alert['retries'] else ''
    return (f'<html><body><h2>아리수 자동 수집 실패</h2><p>{escape(alert["day"])} 08:00 자동 수집{retried}이 끝났지만 '
            f'아래 {len(alert["items"])}곳은 자료를 다 받지 못했습니다. 받은 자료와 기존 자료는 그대로이고, 빠진 날짜는 다음 수집 때 다시 조회합니다. '
            '급하면 관제 화면의 정보 업데이트로 바로 다시 수집할 수 있습니다. 로그인·설정·자료 오류는 계정 잠김을 막으려고 자동으로 다시 시도하지 않습니다.</p>'
            f'<table>{rows}</table></body></html>')
