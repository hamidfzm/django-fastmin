"""Minify Django's HTML responses with fastmin."""
import asyncio
from collections.abc import Callable
import logging
import re
from typing import Any, TypeVar

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, MiddlewareNotUsed
from django.http import HttpRequest, HttpResponse, HttpResponseBase
import fastmin

__all__ = ['HtmlMinMiddleware', 'htmlmin_exempt']

F = TypeVar('F', bound=Callable[..., Any])

log = logging.getLogger('django_fastmin')

# Bodies this big are minified in a worker thread under ASGI, so they do not
# hold up the event loop (fastmin releases the GIL while it works).
OFFLOAD_SIZE = 64 * 1024

META_CHARSET = re.compile(
    rb'<meta[^<>]*charset\s*=\s*(?:["\']\s*)?([^\s"\'/<>;]+)', re.I)


def declared_charset(response: HttpResponseBase) -> str | None:
    """The charset in the Content-Type, which is all a browser sees."""
    # not response.charset: that falls back to DEFAULT_CHARSET
    for param in response.get('Content-Type', '').split(';')[1:]:
        name, _, value = param.partition('=')
        if name.strip().lower() == 'charset':
            return value.strip().strip('"').lower()
    return None


def is_utf8(body: bytes) -> bool:
    """Whether a page sent without a charset can be labelled UTF-8."""
    if b'\x1b' in body:
        return False  # ISO-2022-JP: escape codes that pass for ASCII
    # a charset in the header would override the one the page names
    if any(name.lower() not in (b'utf-8', b'utf8')
           for name in META_CHARSET.findall(body)):
        return False
    try:
        body.decode()
    except UnicodeDecodeError:
        return False
    return True


def htmlmin_exempt(view: F) -> F:
    """Mark a view so its responses are served unminified."""
    # an attribute, not a wrapper, so an async view stays async
    view.htmlmin_exempt = True  # type: ignore[attr-defined]
    return view


class HtmlMinMiddleware:
    """Minify ``text/html`` UTF-8 responses.

    On unless ``MINIFY_HTML`` is false (default: ``not DEBUG``). Options for
    ``fastmin.minify_html`` come from ``MINIFY_HTML_OPTIONS``.
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Callable[[HttpRequest], Any]) -> None:
        if not getattr(settings, 'MINIFY_HTML', not settings.DEBUG):
            raise MiddlewareNotUsed
        try:
            options = {
                'minify_css': True,
                **getattr(settings, 'MINIFY_HTML_OPTIONS', {}),
            }
            fastmin.minify_html(b'', **options)
        except TypeError as e:
            raise ImproperlyConfigured(f'MINIFY_HTML_OPTIONS: {e}') from None
        self.options = options
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if self.is_async:
            return self.__acall__(request)
        response = self.get_response(request)
        if self.minifiable(request, response):
            self.replace(response, self.minify(request, response))
        return response

    async def __acall__(self, request: HttpRequest) -> HttpResponseBase:
        response = await self.get_response(request)
        if self.minifiable(request, response):
            if len(response.content) >= OFFLOAD_SIZE:
                html = await asyncio.to_thread(self.minify, request, response)
            else:
                html = self.minify(request, response)
            self.replace(response, html)
        return response  # type: ignore[no-any-return]

    @staticmethod
    def minifiable(request: HttpRequest, response: HttpResponseBase) -> bool:
        ctype = response.get('Content-Type', '').partition(';')[0]
        # read from the resolved view, not in process_view: Django runs a
        # sync process_view in a worker thread under ASGI
        view = getattr(request.resolver_match, 'func', None)
        # streamed bodies are never buffered; an encoded body is not HTML
        # until decoded; a 206 body is a byte range of the original
        return (isinstance(response, HttpResponse)
                and ctype.strip().lower() == 'text/html'
                and response.charset.lower() in ('utf-8', 'utf8')
                and declared_charset(response) in (None, 'utf-8', 'utf8')
                and not response.has_header('Content-Encoding')
                and response.status_code not in (204, 206, 304)
                and not getattr(view, 'htmlmin_exempt', False))

    def minify(self, request: HttpRequest,
               response: HttpResponse) -> bytes | None:
        """The minified body, or None to serve the response as it is."""
        body = response.content
        if declared_charset(response) is None and not is_utf8(body):
            return None
        try:
            return fastmin.minify_html(body, **self.options)
        except Exception:
            # best effort: never turn a page into a 500
            log.warning('minification failed for %s, serving it unminified',
                        request.path, exc_info=True)
            return None

    @staticmethod
    def replace(response: HttpResponse, html: bytes | None) -> None:
        if html is None:
            return
        response.content = html
        if declared_charset(response) is None:
            # undeclared, browsers would guess windows-1252
            kind, sep, rest = response['Content-Type'].partition(';')
            response['Content-Type'] = f'{kind}; charset=utf-8{sep}{rest}'
        if response.has_header('Content-Length'):
            response['Content-Length'] = str(len(html))
