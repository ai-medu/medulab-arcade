"""학원비 결제 화면의 결석·보강 안내. 청구서에 들어 있는 반 종류의 규칙만 보여 준다."""
from django import template

from arcade.models import SchoolClass

register = template.Library()


@register.inclusion_tag('arcade/_absence_policy.html')
def absence_policy(invoices):
    """invoices: 청구서 하나 또는 목록. 맞춤성장·집중성장 청구서가 없으면 아무것도 나오지 않는다."""
    if not isinstance(invoices, (list, tuple)):
        invoices = [invoices]
    names = [invoice.school_class.name for invoice in invoices]
    start = SchoolClass.ABSENCE_RULE_START
    return {
        'matching': any('맞춤성장' in name for name in names),
        'intensive': any('집중성장' in name for name in names),
        # 새 규칙을 쓰기 전의 청구서를 결제할 때는 '앞으로 바뀐다'고 알린다
        'upcoming': any(invoice.due_date < start for invoice in invoices),
        'start': start,
    }
