import asyncio
import gzip
import inspect
import logging
import threading
from typing import Any

from django.core.exceptions import ImproperlyConfigured, MiddlewareNotUsed
from django.http import HttpRequest, HttpResponse
from django.test import AsyncClient, Client, override_settings
import fastmin
import pytest

from django_fastmin import HtmlMinMiddleware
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


@pytest.mark.parametrize('options', [{'nope': True}, {'minify_css': 'yes'}])
def test_bad_options_fail_at_startup(options: dict[str, Any]) -> None:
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
