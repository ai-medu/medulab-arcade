from django.core.management.base import BaseCommand

from arcade.fair_crawl import crawl_source
from arcade.models import FairSource


class Command(BaseCommand):
    help = '등록된 수집 링크에서 박람회·축제 정보를 가져옵니다.'

    def handle(self, *args, **options):
        for source in FairSource.objects.filter(is_active=True):
            try:
                added = crawl_source(source)
                self.stdout.write(f'{source.name}: 새로 {added}건')
            except Exception as exc:
                self.stderr.write(f'{source.name}: 실패 - {exc}')
