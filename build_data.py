import csv
import io
import json
import math
import os
import urllib.request
import zipfile
from datetime import datetime
from zoneinfo import ZoneInfo

GTFS_URL = "https://gtfs.kasznia.net/static/polish-trains.zip"
GTFS_FILE = "data/polish-trains.zip"
OUTPUT = "data/trains.json"
TZ = ZoneInfo("Europe/Warsaw")


def download_gtfs():
    os.makedirs("data", exist_ok=True)

    if os.path.exists(GTFS_FILE):
        print("Używam zapisanej paczki GTFS...")
        return zipfile.ZipFile(GTFS_FILE)

    print("Pobieranie dużej paczki GTFS z geometrią tras...")

    request = urllib.request.Request(
        GTFS_URL,
        headers={"User-Agent": "KolejLive/1.0"}
    )

    with urllib.request.urlopen(request, timeout=600) as response:
        with open(GTFS_FILE, "wb") as file:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                file.write(chunk)

    return zipfile.ZipFile(GTFS_FILE)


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


def distance(a, b):
    lat = (a["lat"] + b["lat"]) / 2
    x = (a["lon"] - b["lon"]) * math.cos(math.radians(lat))
    y = a["lat"] - b["lat"]
    return math.sqrt(x * x + y * y)


def nearest_index(shape, stop):
    return min(
        range(len(shape)),
        key=lambda i: distance(shape[i], stop)
    )


def point_on_shape(shape, start, end, fraction):
    if start <= end:
        segment = shape[start:end + 1]
    else:
        segment = list(reversed(shape[end:start + 1]))

    if len(segment) < 2:
        return None

    lengths = [
        distance(segment[i], segment[i + 1])
        for i in range(len(segment) - 1)
    ]

    total = sum(lengths)

    if total == 0:
        return segment[0]

    target = total * max(0, min(1, fraction))
    travelled = 0

    for i, length in enumerate(lengths):
        if travelled + length >= target:
            part = 0 if length == 0 else (target - travelled) / length

            return {
                "lat": segment[i]["lat"] +
                       (segment[i + 1]["lat"] - segment[i]["lat"]) * part,
                "lon": segment[i]["lon"] +
                       (segment[i + 1]["lon"] - segment[i]["lon"]) * part
            }

        travelled += length

    return segment[-1]


def main():
    now = datetime.now(TZ)
    today = now.date()
    weekday = today.strftime("%A").lower()
    now_seconds = now.hour * 3600 + now.minute * 60 + now.second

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
            exceptions[(row["service_id"], row["date"])] = row["exception_type"]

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

    trips_by_id = {
        trip["trip_id"]: trip
        for trip in trips
        if trip["service_id"] in active_services
    }

    times_by_trip = {}

    for row in stop_times:
        trip_id = row["trip_id"]

        if trip_id in trips_by_id:
            times_by_trip.setdefault(trip_id, []).append(row)

    parsed_trips = {}
    needed_shapes = set()

    for trip_id, trip in trips_by_id.items():
        points = times_by_trip.get(trip_id, [])
        points.sort(key=lambda x: int(x["stop_sequence"]))

        parsed = []

        for point in points:
            stop = stops.get(point["stop_id"])

            if not stop:
                continue

            try:
                lat = float(stop["stop_lat"])
                lon = float(stop["stop_lon"])

                raw_time = (
                    point.get("departure_time") or
                    point.get("arrival_time")
                )

                seconds = gtfs_time(raw_time)

            except (ValueError, KeyError, TypeError):
                continue

            parsed.append({
                "lat": lat,
                "lon": lon,
                "time": seconds,
                "name": stop.get("stop_name", "")
            })

        if len(parsed) < 2:
            continue

        if not (parsed[0]["time"] <= now_seconds <= parsed[-1]["time"]):
            continue

        shape_id = trip.get("shape_id", "")

        if shape_id:
            needed_shapes.add(shape_id)

        parsed_trips[trip_id] = {
            "trip": trip,
            "points": parsed,
            "shape_id": shape_id
        }

    if "shapes.txt" not in zf.namelist():
        raise RuntimeError("Brak shapes.txt w pobranym GTFS.")

    print("Pobieranie geometrii potrzebnych tras...")

    shapes = {}

    with zf.open("shapes.txt") as file:
        text = io.TextIOWrapper(file, encoding="utf-8-sig")
        reader = csv.DictReader(text)

        for row in reader:
            shape_id = row["shape_id"]

            if shape_id not in needed_shapes:
                continue

            try:
                shapes.setdefault(shape_id, []).append((
                    int(row["shape_pt_sequence"]),
                    {
                        "lat": float(row["shape_pt_lat"]),
                        "lon": float(row["shape_pt_lon"])
                    }
                ))
            except (ValueError, KeyError):
                continue

    for shape_id in shapes:
        shapes[shape_id].sort(key=lambda item: item[0])
        shapes[shape_id] = [item[1] for item in shapes[shape_id]]

    result = []

    for trip_id, item in parsed_trips.items():
        shape = shapes.get(item["shape_id"])

        if not shape or len(shape) < 2:
            continue

        points = item["points"]
        current = None

        for i in range(len(points) - 1):
            a = points[i]
            b = points[i + 1]

            if a["time"] <= now_seconds <= b["time"]:
                duration = b["time"] - a["time"]

                if duration <= 0:
                    continue

                fraction = (now_seconds - a["time"]) / duration

                start_index = nearest_index(shape, a)
                end_index = nearest_index(shape, b)

                current = point_on_shape(
                    shape,
                    start_index,
                    end_index,
                    fraction
                )

                break

        if current is None:
            continue

        trip = item["trip"]
        route = routes.get(trip["route_id"], {})
        agency_id = route.get("agency_id", "")
        agency = agencies.get(agency_id, "Przewoźnik nieznany")

        result.append({
            "number": trip.get("trip_short_name") or trip_id,
            "agency": agency,
            "from": points[0]["name"],
            "to": points[-1]["name"],
            "lat": current["lat"],
            "lon": current["lon"],
            "delay": None,
            "type": "Pasażerski"
        })

    os.makedirs("data", exist_ok=True)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    print("Zapisano pociągów na przebiegach tras:", len(result))


if __name__ == "__main__":
    main()
