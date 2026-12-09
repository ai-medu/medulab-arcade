"""학원비 결제 화면의 결석·보강 안내. 청구서에 들어 있는 반 종류의 규칙만 보여 주고 동의를 받는다."""
from django import template
from django.urls import reverse

from arcade import absence_policy as policy

register = template.Library()


@register.inclusion_tag('arcade/_absence_policy.html', takes_context=True)
def absence_policy(context, invoices):
    """invoices: 청구서 하나 또는 목록. 맞춤성장·집중성장 청구서가 없으면 아무것도 나오지 않는다."""
    if not isinstance(invoices, (list, tuple)):
        invoices = [invoices]
    needed = policy.needed_consents(invoices)
    kinds = {kind for _, kind in needed}
    token = context.get('public_token')
    # 새 기준 직전 달(2026년 12월) 청구서는 아직 예전 횟수라, 아래 금액과 어긋나 보이지 않게 알린다
    december = lambda keyword: any((invoice.due_date.year, invoice.due_date.month) == (2026, 12)
                                   and keyword in invoice.school_class.name for invoice in invoices)
    return {
        'matching': 'matching' in kinds,
        'intensive': 'intensive' in kinds,
        'matching_december': december('맞춤성장'),
        'intensive_december': december('집중성장'),
        'agreed': bool(needed) and policy.has_agreed(needed),
        'invoice_ids': [invoice.id for invoice in invoices],
        'consent_url': reverse('tuition_pay_public_consent', args=[token]) if token else reverse('tuition_policy_consent'),
        'csrf_token': context.get('csrf_token'),
    }
