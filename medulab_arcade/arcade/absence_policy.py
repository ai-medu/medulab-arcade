"""학원비 결제 화면의 결석·보강 안내와 동의 기록."""
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_POST

from .models import AbsencePolicyConsent, ParentChildLink, TuitionInvoice

# 수업명에 들어 있는 말 → 반 종류
KIND_KEYWORDS = (('맞춤성장', AbsencePolicyConsent.KIND_MATCHING), ('집중성장', AbsencePolicyConsent.KIND_INTENSIVE))


def needed_consents(invoices):
    """청구서들에 필요한 동의 {(학생 id, 반 종류)}. 안내가 없는 반만 있으면 빈 집합."""
    return {(invoice.student_id, kind)
            for invoice in invoices
            for keyword, kind in KIND_KEYWORDS if keyword in invoice.school_class.name}


def has_agreed(needed):
    agreed = set(AbsencePolicyConsent.objects.filter(
        student_id__in={student for student, _ in needed}, version=AbsencePolicyConsent.VERSION,
    ).values_list('student_id', 'class_kind'))
    return needed <= agreed


def record_consent(invoices, user=None):
    for student_id, kind in needed_consents(invoices):
        AbsencePolicyConsent.objects.get_or_create(
            student_id=student_id, class_kind=kind, version=AbsencePolicyConsent.VERSION, defaults={'agreed_by': user})


@login_required
@require_POST
def consent(request):
    """로그인한 학생·학부모의 동의. 본인이나 연결된 자녀의 청구서에 대해서만 기록한다."""
    ids = [value for value in request.POST.getlist('invoice') if value.isdigit()]
    allowed = {request.user.id, *ParentChildLink.objects.filter(parent=request.user).values_list('child_id', flat=True)}
    invoices = list(TuitionInvoice.objects.filter(pk__in=ids, student_id__in=allowed).select_related('school_class'))
    if not invoices or len(invoices) != len(set(ids)):
        raise Http404('청구서를 찾을 수 없습니다.')
    record_consent(invoices, request.user)
    return JsonResponse({'ok': True})
