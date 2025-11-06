from django.db import models
from django.utils import timezone

class WeatherQuery(models.Model):
    city = models.CharField(max_length=100)
    timestamp = models.DateTimeField(default=timezone.now)
    temperature = models.FloatField()
    description = models.CharField(max_length=200)
    unit = models.CharField(max_length=1, choices=[('C', 'Celsius'), ('F', 'Fahrenheit')], default='C')
    from_cache = models.BooleanField(default=False)  # ← флаг кэша

    def __str__(self):
        return f"{self.city} - {self.temperature}°{self.unit} ({self.timestamp.strftime('%Y-%m-%d %H:%M')})"

    class Meta:
        indexes = [
            models.Index(fields=['city']),  # для фильтрации
            models.Index(fields=['timestamp']),
        ]