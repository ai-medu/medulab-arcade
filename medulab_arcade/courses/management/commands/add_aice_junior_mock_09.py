"""AICE Junior 모의고사 9회(영화 관객 수 예측)를 모의고사 챕터에 넣는다. 다시 실행하면 본문만 갱신한다.

새로 넣을 때는 비공개이고, 관리자가 확인한 뒤 목록 화면에서 공개한다.
문제 데이터(movie_audience.csv)는 media/item_attachments/ 에 따로 올려야 한다.
"""
from . import add_aice_junior_mock_08 as base


class Command(base.Command):
    help = 'AICE Junior 모의고사 9회를 추가한다'
    key = 'junior_07_mock09'
    title = '모의고사 9회 영화 관객 수 예측 (회귀, 연습문제)'
    html = base.HTML.with_name('aice_junior_09.html')
    new_item_hidden = True
