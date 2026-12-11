"""캠프 로그인 도우미용 인증메일함: Microsoft Graph(앱 전용 읽기)로 한 사서함의 받은편지함을 읽는다.

비밀번호 로그인(IMAP 기본 인증)은 Microsoft 365에서 막혀 있어 Graph + 클라이언트 비밀을 쓴다.
설정은 .env 의 MS_MAIL_TENANT_ID / MS_MAIL_CLIENT_ID / MS_MAIL_CLIENT_SECRET / MS_MAIL_MAILBOX.
"""
import re
import time

import requests
from django.conf import settings

_token = {'value': '', 'exp': 0.0}
_EMAIL_RE = re.compile(r'\S+@\S+')
_CODE_RE = re.compile(r'(?<![\w.@-])(\d{4,8})(?![\w.@-])')
_G_CODE_RE = re.compile(r'\bG-(\d{4,8})\b')


class MailNotConfigured(Exception):
    pass


class MailError(Exception):
    pass


def _get_token():
    tenant = settings.MS_MAIL_TENANT_ID
    cid = settings.MS_MAIL_CLIENT_ID
    secret = settings.MS_MAIL_CLIENT_SECRET
    if not (tenant and cid and secret):
        raise MailNotConfigured('메일 연동 설정이 아직 없어요.')
    if _token['value'] and _token['exp'] > time.time() + 60:
        return _token['value']
    try:
        r = requests.post(
            f'https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token',
            data={'client_id': cid, 'client_secret': secret, 'grant_type': 'client_credentials',
                  'scope': 'https://graph.microsoft.com/.default'},
            timeout=10)
    except requests.RequestException:
        raise MailError('Microsoft에 연결하지 못했어요.')
    if r.status_code != 200:
        raise MailError('Microsoft 인증에 실패했어요. 앱 설정을 확인해 주세요.')
    data = r.json()
    _token['value'] = data['access_token']
    _token['exp'] = time.time() + int(data.get('expires_in', 3000))
    return _token['value']


def extract_code(text):
    """제목·미리보기에서 인증코드 후보 하나를 뽑는다(없으면 '').

    이메일 주소 속 숫자(medu0100@...)는 코드가 아니므로 먼저 지우고, 구글의 G-123456 형식을 우선하며,
    그다음 단어로 떨어진 4~8자리 숫자 중 6자리를 우선한다.
    """
    text = _EMAIL_RE.sub(' ', text or '')
    m = _G_CODE_RE.search(text)
    if m:
        return m.group(1)
    cands = _CODE_RE.findall(text)
    for c in cands:
        if len(c) == 6:
            return c
    return cands[0] if cands else ''


def fetch_inbox(limit=20, to=''):
    token = _get_token()
    mailbox = settings.MS_MAIL_MAILBOX
    try:
        r = requests.get(
            f'https://graph.microsoft.com/v1.0/users/{mailbox}/mailFolders/inbox/messages',
            params={'$top': 60 if to else limit, '$orderby': 'receivedDateTime desc',
                    '$select': 'subject,from,receivedDateTime,bodyPreview,toRecipients'},
            headers={'Authorization': f'Bearer {token}'}, timeout=10)
    except requests.RequestException:
        raise MailError('메일을 가져오지 못했어요.')
    if r.status_code in (401, 403):
        _token['value'] = ''
        raise MailError('메일을 읽을 권한이 없어요. 앱 권한과 관리자 동의를 확인해 주세요.')
    if r.status_code != 200:
        raise MailError('메일을 가져오지 못했어요.')
    items = []
    want = to.strip().lower()
    for m in r.json().get('value', []):
        to_list = [((x.get('emailAddress') or {}).get('address') or '') for x in (m.get('toRecipients') or [])]
        if want and want not in [a.lower() for a in to_list]:
            continue
        addr = (m.get('from') or {}).get('emailAddress') or {}
        subject = m.get('subject') or ''
        preview = m.get('bodyPreview') or ''
        items.append({
            'subject': subject,
            'from': addr.get('name') or addr.get('address') or '',
            'to': ', '.join(a for a in to_list if a),
            'received': m.get('receivedDateTime') or '',
            'preview': preview[:160],
            'code': extract_code(subject) or extract_code(preview),
        })
    return items[:limit]
