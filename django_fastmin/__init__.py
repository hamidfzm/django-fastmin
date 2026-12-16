"""Minify Django's HTML responses with fastmin."""
import asyncio
from collections.abc import Callable
import logging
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
        options = {
            'minify_css': True,
            **getattr(settings, 'MINIFY_HTML_OPTIONS', {}),
        }
        try:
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
            self.replace(response, self.minify(request, response.content))
        return response

    async def __acall__(self, request: HttpRequest) -> HttpResponseBase:
        response = await self.get_response(request)
        if self.minifiable(request, response):
            body = response.content
            if len(body) >= OFFLOAD_SIZE:
                html = await asyncio.to_thread(self.minify, request, body)
            else:
                html = self.minify(request, body)
            self.replace(response, html)
        return response  # type: ignore[no-any-return]

    def process_view(self, request: HttpRequest, view: Any,
                     args: Any, kwargs: Any) -> None:
        if getattr(view, 'htmlmin_exempt', False):
            request.htmlmin_exempt = True  # type: ignore[attr-defined]

    @staticmethod
    def minifiable(request: HttpRequest, response: HttpResponseBase) -> bool:
        ctype = response.get('Content-Type', '').partition(';')[0]
        # streamed bodies are never buffered; an encoded body is not HTML
        # until decoded; a 206 body is a byte range of the original
        return (isinstance(response, HttpResponse)
                and ctype.strip().lower() == 'text/html'
                and response.charset.lower() in ('utf-8', 'utf8')
                and not response.has_header('Content-Encoding')
                and response.status_code not in (204, 206, 304)
                and not getattr(request, 'htmlmin_exempt', False))

    def minify(self, request: HttpRequest, body: bytes) -> bytes | None:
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
        if response.has_header('Content-Length'):
            response['Content-Length'] = str(len(html))
