"""AICE Junior 모의고사 8회(게임 판매량 예측)를 모의고사 챕터에 넣는다. 다시 실행하면 본문만 갱신한다.

문제 데이터(game_sales.csv)는 media/item_attachments/ 에 따로 올려야 한다.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from courses.models import Chapter, Item

KEY = 'junior_07_mock08'
TITLE = '모의고사 8회 게임 판매량 예측 (회귀, 연습문제)'
# 회차를 하나씩 적지 않아, 모의고사를 더해도 설명을 고칠 필요가 없다
DESCRIPTION = '학습목표: 모의고사를 실제 시험처럼 풀며 데이터 분석 → 가공 → AI 모델 학습 → 활용의 흐름을 익힌다. (회차마다 13문항)'
HTML = Path(__file__).resolve().parents[2] / 'mock_exams' / 'aice_junior_08.html'


class Command(BaseCommand):
    help = 'AICE Junior 모의고사 8회를 추가한다'
    key, title, html = KEY, TITLE, HTML
    new_item_hidden = False

    def add_arguments(self, parser):
        parser.add_argument('--chapter', type=int, default=146)

    def handle(self, *args, **options):
        chapter = Chapter.objects.filter(id=options['chapter'], title='모의고사').first()
        if not chapter:
            raise CommandError('모의고사 챕터를 찾지 못했습니다.')
        item = Item.objects.filter(chapter=chapter, key=self.key).first()
        created = item is None
        if created:
            last = chapter.items.order_by('-number').values_list('number', flat=True).first() or 0
            item = Item(chapter=chapter, key=self.key, number=last + 1, is_hidden=self.new_item_hidden)
        item.title = self.title
        item.item_type = 'objective'
        item.requires_coding = False
        item.answer_code = 'OK'
        item.explain_html = self.html.read_text(encoding='utf-8')
        item.save()
        chapter.content = DESCRIPTION
        chapter.save(update_fields=['content'])
        self.stdout.write(f"{'추가' if created else '갱신'}: item {item.id} (number {item.number})")
