"""여러 반을 묶어 두던 수업을 반마다 하나씩으로 나눈다. 학생과 올린 그림은 그대로 옮긴다."""
import secrets

from django.db import migrations

GRADES = ['중1', '중2', '중3', '고1', '고2', '고3']


def split(apps, schema_editor):
    Course = apps.get_model('arcade', 'InquiryCourse')
    Student = apps.get_model('arcade', 'InquiryStudent')
    for course in list(Course.objects.all()):
        pairs = {(grade, int(n)) for grade, numbers in (course.classes or {}).items() for n in numbers}
        pairs |= set(Student.objects.filter(course=course).values_list('grade', 'class_no'))
        if not pairs:
            continue   # 학년·반 미설정으로 남겨 화면에서 고친다
        pairs = sorted(pairs, key=lambda p: (GRADES.index(p[0]) if p[0] in GRADES else 99, p[1]))
        instructors = list(course.instructors.all())
        for index, (grade, class_no) in enumerate(pairs):
            if index == 0:
                target = course
                target.grade, target.class_no = grade, class_no
                target.save(update_fields=['grade', 'class_no'])
                continue
            target = Course.objects.create(
                title=course.title, grade=grade, class_no=class_no,
                code=secrets.token_hex(3).upper(), is_open=course.is_open)
            target.instructors.set(instructors)
            Student.objects.filter(course=course, grade=grade, class_no=class_no).update(course=target)
    # 비밀번호 저장 방식이 바뀌어, 이미 만든 학생은 다음 입장 때 적는 4자리가 새 비밀번호가 된다.
    Student.objects.all().update(pin_hash='')


class Migration(migrations.Migration):

    dependencies = [('arcade', '0129_subject_inquiry_class_units')]

    operations = [migrations.RunPython(split, migrations.RunPython.noop)]
