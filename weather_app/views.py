import os
import time
import logging
import requests
import csv
from datetime import timedelta, datetime

from django.shortcuts import render
from django.http import JsonResponse, HttpResponse
from django.core.paginator import Paginator
from django.db.models import Q
from django.utils import timezone
from django.core.cache import cache
from django.db import connection

from .models import WeatherQuery

# Настройка логгера
logger = logging.getLogger(__name__)

# === RATE LIMITING: 30 запросов в минуту на IP ===
def rate_limit_check(request):
    """
    Проверяет, не превышен ли лимит запросов.
    Использует Django cache (in-memory по умолчанию).
    """
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    key = f"rate_limit:{ip}"
    limit = int(os.getenv('RATE_LIMIT_PER_MINUTE', 30))

    requests_count = cache.get(key, 0)

    if requests_count >= limit:
        return False, "Слишком много запросов. Подожди минуту."
    
    cache.set(key, requests_count + 1, timeout=60)  # сбрасывается через 60 сек
    return True, None


# === ГЛАВНАЯ СТРАНИЦА: ввод города + получение погоды ===
def home(request):
    message = None
    weather = None

    if request.method == 'POST':
        # Проверка rate limit
        allowed, error_msg = rate_limit_check(request)
        if not allowed:
            message = error_msg
        else:
            city = request.POST.get('city', '').strip()
            unit = request.POST.get('unit', 'C')

            if not city:
                message = "Введите название города"
            else:
                # === КЭШ: проверяем запрос за последние 5 минут ===
                cache_timeout = int(os.getenv('CACHE_TIMEOUT_SECONDS', 300))
                time_ago = timezone.now() - timedelta(seconds=cache_timeout)
                recent = WeatherQuery.objects.filter(
                    city__iexact=city,
                    timestamp__gte=time_ago
                ).first()  # noqa: E711  ← #noqa как просили в задании

                if recent:
                    # Служим из кэша, но создаём новую запись
                    weather = {
                        'city': recent.city,
                        'temp': recent.temperature,
                        'desc': recent.description,
                        'unit': recent.unit,
                        'from_cache': True,
                    }
                    WeatherQuery.objects.create(
                        city=city,
                        temperature=recent.temperature,
                        description=recent.description,
                        unit=unit,
                        from_cache=True
                    )
                    logger.info(f"Запрос '{city}' обслужен из кэша")
                else:
                    # === ЗАПРОС К API ===
                    api_key = os.getenv('OPENWEATHER_API_KEY')
                    if not api_key:
                        message = "API ключ не настроен"
                    else:
                        start_time = time.time()
                        url = "http://api.openweathermap.org/data/2.5/weather"
                        params = {
                            'q': city,
                            'appid': api_key,
                            'units': 'metric' if unit == 'C' else 'imperial'
                        }
                        try:
                            response = requests.get(url, params=params, timeout=5)
                            latency = round((time.time() - start_time) * 1000, 2)
                            logger.info(f"API запрос: {city}, latency: {latency}ms")

                            if response.status_code == 200:
                                data = response.json()
                                temp = data['main']['temp']
                                desc = data['weather'][0]['description'].capitalize()

                                weather = {
                                    'city': city,
                                    'temp': temp,
                                    'desc': desc,
                                    'unit': unit,
                                    'from_cache': False,
                                }

                                WeatherQuery.objects.create(
                                    city=city,
                                    temperature=temp,
                                    description=desc,
                                    unit=unit,
                                    from_cache=False
                                )
                            else:
                                message = f"Город не найден: {response.status_code}"
                                logger.warning(f"API ошибка: {response.status_code} для {city}")
                        except requests.RequestException as e:
                            message = "Ошибка подключения к API погоды"
                            logger.error(f"API запрос провалился: {e}")

    return render(request, 'home.html', {
        'weather': weather,
        'message': message,
    })


# === ИСТОРИЯ ЗАПРОСОВ: пагинация + фильтры ===
def history(request):
    queries = WeatherQuery.objects.all().order_by('-timestamp')

    # Фильтры
    city_filter = request.GET.get('city', '').strip()
    date_from = request.GET.get('from', '').strip()
    date_to = request.GET.get('to', '').strip()

    if city_filter:
        queries = queries.filter(city__icontains=city_filter)

    if date_from:
        try:
            from_dt = datetime.strptime(date_from, '%Y-%m-%d')
            queries = queries.filter(timestamp__date__gte=from_dt)
        except ValueError:
            pass

    if date_to:
        try:
            to_dt = datetime.strptime(date_to, '%Y-%m-%d')
            queries = queries.filter(timestamp__date__lte=to_dt)
        except ValueError:
            pass

    # Пагинация: 10 записей на страницу
    paginator = Paginator(queries, 10)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'city_filter': city_filter,
        'date_from': date_from,
        'date_to': date_to,
    }
    return render(request, 'history.html', context)


def export_csv(request):
    queries = WeatherQuery.objects.all().order_by('-timestamp')
    city_filter = request.GET.get('city', '').strip()
    date_from = request.GET.get('from', '').strip()
    date_to = request.GET.get('to', '').strip()

    if city_filter:
        queries = queries.filter(city__icontains=city_filter)
    if date_from:
        try:
            from_dt = datetime.strptime(date_from, '%Y-%m-%d')
            queries = queries.filter(timestamp__date__gte=from_dt)
        except ValueError:
            pass
    if date_to:
        try:
            to_dt = datetime.strptime(date_to, '%Y-%m-%d')
            queries = queries.filter(timestamp__date__lte=to_dt)
        except ValueError:
            pass

    response = HttpResponse(
        content_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="weather_history.csv"'},
    )
    response.write('\ufeff')  # BOM для Excel

    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Город', 'Температура', 'Единица', 'Описание', 'Время', 'Из кэша'])

    for q in queries:
        writer.writerow([
            q.city,
            f"{q.temperature:.1f}",
            q.unit,
            q.description,
            q.timestamp.strftime('%d.%m.%Y %H:%M:%S'),
            'Да' if q.from_cache else 'Нет'
        ])

    logger.info("CSV экспорт выполнен")
    return response


# === HEALTH CHECK: БД + API (опционально) ===
def health(request):
    start_time = time.time()
    status = {"status": "ok", "checks": {}}

    # Проверка БД
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        status["checks"]["database"] = "ok"
        logger.info("HEALTH: Проверка БД прошла успешно")
    except Exception as e:
        status["checks"]["database"] = "failed"
        status["status"] = "error"
        logger.error(f"HEALTH: Ошибка БД: {e}")

    # Проверка API (опционально, с таймаутом)
    api_key = os.getenv('OPENWEATHER_API_KEY')
    if api_key:
        try:
            api_start = time.time()
            response = requests.get(
                "http://api.openweathermap.org/data/2.5/weather",
                params={'q': 'London', 'appid': api_key},
                timeout=3
            )
            latency = round((time.time() - api_start) * 1000, 2)
            status["checks"]["api_latency_ms"] = latency
            logger.info(f"HEALTH: API доступен, задержка: {latency}ms")
        except Exception as e:
            status["checks"]["api"] = "unreachable"
            logger.warning(f"HEALTH: API недоступен: {e}")

    status["checks"]["uptime_seconds"] = round(time.time() - start_time, 3)
    return JsonResponse(status)