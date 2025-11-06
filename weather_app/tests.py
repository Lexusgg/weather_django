from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.core.cache import cache  # ← ДОБАВЬ
from datetime import timedelta
from unittest.mock import patch
from .models import WeatherQuery

class WeatherAppTests(TestCase):
    def setUp(self):
        self.client = Client()
        cache.clear()  # ← ОЧИЩАЕМ КЭШ ПЕРЕД КАЖДЫМ ТЕСТОМ
        WeatherQuery.objects.all().delete()  # ← УДАЛЯЕМ ВСЕ ЗАПИСИ

    # === ТЕСТ 1: Кэш работает ===
    @patch('weather_app.views.requests.get')
    def test_cache_returns_previous_data(self, mock_get):
        # Настраиваем мок: первый запрос возвращает данные
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'main': {'temp': 20.0},
            'weather': [{'description': 'Clear'}]
        }

        # Первый запрос — должен вызвать API
        response1 = self.client.post(reverse('home'), {'city': 'Moscow', 'unit': 'C'})
        self.assertEqual(mock_get.call_count, 1)

        # Второй запрос — из кэша
        mock_get.reset_mock()
        response2 = self.client.post(reverse('home'), {'city': 'Moscow', 'unit': 'C'})
        self.assertEqual(mock_get.call_count, 0)

        # Проверяем, что запись с from_cache=True создана
        cached = WeatherQuery.objects.filter(city='Moscow', from_cache=True).exists()
        self.assertTrue(cached)

    # === ТЕСТ 2: Rate limit 429 ===
    def test_rate_limit_returns_429(self):
        # Делаем 30 запросов
        for _ in range(30):
            response = self.client.post(reverse('home'), {'city': 'Moscow', 'unit': 'C'})
            self.assertNotContains(response, "Слишком много запросов")

        # 31-й — должен быть заблокирован
        response = self.client.post(reverse('home'), {'city': 'Moscow', 'unit': 'C'})
        self.assertContains(response, "Слишком много запросов")

    # === ТЕСТ 3: Фильтры + пагинация ===
    def test_history_filter_and_pagination(self):
        base_time = timezone.now()
        for i in range(15):
            WeatherQuery.objects.create(
                city="London" if i % 2 == 0 else "Paris",
                temperature=10.0 + i,
                description="Cloudy",
                unit='C',
                timestamp=base_time - timedelta(minutes=i),
                from_cache=False
            )

        # Фильтр по подстроке
        response = self.client.get(reverse('history'), {'city': 'lon'})
        self.assertContains(response, "London")
        self.assertNotContains(response, "Paris")

        # Пагинация
        response = self.client.get(reverse('history'))
        self.assertContains(response, 'page=2')