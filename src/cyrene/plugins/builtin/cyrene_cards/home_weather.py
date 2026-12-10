"""Collect structured weather evidence for the home card before invoking the agent."""
import asyncio
from datetime import datetime, timedelta, timezone
import logging

import httpx

from cyrene.core.plugin.scopes import application_plugin_service

logger = logging.getLogger(__name__)

_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_OPEN_METEO_TIMEOUT_SECONDS = 12
_SEARCH_FALLBACK_TIMEOUT_SECONDS = 25

_WMO_WEATHER = {
    0: ("clear", "晴"),
    1: ("partly_cloudy", "大部晴朗"),
    2: ("partly_cloudy", "多云"),
    3: ("cloudy", "阴"),
    45: ("fog", "雾"),
    48: ("fog", "冻雾"),
    51: ("rain", "毛毛雨"),
    53: ("rain", "小雨"),
    55: ("rain", "细雨"),
    56: ("rain", "冻毛毛雨"),
    57: ("rain", "冻雨"),
    61: ("rain", "小雨"),
    63: ("rain", "中雨"),
    65: ("rain", "大雨"),
    66: ("rain", "冻雨"),
    67: ("rain", "强冻雨"),
    71: ("snow", "小雪"),
    73: ("snow", "中雪"),
    75: ("snow", "大雪"),
    77: ("snow", "雪粒"),
    80: ("rain", "阵雨"),
    81: ("rain", "中阵雨"),
    82: ("rain", "强阵雨"),
    85: ("snow", "阵雪"),
    86: ("snow", "强阵雪"),
    95: ("storm", "雷阵雨"),
    96: ("storm", "雷雨夹雹"),
    99: ("storm", "强雷雨夹雹"),
}


def _overview_location(cards):
    for card in cards:
        if card["spec"].get("home_kind") != "overview":
            continue
        for block in card["spec"].get("blocks", []):
            if block.get("type") in {"weather", "weather_observation"} and block.get("location"):
                return block["location"].strip()
            if block.get("type") == "text":
                place, separator, status = block.get("text", "").partition(" · ")
                if separator and (block.get("block_id") == "home_weather_status" or status == "天气暂缺"):
                    return place.strip()
    return ""


def _map_wmo(weather_code, is_day):
    try:
        code = int(weather_code)
    except (TypeError, ValueError):
        return None, None
    mapped = _WMO_WEATHER.get(code)
    if mapped is None:
        return None, None
    condition_code, label = mapped
    if condition_code == "clear" and is_day == 0:
        condition_code = "night"
    return condition_code, label


def _iso_with_offset(raw_time, utc_offset_seconds):
    if not raw_time:
        return ""
    try:
        stamp = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if stamp.tzinfo is None:
        offset = timezone(timedelta(seconds=int(utc_offset_seconds or 0)))
        stamp = stamp.replace(tzinfo=offset)
    return stamp.isoformat()


def _build_forecast_summary(daily):
    if not isinstance(daily, dict):
        return []
    dates = daily.get("time") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    rain_probs = daily.get("precipitation_probability_max") or []
    codes = daily.get("weather_code") or []
    summary = []
    for idx, day in enumerate(dates[:2]):
        entry = {"date": day}
        if idx < len(lows) and lows[idx] is not None:
            entry["low_c"] = round(float(lows[idx]), 1)
        if idx < len(highs) and highs[idx] is not None:
            entry["high_c"] = round(float(highs[idx]), 1)
        if idx < len(rain_probs) and rain_probs[idx] is not None:
            entry["rain_prob_max_pct"] = int(round(float(rain_probs[idx])))
        if idx < len(codes) and codes[idx] is not None:
            _, label = _map_wmo(codes[idx], 1)
            if label:
                entry["condition"] = label
        summary.append(entry)
    return summary


async def fetch_open_meteo(location):
    """Return a structured observation + short forecast from Open-Meteo, or None."""
    async with asyncio.timeout(_OPEN_METEO_TIMEOUT_SECONDS):
        async with httpx.AsyncClient(timeout=_OPEN_METEO_TIMEOUT_SECONDS, follow_redirects=True) as client:
            geo_resp = await client.get(
                _GEOCODE_URL,
                params={"name": location, "count": 1, "language": "zh", "format": "json"},
            )
            geo_resp.raise_for_status()
            results = (geo_resp.json() or {}).get("results") or []
            if not results:
                return None
            place = results[0]
            lat, lon = place.get("latitude"), place.get("longitude")
            if lat is None or lon is None:
                return None

            fc_resp = await client.get(
                _FORECAST_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "timezone": "auto",
                    "forecast_days": 2,
                    "current": "temperature_2m,weather_code,is_day",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
                },
            )
            fc_resp.raise_for_status()
            payload = fc_resp.json() or {}

    current = payload.get("current") or {}
    updated_at = _iso_with_offset(current.get("time"), payload.get("utc_offset_seconds"))
    temp_raw = current.get("temperature_2m")
    temperature_c = round(float(temp_raw), 1) if temp_raw is not None else None
    condition_code, condition_label = _map_wmo(current.get("weather_code"), current.get("is_day"))
    if not updated_at or (temperature_c is None and condition_code is None):
        return None

    observation = {
        "location": location,
        "temperature_c": temperature_c,
        "condition_code": condition_code,
        "source": "Open-Meteo",
        "updated_at": updated_at,
    }
    if condition_label and condition_code is not None:
        observation["condition_label"] = condition_label

    daily = payload.get("daily") or {}
    lows = daily.get("temperature_2m_min") or []
    highs = daily.get("temperature_2m_max") or []
    if lows and highs and lows[0] is not None and highs[0] is not None:
        low_v, high_v = round(float(lows[0]), 1), round(float(highs[0]), 1)
        if low_v <= high_v:
            observation["range_c"] = {"low": low_v, "high": high_v}

    result = {"location": location, "status": "observation", "observation": observation}
    forecast = _build_forecast_summary(daily)
    if forecast:
        result["forecast_summary"] = forecast
    return result


async def weather_snapshot(cards):
    location = _overview_location(cards)
    snapshot = {"location": location, "status": "unavailable"}
    if not location:
        return snapshot

    try:
        structured = await fetch_open_meteo(location)
        if structured:
            return structured
    except Exception:
        logger.warning("Open-Meteo home weather lookup failed; falling back to web search", exc_info=True)

    search = application_plugin_service("web_search")
    if search is None:
        return snapshot
    try:
        async with asyncio.timeout(_SEARCH_FALLBACK_TIMEOUT_SECONDS):
            evidence = await search.search(
                f"{location} current local weather temperature latest observation time and source",
                detail="preview", max_results=2,
            )
    except Exception:
        logger.warning("Home weather search unavailable", exc_info=True)
        return snapshot
    if evidence.strip():
        snapshot.update(status="search_results", evidence=evidence[:6000])
    return snapshot
