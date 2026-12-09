from django.db import migrations
from django.db.models import F


def forward(apps, schema_editor):
    NavItem = apps.get_model('arcade', 'NavItem')
    gallery = NavItem.objects.filter(url_name='instagram_gallery').first()
    if gallery:
        NavItem.objects.filter(url_name='instagram_gallery').update(name='메듀랩 갤러리')
    if NavItem.objects.filter(url_name='youtube_gallery').exists():
        return
    # 메듀랩 갤러리 바로 아래에 넣는다
    section = gallery.section if gallery else 'notices'
    if gallery:
        order = gallery.order + 1
        NavItem.objects.filter(section=section, order__gte=order).update(order=F('order') + 1)
    else:
        order = NavItem.objects.filter(section=section).count() + 1
    NavItem.objects.create(section=section, emoji='▶️', name='메듀랩 유튜브', url_name='youtube_gallery',
                           url_extra='', order=order, is_active=True, is_accent=False, new_tab=False)


def backward(apps, schema_editor):
    NavItem = apps.get_model('arcade', 'NavItem')
    for item in NavItem.objects.filter(url_name='youtube_gallery'):
        section, order = item.section, item.order
        item.delete()
        NavItem.objects.filter(section=section, order__gt=order).update(order=F('order') - 1)
    NavItem.objects.filter(url_name='instagram_gallery').update(name='학원갤러리')


class Migration(migrations.Migration):
    dependencies = [('arcade', '0125_youtube_video')]
    operations = [migrations.RunPython(forward, backward)]
