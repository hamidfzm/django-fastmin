import threading

from django.http import (HttpRequest, HttpResponse, JsonResponse,
                         StreamingHttpResponse)
from django.template import engines
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.decorators import method_decorator
from django.views import View

from django_fastmin import OFFLOAD_SIZE, htmlmin_exempt

PAGE = ('<html><head><title> t </title></head><body>\n'
        '  <p>  hi   there  </p>\n' + '<div>  x  </div>\n' * 200 +
        '</body></html>')
BIG = '<html><body>' + '<div>  x  </div>\n' * (OFFLOAD_SIZE // 10) + '</body>'

# threads that ran a view, so tests can see whether one ran on the loop
threads: set[int] = set()


def index(request: HttpRequest) -> HttpResponse:
    threads.add(threading.get_ident())
    return HttpResponse(PAGE)


async def aindex(request: HttpRequest) -> HttpResponse:
    threads.add(threading.get_ident())
    return HttpResponse(PAGE)


def cached(request: HttpRequest) -> HttpResponse:
    return HttpResponse(PAGE)


async def big(request: HttpRequest) -> HttpResponse:
    return HttpResponse(BIG)


@htmlmin_exempt
def exempt(request: HttpRequest) -> HttpResponse:
    return HttpResponse(PAGE)


@htmlmin_exempt
async def aexempt(request: HttpRequest) -> HttpResponse:
    return HttpResponse(PAGE)


@method_decorator(htmlmin_exempt, name='dispatch')
class ExemptView(View):
    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(PAGE)


def stream(request: HttpRequest) -> StreamingHttpResponse:
    return StreamingHttpResponse(iter([PAGE[:100], PAGE[100:]]),
                                 content_type='text/html')


def json(request: HttpRequest) -> JsonResponse:
    return JsonResponse({'a': '<p>  x  </p>'})


def latin(request: HttpRequest) -> HttpResponse:
    return HttpResponse(PAGE.encode('latin-1'),
                        content_type='text/html; charset=iso-8859-1')


def template(request: HttpRequest) -> TemplateResponse:
    return TemplateResponse(request, engines['django'].from_string(PAGE))


def preset_length(request: HttpRequest) -> HttpResponse:
    response = HttpResponse(PAGE)
    response['Content-Length'] = str(len(PAGE))
    return response


def partial(request: HttpRequest) -> HttpResponse:
    return HttpResponse(PAGE[:50], status=206)


def encoded(request: HttpRequest) -> HttpResponse:
    response = HttpResponse(PAGE)
    response['Content-Encoding'] = 'br'
    return response


urlpatterns = [
    path('', index),
    path('async', aindex),
    path('big', big),
    path('cached', cached),
    path('exempt', exempt),
    path('async-exempt', aexempt),
    path('exempt-view', ExemptView.as_view()),
    path('stream', stream),
    path('json', json),
    path('latin', latin),
    path('template', template),
    path('preset-length', preset_length),
    path('partial', partial),
    path('encoded', encoded),
]
