from math import isfinite
from typing import Literal
from urllib.parse import quote

import httpx
from langchain_core.tools import tool


def _weather_data(city: str) -> dict:
    if not city.strip():
        raise ValueError("Please provide a city name.")
    response = httpx.get(
        f"https://wttr.in/{quote(city.strip(), safe='')}",
        params={"format": "j1"},
        timeout=10.0,
        headers={"User-Agent": "weather-agent/1.0"},
    )
    response.raise_for_status()
    return response.json()


@tool
def get_weather(city: str) -> str:
    """Get the current weather for a city. Example: 'London', 'New York', 'Tokyo'."""
    try:
        data = _weather_data(city)
        current = data["current_condition"][0]
        area = data["nearest_area"][0]
        location = area["areaName"][0]["value"]
        country = area["country"][0]["value"]
        return (
            f"Weather in {location}, {country}:\n"
            f"- Condition: {current['weatherDesc'][0]['value']}\n"
            f"- Temperature: {current['temp_C']}°C (feels like {current['FeelsLikeC']}°C)\n"
            f"- Humidity: {current['humidity']}%"
        )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return f"Current weather is unavailable for {city.strip() or 'the requested city'}."


@tool
def get_weather_forecast(city: str, days: int = 3) -> str:
    """Get the daily low and high temperatures for a city for the next 1 to 3 days, including today."""
    if not 1 <= days <= 3:
        return "Choose between 1 and 3 forecast days, including today."
    try:
        forecasts = _weather_data(city)["weather"][:days]
        if not forecasts:
            raise ValueError("No forecast days")
        lines = [f"{day['date']}: {day['mintempC']}–{day['maxtempC']}°C" for day in forecasts]
        return f"Forecast for {city.strip()}:\n" + "\n".join(lines)
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return f"The forecast is unavailable for {city.strip() or 'the requested city'}."


@tool
def convert_temperature(value: float, from_unit: Literal["C", "F"]) -> str:
    """Convert a temperature from Celsius (C) to Fahrenheit or from Fahrenheit (F) to Celsius."""
    if not isfinite(value):
        return "Please provide a finite temperature."
    if from_unit == "C":
        return f"{value:g}°C = {value * 1.8 + 32:.1f}°F"
    return f"{value:g}°F = {(value - 32) / 1.8:.1f}°C"
