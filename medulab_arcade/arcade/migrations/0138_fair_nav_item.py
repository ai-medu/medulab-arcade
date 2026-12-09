from django.db import migrations
from django.db.models import F


def forward(apps, schema_editor):
    NavItem = apps.get_model('arcade', 'NavItem')
    if NavItem.objects.filter(url_name='board_fair').exists():
        return
    # '대회 및 공모전' 바로 위에 넣는다
    contest = NavItem.objects.filter(url_name='board_contest').first()
    section = contest.section if contest else 'notices'
    if contest:
        order = contest.order
        NavItem.objects.filter(section=section, order__gte=order).update(order=F('order') + 1)
    else:
        order = NavItem.objects.filter(section=section).count() + 1
    NavItem.objects.create(section=section, emoji='🎪', name='박람회·축제', url_name='board_fair',
                           url_extra='', order=order, is_active=True, is_accent=False, new_tab=False)
    from django.core.cache import cache
    cache.delete('nav_items_qs')


def backward(apps, schema_editor):
    NavItem = apps.get_model('arcade', 'NavItem')
    for item in NavItem.objects.filter(url_name='board_fair'):
        section, order = item.section, item.order
        item.delete()
        NavItem.objects.filter(section=section, order__gt=order).update(order=F('order') - 1)


class Migration(migrations.Migration):
    dependencies = [('arcade', '0137_fair')]
    operations = [migrations.RunPython(forward, backward)]
