import csv
import io
import json
import os
import urllib.request
import zipfile
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo

GTFS_URL = "https://mkuran.pl/gtfs/polish_trains.zip"
OUTPUT = "data/trains.json"
TZ = ZoneInfo("Europe/Warsaw")


def download_gtfs():
    print("Pobieranie rozkładu GTFS...")
    request = urllib.request.Request(
        GTFS_URL,
        headers={"User-Agent": "KolejLive/1.0"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return zipfile.ZipFile(io.BytesIO(response.read()))


def read_csv(zf, filename):
    with zf.open(filename) as file:
        text = io.TextIOWrapper(file, encoding="utf-8-sig")
        return list(csv.DictReader(text))


def gtfs_time(value):
    parts = value.split(":")
    seconds = int(parts[0]) * 3600 + int(parts[1]) * 60
    if len(parts) > 2:
        seconds += int(parts[2])
    return seconds


def main():
    now = datetime.now(TZ)
    today = now.date()
    weekday = today.strftime("%A").lower()

    zf = download_gtfs()

    stops = {
        row["stop_id"]: row
        for row in read_csv(zf, "stops.txt")
    }

    routes = {
        row["route_id"]: row
        for row in read_csv(zf, "routes.txt")
    }

    trips = read_csv(zf, "trips.txt")
    stop_times = read_csv(zf, "stop_times.txt")

    agencies = {}
    if "agency.txt" in zf.namelist():
        agencies = {
            row["agency_id"]: row.get("agency_name", "")
            for row in read_csv(zf, "agency.txt")
        }

    calendars = {}
    if "calendar.txt" in zf.namelist():
        for row in read_csv(zf, "calendar.txt"):
            calendars[row["service_id"]] = row

    exceptions = {}
    if "calendar_dates.txt" in zf.namelist():
        for row in read_csv(zf, "calendar_dates.txt"):
            key = (row["service_id"], row["date"])
            exceptions[key] = row["exception_type"]

    active_services = set()

    for service_id, row in calendars.items():
        start = datetime.strptime(row["start_date"], "%Y%m%d").date()
        end = datetime.strptime(row["end_date"], "%Y%m%d").date()

        if start <= today <= end and row.get(weekday) == "1":
            active_services.add(service_id)

    for (service_id, service_date), exception in exceptions.items():
        if service_date == today.strftime("%Y%m%d"):
            if exception == "1":
                active_services.add(service_id)
            elif exception == "2":
                active_services.discard(service_id)

    trips_by_id = {}
    for trip in trips:
        if trip["service_id"] in active_services:
            trips_by_id[trip["trip_id"]] = trip

    times_by_trip = {}

    for stop_time in stop_times:
        trip_id = stop_time["trip_id"]
        if trip_id in trips_by_id:
            times_by_trip.setdefault(trip_id, []).append(stop_time)

    now_seconds = now.hour * 3600 + now.minute * 60 + now.second

    result = []

    for trip_id, trip in trips_by_id.items():
        points = times_by_trip.get(trip_id, [])
        points.sort(key=lambda x: int(x["stop_sequence"]))

        if len(points) < 2:
            continue

        parsed = []

        for point in points:
            stop = stops.get(point["stop_id"])
            if not stop:
                continue

            try:
                lat = float(stop["stop_lat"])
                lon = float(stop["stop_lon"])
                seconds = gtfs_time(
                    point.get("departure_time") or
                    point.get("arrival_time")
                )
            except (ValueError, KeyError):
                continue

            parsed.append({
                "lat": lat,
                "lon": lon,
                "time": seconds,
                "name": stop.get("stop_name", "")
            })

        if len(parsed) < 2:
            continue

        first = parsed[0]
        last = parsed[-1]

        if not (first["time"] <= now_seconds <= last["time"]):
            continue

        current = None

        for index in range(len(parsed) - 1):
            a = parsed[index]
            b = parsed[index + 1]

            if a["time"] <= now_seconds <= b["time"]:
                duration = b["time"] - a["time"]

                if duration <= 0:
                    current = a
                    break

                fraction = (now_seconds - a["time"]) / duration

                current = {
                    "lat": a["lat"] + (b["lat"] - a["lat"]) * fraction,
                    "lon": a["lon"] + (b["lon"] - a["lon"]) * fraction
                }
                break

        if current is None:
            continue

        route = routes.get(trip["route_id"], {})
        agency_id = route.get("agency_id", "")
        agency = agencies.get(agency_id, "Przewoźnik nieznany")

        result.append({
            "number": trip.get("trip_short_name") or trip_id,
            "agency": agency,
            "from": first["name"],
            "to": last["name"],
            "lat": current["lat"],
            "lon": current["lon"],
            "delay": None,
            "type": "Pasażerski"
        })

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print("Zapisano pociągów:", len(result))


if __name__ == "__main__":
    main()
