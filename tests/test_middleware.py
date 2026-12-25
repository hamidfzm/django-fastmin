import asyncio
import gzip
import inspect
import logging
import threading
from time import perf_counter
from typing import Any

from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured, MiddlewareNotUsed
from django.http import HttpRequest, HttpResponse
from django.test import AsyncClient, Client, override_settings
import fastmin
import pytest

import django_fastmin
from django_fastmin import OFFLOAD_SIZE, HtmlMinMiddleware, is_utf8
from tests import urls
from tests.urls import BIG, PAGE

MINIFIED = fastmin.minify_html(PAGE, minify_css=True).encode()


def get(path: str, **headers: str) -> Any:
    return Client().get(path, headers=headers)


def test_minifies_and_sets_content_length() -> None:
    r = get('/')
    assert r.content == MINIFIED
    assert r['Content-Length'] == str(len(MINIFIED))


def test_etag_matches_the_minified_body() -> None:
    r = get('/')
    assert get('/', if_none_match=r['ETag']).status_code == 304


def test_minified_before_gzip() -> None:
    r = get('/', accept_encoding='gzip')
    assert r['Content-Encoding'] == 'gzip'
    assert gzip.decompress(r.content) == MINIFIED


def test_template_response() -> None:
    assert get('/template').content == MINIFIED


def test_fixes_a_preset_content_length() -> None:
    r = get('/preset-length')
    assert r.content == MINIFIED
    assert r['Content-Length'] == str(len(MINIFIED))


@pytest.mark.parametrize('path', ['/exempt', '/exempt-view'])
def test_exempt_views(path: str) -> None:
    assert get(path).content == PAGE.encode()


def test_exempt_keeps_async_views_async() -> None:
    assert inspect.iscoroutinefunction(urls.aexempt)
    assert asyncio.run(AsyncClient().get('/async-exempt')).content == (
        PAGE.encode())


def test_leaves_other_responses_alone() -> None:
    r = get('/stream')
    assert b''.join(r.streaming_content) == PAGE.encode()
    assert get('/json').json() == {'a': '<p>  x  </p>'}
    assert get('/latin').content == PAGE.encode('latin-1')
    assert get('/partial').content == PAGE[:50].encode()
    assert get('/encoded').content == PAGE.encode()


def test_async_view_runs_on_the_event_loop() -> None:
    async def run() -> tuple[bytes, bool]:
        urls.threads.clear()
        r = await AsyncClient().get('/async')
        return r.content, urls.threads == {threading.get_ident()}

    content, on_loop = asyncio.run(run())
    assert content == MINIFIED
    assert on_loop


def test_middleware_stays_on_the_event_loop(
        monkeypatch: pytest.MonkeyPatch) -> None:
    # Django runs sync middleware hooks in a worker thread under ASGI
    adapted: list[str] = []

    def spy(func: Any, *args: Any, **kwargs: Any) -> Any:
        adapted.append(getattr(func, '__qualname__', ''))
        return sync_to_async(func, *args, **kwargs)

    monkeypatch.setattr('django.core.handlers.base.sync_to_async', spy)
    assert asyncio.run(AsyncClient().get('/async')).content == MINIFIED
    assert not [name for name in adapted if 'HtmlMin' in name]


CACHED = [
    'django.middleware.cache.UpdateCacheMiddleware',
    'django.middleware.gzip.GZipMiddleware',
    'django.middleware.http.ConditionalGetMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.cache.FetchFromCacheMiddleware',
    'django_fastmin.HtmlMinMiddleware',
]


@override_settings(MIDDLEWARE=CACHED, CACHE_MIDDLEWARE_SECONDS=60)
def test_below_the_cache() -> None:
    for _ in range(2):  # the second response comes from the cache
        assert get('/cached').content == MINIFIED
        r = get('/exempt')
        assert r.content == PAGE.encode()
        assert get('/exempt', if_none_match=r['ETag']).status_code == 304


def test_sync_view_under_asgi() -> None:
    assert asyncio.run(AsyncClient().get('/')).content == MINIFIED


def test_big_page_under_asgi() -> None:
    r = asyncio.run(AsyncClient().get('/big'))
    assert r.content == fastmin.minify_html(BIG, minify_css=True).encode()


def test_failure_serves_the_page_unminified(
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    def fail(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError('boom')

    middleware = HtmlMinMiddleware(urls.index)
    monkeypatch.setattr(fastmin, 'minify_html', fail)
    request = HttpRequest()
    request.path = '/page'
    with caplog.at_level(logging.WARNING, 'django_fastmin'):
        r = middleware(request)
    assert r.status_code == 200 and r.content == PAGE.encode()
    assert 'minification failed for /page' in caplog.text


def view(request: HttpRequest) -> HttpResponse:
    return HttpResponse('<p>  a  </p><!-- c -->')


def test_options() -> None:
    with override_settings(MINIFY_HTML_OPTIONS={'keep_comments': True}):
        r = HtmlMinMiddleware(view)(HttpRequest())
    assert r.content == b'<p>a</p><!-- c -->'


@pytest.mark.parametrize('options', [
    {'nope': True}, {'minify_css': 'yes'}, None, ['minify_js']])
def test_bad_options_fail_at_startup(options: Any) -> None:
    with override_settings(MINIFY_HTML_OPTIONS=options):
        with pytest.raises(ImproperlyConfigured, match='MINIFY_HTML_OPTIONS'):
            HtmlMinMiddleware(view)


@pytest.mark.parametrize('overrides', [
    {'MINIFY_HTML': False},
    {'DEBUG': True},
])
def test_off(overrides: dict[str, bool]) -> None:
    with override_settings(**overrides):
        with pytest.raises(MiddlewareNotUsed):
            HtmlMinMiddleware(view)


def test_on_in_debug_when_asked() -> None:
    with override_settings(DEBUG=True, MINIFY_HTML=True):
        assert HtmlMinMiddleware(view)(HttpRequest()).content == b'<p>a'


def serve(body: bytes, content_type: str, **kwargs: Any) -> Any:
    def page(request: HttpRequest) -> HttpResponse:
        response = HttpResponse(body, content_type=content_type, **kwargs)
        response['Content-Length'] = str(len(body))
        return response

    return HtmlMinMiddleware(page)(HttpRequest())


def aserve(body: bytes, content_type: str) -> Any:
    async def page(request: HttpRequest) -> HttpResponse:
        return HttpResponse(body, content_type=content_type)

    return asyncio.run(HtmlMinMiddleware(page)(HttpRequest()))


ENTITY = '<p>  &copy; caf\xe9  </p>'


@pytest.mark.parametrize('content_type', [
    'text/html; charset=utf-8',
    'text/html;charset=UTF-8',
    'text/html; charset="utf-8"',
    'text/html; charset=utf8',
    'Text/HTML; charset=utf-8; profile=x',
])
def test_declared_utf8_keeps_its_header(content_type: str) -> None:
    r = serve(ENTITY.encode(), content_type)
    assert r.content == '<p>\xa9 caf\xe9'.encode()
    assert r['Content-Type'] == content_type


@pytest.mark.parametrize('content_type, expected', [
    ('text/html', 'text/html; charset=utf-8'),
    ('text/html;', 'text/html; charset=utf-8;'),
    ('Text/HTML; profile=x', 'Text/HTML; charset=utf-8; profile=x'),
])
def test_undeclared_page_is_minified_as_utf8(
        content_type: str, expected: str) -> None:
    # fastmin writes entities as UTF-8, which browsers must be told
    for r in (serve(ENTITY.encode(), content_type),
              serve(ENTITY.encode(), content_type, charset='utf-8'),
              aserve(ENTITY.encode(), content_type)):
        assert r.content == '<p>\xa9 caf\xe9'.encode()
        assert r['Content-Type'] == expected


@pytest.mark.parametrize('content_type, charset', [
    ('text/html; charset=iso-8859-1', None),
    ('text/html; charset=iso-8859-1', 'utf-8'),
    ('text/html; charset = iso-8859-1', None),
    ('text/html', 'iso-8859-1'),
])
def test_page_in_another_charset_untouched(
        content_type: str, charset: str | None) -> None:
    r = serve(b'<p>  &copy;  </p>', content_type, charset=charset)
    assert r.content == b'<p>  &copy;  </p>'
    assert r['Content-Type'] == content_type


@override_settings(DEFAULT_CHARSET='iso-8859-1')
def test_undeclared_page_with_another_default_charset_untouched() -> None:
    r = serve(b'<p>  &copy;  </p>', 'text/html')
    assert r.content == b'<p>  &copy;  </p>'
    assert r['Content-Type'] == 'text/html'


@pytest.mark.parametrize('body', [
    ENTITY.encode('latin-1'),
    '<meta charset="iso-2022-jp"><p>  \u65e5\u672c  '.encode('iso-2022-jp'),
    b'<title>' + b'x' * OFFLOAD_SIZE + b'</title><meta http-equiv='
    b'"Content-Type" content="text/html; charset=Shift_JIS"><p>  &copy;  </p>',
    b'<META CHARSET=windows-1252><p>  &copy;  </p>',
    '<p>  \u65e5\u672c  '.encode('iso-2022-jp'),
], ids=['not-utf8', 'meta-charset', 'late-meta-http-equiv', 'upper-case-meta',
        'escape-coded'])
def test_undeclared_page_not_in_utf8_untouched(
        body: bytes, caplog: pytest.LogCaptureFixture) -> None:
    # labelling it UTF-8 would override the charset the page is in
    for r in (serve(body, 'text/html'), aserve(body, 'text/html')):
        assert r.content == body
        assert r['Content-Type'] == 'text/html'
    assert serve(body, 'text/html')['Content-Length'] == str(len(body))
    assert not caplog.records


def test_declared_page_is_minified_whatever_its_body_says() -> None:
    # the header already overrides a <meta> tag
    r = serve(b'<meta charset="gbk"><p>  \x1b  </p>',
              'text/html; charset=utf-8')
    assert r.content.endswith(b'<p>\x1b')


def test_big_undeclared_page_is_handled_off_the_event_loop(
        monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[int] = []

    def spy(func: Any) -> Any:
        def run(*args: Any, **kwargs: Any) -> Any:
            threads.append(threading.get_ident())
            return func(*args, **kwargs)
        return run

    async def page(request: HttpRequest) -> HttpResponse:
        return HttpResponse(BIG, content_type='text/html')

    async def run() -> None:
        threads.append(threading.get_ident())
        await middleware(HttpRequest())

    middleware = HtmlMinMiddleware(page)
    monkeypatch.setattr(django_fastmin, 'is_utf8', spy(is_utf8))
    monkeypatch.setattr(fastmin, 'minify_html', spy(fastmin.minify_html))
    asyncio.run(run())
    loop, check, minify = threads
    assert loop not in (check, minify)


def test_undeclared_page_with_utf8_meta_is_minified() -> None:
    r = serve(b'<meta charset="UTF-8"><p>  a  </p>', 'text/html')
    assert r.content.endswith(b'<p>a')
    assert r['Content-Type'] == 'text/html; charset=utf-8'


def test_undeclared_page_that_fails_keeps_its_header(
        monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> bytes:
        raise RuntimeError('boom')

    middleware = HtmlMinMiddleware(
        lambda request: HttpResponse(PAGE, content_type='text/html'))
    monkeypatch.setattr(fastmin, 'minify_html', fail)
    r = middleware(HttpRequest())
    assert r.content == PAGE.encode()
    assert r['Content-Type'] == 'text/html'


def test_charset_search_is_linear() -> None:
    # a run of spaces after charset= once took seconds for 31 KB
    body = b'<meta charset=' + b' ' * 32000 + b'<p>'
    start = perf_counter()
    serve(body, 'text/html')
    assert perf_counter() - start < 1
