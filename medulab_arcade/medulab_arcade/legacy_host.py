"""옛 주소(medulab.steam-making.com)로 들어온 조회 요청을 medulab.kr 로 영구 이동시킨다.

검색 엔진이 두 주소를 같은 사이트의 중복으로 보지 않게 하려는 것이다.
조회(GET/HEAD)만 옮기고, 제출·결제 알림 같은 POST 와 /api/ 는 그대로 둔다.
"""
from django.http import HttpResponsePermanentRedirect

LEGACY_HOSTS = {'medulab.steam-making.com'}
CANONICAL_HOST = 'medulab.kr'


class LegacyHostRedirectMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.META.get('HTTP_HOST', '').split(':')[0].lower()
        if (host in LEGACY_HOSTS and request.method in ('GET', 'HEAD')
                and not request.path.startswith('/api/')):
            return HttpResponsePermanentRedirect(f'https://{CANONICAL_HOST}{request.get_full_path()}')
        return self.get_response(request)