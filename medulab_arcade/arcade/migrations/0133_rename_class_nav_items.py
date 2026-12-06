from django.db import migrations

# url_name -> 새 메뉴 이름 (세 메뉴 모두 강조색(굵은 글씨)으로 표시)
RENAMES = {
    'student_course_list': '메듀랩 클래스',
    'special_lecture_list': '메듀랩 특강클래스',
    'ai_prompts': 'AI활용 클래스',
}


def rename(apps, schema_editor):
    NavItem = apps.get_model('arcade', 'NavItem')
    for url_name, name in RENAMES.items():
        NavItem.objects.filter(section='learning', url_name=url_name).update(name=name, is_accent=True)
    from django.core.cache import cache
    cache.delete('nav_items_qs')


class Migration(migrations.Migration):
    dependencies = [
        ('arcade', '0132_project_score'),
    ]

    operations = [
        migrations.RunPython(rename, migrations.RunPython.noop),
    ]
