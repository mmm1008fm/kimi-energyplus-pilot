"""Pinned EnergyPlus inputs, controlled faults, and weather-period verification."""

import copy
import hashlib
import json
import math
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from urllib.request import urlopen

REV = "ed759b17eef57ce5c55f8963e4b4e209f405158e"
RAW = f"https://raw.githubusercontent.com/NatLabRockies/EnergyPlus/{REV}"
WEATHER = "USA_IL_Chicago-OHare.Intl.AP.725300_TMY3.epw"
DUAL = "ThermostatSetpoint:DualSetpoint"
HEAT = "heating_setpoint_temperature_schedule_name"
COOL = "cooling_setpoint_temperature_schedule_name"
SPM = "SetpointManager:Scheduled"
SPM_FIELD = "schedule_name"
AMBIENT = "SWHSys1 Water Heater Ambient Temperature Schedule Name"
# Each fault redirects one existing thermostat edge to an existing temperature schedule.
CASES = [
    ("SmallOffice", "c64da7aaf4c36dcea5f36a828a4150580fafc14c", "Perimeter_ZN_1", HEAT, AMBIENT),
    ("FullServiceRestaurant", "65dc3b226a4c14d14d45897a479d5ef0d60a9ce6", "Dining", HEAT, "HTGSETP_KITCHEN_SCH"),
    ("MediumOffice", "d9c24120f877e1c4ab562076eab6998b38c523b3", "Perimeter_top_ZN_3", HEAT, "Seasonal-Reset-Supply-Air-Temp-Sch"),
    ("Warehouse", "b47d7199516cfefe99f8cb3728d9ce409d44fcbe", "Office", HEAT, "HTGSETP_BulkStorage_SCH"),
    ("QuickServiceRestaurant", "b4f22a812ad29780b1aef5bc7b5b24dab2091081", "Kitchen", COOL, "CLGSETP_SCH"),
    ("Stand-aloneRetail", "6c3a0a212aec9de4619ae698b84bd4fc70d7156b", "Core_Retail", COOL, "FRONT_ENTRY_COOLING"),
    ("MidriseApartment", "8481e9a3490cf7e97d8808d7788ef527bae2e259", "G N1 Apartment", HEAT, "OFF_HTGSETP_SCH"),
    ("SmallHotel", "2981ec7fc3ef3b7da8607d7d509da2c24393687a", "MeetingRoomFlr1", COOL, "UnitHeater_ClgSP_Sch"),
    ("PrimarySchool", "5ef8458a534bfb60d13229c6dfc658254c61abfd", "Offices_ZN_1_FLR_1", HEAT, "Seasonal-Reset-Supply-Air-Temp-Sch"),
    ("LargeOffice", "e261f37053feb859eca1ff7574ab4b9ab1d2c69f", "Perimeter_bot_ZN_1", HEAT, AMBIENT),
]


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        json.dump(data, f, allow_nan=False, indent=2)
    os.replace(f.name, path)


def fetch(work, folder, name, expected):
    path = work / "source" / name
    data = path.read_bytes() if path.exists() else None
    if data is None:
        with urlopen(f"{RAW}/{folder}/{name}", timeout=90) as response:
            data = response.read()
    if hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() != expected:
        raise ValueError(f"Source digest mismatch for {name}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            f.write(data)
        os.replace(f.name, path)
    return path


class InvalidThermostatReference(RuntimeError):
    """EnergyPlus rejected a candidate thermostat or setpoint configuration."""


def invoke(exe, args, directory):
    run = subprocess.run([str(exe), *map(str, args)], cwd=directory, capture_output=True, timeout=600)
    if run.returncode:
        err = directory / "eplusout.err"
        detail = err.read_text(errors="replace") if err.exists() else ""
        detail = detail.strip() or run.stderr.decode(errors="replace") or run.stdout.decode(errors="replace")
        # Invalid dual setpoints are proposal failures. I/O, runtime, and unknown
        # fatal errors must abort the experiment rather than penalize the model.
        lines = detail.lower().splitlines()
        is_thermostat_error = any(("severe" in line or "fatal" in line or "**   ~~~" in line)
                                  and ("thermostat" in line or "setpoint" in line or "set point" in line)
                                  for line in lines)
        error = InvalidThermostatReference if "fatal" in detail.lower() and is_thermostat_error else RuntimeError
        raise error(f"EnergyPlus failed: {detail[-3000:]}")


def load_case(work, exe, case, *, source_name=None, target=None):
    name, digest, zone, field, wrong = case
    source = fetch(work, "testfiles", source_name or f"RefBldg{name}New2004_Chicago.idf", digest)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        invoke(exe, ["--convert-only", "-d", out, source], out)
        clean = json.loads((out / source.with_suffix(".epJSON").name).read_bytes())
    target = target or zone + " DualSPSched"
    gold = clean[DUAL][target][field]
    if wrong == gold or wrong not in clean["Schedule:Compact"]:
        raise ValueError(f"Invalid fault specification for {name}")
    broken = copy.deepcopy(clean)
    broken[DUAL][target][field] = wrong
    return clean, broken, {"object": target, "field": field, "schedule": gold}


def patched(model, action):
    if not isinstance(action, dict) or set(action) != {"object", "field", "schedule"}:
        raise ValueError("Expected exactly object, field and schedule")
    if not all(isinstance(v, str) for v in action.values()):
        raise ValueError("Patch values must be strings")
    obj, field, schedule = (action[k] for k in ("object", "field", "schedule"))
    if obj not in model[DUAL] or field not in (HEAT, COOL):
        raise ValueError("Unknown thermostat or reference field")
    if model["Schedule:Compact"].get(schedule, {}).get("schedule_type_limits_name", "").lower() != "temperature":
        raise ValueError("Expected an existing temperature schedule")
    result = copy.deepcopy(model)
    result[DUAL][obj][field] = schedule
    return result


def patched_multi(model, edits):
    """Apply 1 or 2 validated thermostat schedule edits to a copy of the model."""
    if isinstance(edits, dict):
        edits = [edits]
    if not isinstance(edits, list) or not (1 <= len(edits) <= 2):
        raise ValueError("Expected 1 or 2 edit dicts")
    seen_slots = set()
    result = copy.deepcopy(model)
    for action in edits:
        if not isinstance(action, dict) or set(action) != {"object", "field", "schedule"}:
            raise ValueError("Expected exactly object, field and schedule")
        if not all(isinstance(v, str) for v in action.values()):
            raise ValueError("Patch values must be strings")
        obj, field, schedule = (action[k] for k in ("object", "field", "schedule"))
        if obj not in result[DUAL] or field not in (HEAT, COOL):
            raise ValueError("Unknown thermostat or reference field")
        if result["Schedule:Compact"].get(schedule, {}).get("schedule_type_limits_name", "").lower() != "temperature":
            raise ValueError("Expected an existing temperature schedule")
        slot = (obj, field)
        if slot in seen_slots:
            raise ValueError("Duplicate (object, field) slot in multi-edit patch")
        seen_slots.add(slot)
        result[DUAL][obj][field] = schedule
    return result


def patched_any(model, edits):
    """Apply 1 or 2 validated DualSetpoint or SetpointManager:Scheduled edits."""
    if isinstance(edits, dict):
        edits = [edits]
    if not isinstance(edits, list) or not (1 <= len(edits) <= 2):
        raise ValueError("Expected 1 or 2 edit dicts")
    seen_slots = set()
    result = copy.deepcopy(model)
    for action in edits:
        if not isinstance(action, dict) or set(action) != {"object", "field", "schedule"}:
            raise ValueError("Expected exactly object, field and schedule")
        if not all(isinstance(v, str) for v in action.values()):
            raise ValueError("Patch values must be strings")
        obj, field, schedule = (action[k] for k in ("object", "field", "schedule"))
        if result["Schedule:Compact"].get(schedule, {}).get("schedule_type_limits_name", "").lower() != "temperature":
            raise ValueError("Expected an existing temperature schedule")
        if obj in result.get(DUAL, {}) and field in (HEAT, COOL):
            obj_type = DUAL
        elif obj in result.get(SPM, {}) and field == SPM_FIELD:
            obj_type = SPM
        else:
            raise ValueError(f"Unknown object or field: {obj}.{field}")
        slot = (obj_type, obj, field)
        if slot in seen_slots:
            raise ValueError("Duplicate (object, field) slot in multi-edit patch")
        seen_slots.add(slot)
        result[obj_type][obj][field] = schedule
    return result


def traces(work, exe, weather, model, zone, month, start, on_lookup=None):
    doc = {k: v for k, v in model.items() if not k.startswith("Output:")}
    doc["RunPeriod"] = {"Trial": {"begin_month": month, "end_month": month,
        "begin_day_of_month": start, "end_day_of_month": start + 6,
        "day_of_week_for_start_day": "Monday", "use_weather_file_daylight_saving_period": "No"}}
    doc["SimulationControl"] = copy.deepcopy(doc["SimulationControl"])
    for settings in doc["SimulationControl"].values():
        settings.update(run_simulation_for_sizing_periods="No", run_simulation_for_weather_file_run_periods="Yes")
    doc["Output:SQLite"] = {"SQL": {"option_type": "Simple"}}
    doc["Output:Meter"] = {"Meter": {"key_name": "Electricity:Facility", "reporting_frequency": "Hourly"}}
    doc["Output:Variable"] = {"Zone": {"key_value": zone, "variable_name": "Zone Mean Air Temperature", "reporting_frequency": "Hourly"}}
    data = json.dumps(doc, sort_keys=True, allow_nan=False).encode()
    weather_digest = hashlib.sha256(Path(weather).read_bytes()).digest()
    cache = work / "traces-v2" / (hashlib.sha256(weather_digest + data).hexdigest() + ".json")
    if cache.exists():
        if on_lookup:
            on_lookup(True)
        return json.loads(cache.read_bytes())
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        path = out / "model.epJSON"
        path.write_bytes(data)
        if on_lookup:
            on_lookup(False)
        invoke(exe, ["-w", weather, "-d", out, path], out)
        db = sqlite3.connect(out / "eplusout.sql")
        try:
            rows = db.execute("""
                SELECT t.Month,t.Day,t.Hour,t.Minute,d.Name,r.Value
                FROM ReportData r JOIN ReportDataDictionary d USING(ReportDataDictionaryIndex)
                JOIN Time t USING(TimeIndex) JOIN EnvironmentPeriods e USING(EnvironmentPeriodIndex)
                WHERE e.EnvironmentType=3 AND coalesce(t.WarmupFlag,0)=0
                  AND d.ReportingFrequency='Hourly' AND
                  (d.Name='Electricity:Facility' COLLATE NOCASE OR
                   (d.Name='Zone Mean Air Temperature' AND d.KeyValue=? COLLATE NOCASE))
                ORDER BY t.TimeIndex
            """, (zone,)).fetchall()
        finally:
            db.close()
    series = {}
    for m, day, hour, minute, variable, value in rows:
        stamp = (m, day, hour, minute)
        point = series.setdefault(stamp, {})
        key = "W" if variable.lower() == "electricity:facility" else "C"
        if key in point or not math.isfinite(value):
            raise ValueError("Duplicate or non-finite measurement")
        point[key] = value / 3600 if key == "W" else value
    if len(series) != 168 or any(len(v) != 2 for v in series.values()):
        raise ValueError(f"Expected two aligned hourly series of length 168; found {len(series)} hours")
    result = [[*stamp, point["W"], point["C"]] for stamp, point in sorted(series.items())]
    save(cache, result)
    return result


def score(reference, observed):
    if len(reference) != 168 or [r[:4] for r in reference] != [r[:4] for r in observed]:
        raise ValueError("Incompatible weather-period timestamps")
    def rmse(col):
        return math.sqrt(sum((r[col] - o[col]) ** 2 for r, o in zip(reference, observed)) / len(reference))
    power = rmse(4) / max(r[4] for r in reference)
    temp = rmse(5)
    return {"power_nrmse": power, "zone_rmse_c": temp, "pass": power <= 0.01 and temp <= 0.2}


def traces_multi(work, exe, weather, model, zone, month, start, on_lookup=None):
    """Simulate 168 hourly rows with Electricity:Facility, NaturalGas:Facility, and optional Zone temp."""
    doc = {k: v for k, v in model.items() if not k.startswith("Output:")}
    doc["RunPeriod"] = {"Trial": {"begin_month": month, "end_month": month,
        "begin_day_of_month": start, "end_day_of_month": start + 6,
        "day_of_week_for_start_day": "Monday", "use_weather_file_daylight_saving_period": "No"}}
    doc["SimulationControl"] = copy.deepcopy(doc["SimulationControl"])
    for settings in doc["SimulationControl"].values():
        settings.update(run_simulation_for_sizing_periods="No", run_simulation_for_weather_file_run_periods="Yes")
    doc["Output:SQLite"] = {"SQL": {"option_type": "Simple"}}
    doc["Output:Meter"] = {
        "Elec": {"key_name": "Electricity:Facility", "reporting_frequency": "Hourly"},
        "Gas": {"key_name": "NaturalGas:Facility", "reporting_frequency": "Hourly"},
    }
    if zone is not None:
        doc["Output:Variable"] = {"Zone": {"key_value": zone, "variable_name": "Zone Mean Air Temperature",
                                           "reporting_frequency": "Hourly"}}
    data = json.dumps(doc, sort_keys=True, allow_nan=False).encode()
    weather_digest = hashlib.sha256(Path(weather).read_bytes()).digest()
    cache = work / "traces-multi-v1" / (hashlib.sha256(weather_digest + data).hexdigest() + ".json")
    if cache.exists():
        if on_lookup:
            on_lookup(True)
        return json.loads(cache.read_bytes())
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        out = Path(tmp)
        path = out / "model.epJSON"
        path.write_bytes(data)
        if on_lookup:
            on_lookup(False)
        invoke(exe, ["-w", weather, "-d", out, path], out)
        db = sqlite3.connect(out / "eplusout.sql")
        try:
            if zone is not None:
                rows = db.execute("""
                    SELECT t.Month,t.Day,t.Hour,t.Minute,d.Name,r.Value
                    FROM ReportData r JOIN ReportDataDictionary d USING(ReportDataDictionaryIndex)
                    JOIN Time t USING(TimeIndex) JOIN EnvironmentPeriods e USING(EnvironmentPeriodIndex)
                    WHERE e.EnvironmentType=3 AND coalesce(t.WarmupFlag,0)=0
                      AND d.ReportingFrequency='Hourly' AND
                      (d.Name='Electricity:Facility' COLLATE NOCASE OR
                       d.Name='NaturalGas:Facility' COLLATE NOCASE OR
                       (d.Name='Zone Mean Air Temperature' AND d.KeyValue=? COLLATE NOCASE))
                    ORDER BY t.TimeIndex
                """, (zone,)).fetchall()
            else:
                rows = db.execute("""
                    SELECT t.Month,t.Day,t.Hour,t.Minute,d.Name,r.Value
                    FROM ReportData r JOIN ReportDataDictionary d USING(ReportDataDictionaryIndex)
                    JOIN Time t USING(TimeIndex) JOIN EnvironmentPeriods e USING(EnvironmentPeriodIndex)
                    WHERE e.EnvironmentType=3 AND coalesce(t.WarmupFlag,0)=0
                      AND d.ReportingFrequency='Hourly' AND
                      (d.Name='Electricity:Facility' COLLATE NOCASE OR
                       d.Name='NaturalGas:Facility' COLLATE NOCASE)
                    ORDER BY t.TimeIndex
                """).fetchall()
        finally:
            db.close()
    series = {}
    seen_gas = set()
    for m, day, hour, minute, variable, value in rows:
        stamp = (m, day, hour, minute)
        point = series.setdefault(stamp, {"G": 0.0})
        vlow = variable.lower()
        if vlow == "electricity:facility":
            key, val = "E", value / 3600
        elif vlow == "naturalgas:facility":
            key, val = "G", value / 3600
        else:
            key, val = "C", value
        is_dup = (stamp in seen_gas) if key == "G" else (key in point)
        if is_dup or not math.isfinite(val):
            raise ValueError("Duplicate or non-finite measurement")
        if key == "G":
            seen_gas.add(stamp)
        point[key] = val
    expected_keys = 3 if zone is not None else 2
    if len(series) != 168 or any(len(v) != expected_keys for v in series.values()):
        raise ValueError(f"Expected aligned hourly series of length 168; found {len(series)} hours")
    if zone is not None:
        result = [[*stamp, p["E"], p["G"], p["C"]] for stamp, p in sorted(series.items())]
    else:
        result = [[*stamp, p["E"], p["G"]] for stamp, p in sorted(series.items())]
    save(cache, result)
    return result


def score_multi(reference, observed, include_zone=True, true_zone_rmse_c=None):
    if len(reference) != 168 or [r[:4] for r in reference] != [r[:4] for r in observed]:
        raise ValueError("Incompatible weather-period timestamps")
    def rmse(col):
        return math.sqrt(sum((r[col] - o[col]) ** 2 for r, o in zip(reference, observed)) / len(reference))
    elec = rmse(4) / max(max(r[4] for r in reference), 1e-12)
    peak_gas = max(r[5] for r in reference)
    gas = (rmse(5) / peak_gas) if peak_gas > 0 else 0.0
    passed = elec <= 0.01 and (peak_gas == 0 or gas <= 0.01)
    out = {"elec_nrmse": elec, "gas_nrmse": gas}
    if include_zone:
        temp = rmse(6)
        out["zone_rmse_c"] = temp
        passed = passed and temp <= 0.2
    elif true_zone_rmse_c is not None:
        out["true_zone_rmse_c"] = true_zone_rmse_c
        passed = passed and true_zone_rmse_c <= 0.2
    out["pass"] = passed
    return out
