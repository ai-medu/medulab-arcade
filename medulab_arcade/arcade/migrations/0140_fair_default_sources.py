from django.db import migrations

SOURCES = [
    ('한국전시산업진흥회 전시일정', 'https://www.akei.or.kr/bbs/board.php?bo_table=schedule&sop=and&sfl=wr_subject'
                            '&searchYear={year}&searchMonth={month}&page={page}'),
    ('쇼알라 전시포털', 'https://www.showala.com/'),
]


def forward(apps, schema_editor):
    FairSource = apps.get_model('arcade', 'FairSource')
    for name, url in SOURCES:
        FairSource.objects.get_or_create(url=url, defaults={'name': name})


def backward(apps, schema_editor):
    apps.get_model('arcade', 'FairSource').objects.filter(url__in=[url for _, url in SOURCES]).delete()


class Migration(migrations.Migration):
    dependencies = [('arcade', '0139_fairsource_fair_is_crawled')]
    operations = [migrations.RunPython(forward, backward)]
