"""Model-facing evidence and a deterministic graph baseline."""

import json
import math
import re
from collections import Counter
from simulation import COOL, DUAL, HEAT

SYSTEM = """Repair one incorrect thermal schedule reference in an EnergyPlus model.
Return one JSON object with exactly three string keys: object, field, schedule.
Use an existing ThermostatSetpoint:DualSetpoint object, one of its two temperature
schedule reference fields, and an existing temperature schedule. You may retain
the previous proposal if feedback supports it. Use only the supplied evidence."""


def words(text):
    return re.findall(r"[a-z]+|[0-9]+", text.lower())


def model_context(model, zone, arm):
    if arm == "graph_context":
        # The affected-zone observation is public. Include every legal schedule,
        # including schedules with no thermostat references after fault injection.
        records = [
            ("ZoneControl:Thermostat", name, fields)
            for name, fields in sorted(model["ZoneControl:Thermostat"].items())
            if fields["zone_or_zonelist_name"].casefold() == zone.casefold()
        ]
        records.extend((DUAL, name, fields) for name, fields in sorted(model[DUAL].items()))
        records.extend(
            ("Schedule:Compact", name, fields)
            for name, fields in sorted(model["Schedule:Compact"].items())
            if fields.get("schedule_type_limits_name", "").casefold() == "temperature"
        )
    elif arm in {"full", "bm25"}:
        records = [(kind, name, fields)
                   for kind, members in sorted(model.items()) if not kind.startswith("Output")
                   for name, fields in sorted(members.items())]
    else:
        raise ValueError(f"Unknown evidence arm: {arm}")
    objects = [json.dumps(record, separators=(",", ":")) for record in records]
    if arm != "bm25":
        return "\n".join(objects)
    # Split long objects into windows as well as indexing short objects independently.
    chunks = [obj[i:i+2000] for obj in objects for i in range(0, len(obj), 1800)]
    counts = [Counter(words(chunk)) for chunk in chunks]
    lengths = [sum(c.values()) for c in counts]
    avg = sum(lengths) / len(lengths)
    query = sorted(set(words(zone + " ZoneControl ThermostatSetpoint DualSetpoint Schedule Compact "
                             "heating cooling setpoint temperature schedule name")))
    idf = {w: math.log(1 + (len(chunks) - df + 0.5) / (df + 0.5))
           for w in query for df in [sum(w in c for c in counts)]}
    scores = [sum(idf[w] * c[w] * 2.2 / (c[w] + 1.2 * (0.25 + 0.75 * n / avg)) for w in query)
              for c, n in zip(counts, lengths)]
    result, used = [], 0
    for i in sorted(range(len(chunks)), key=lambda i: -scores[i]):
        size = len(chunks[i]) + 1
        if used + size <= 24000:
            result.append(chunks[i])
            used += size
    return "\n".join(result)


def graph_patch(model, zone):
    control = next(v for v in model["ZoneControl:Thermostat"].values()
                   if v["zone_or_zonelist_name"].casefold() == zone.casefold())
    dual_names = [control[key.replace("_object_type", "_name")] for key, value in control.items()
                  if key.endswith("_object_type") and value.casefold() == DUAL.casefold()]
    if len(dual_names) != 1:
        raise ValueError(f"Expected one dual setpoint for zone {zone}")
    target = next(name for name in model[DUAL] if name.casefold() == dual_names[0].casefold())
    current = model[DUAL][target]
    options = []
    for field in (HEAT, COOL):
        peer_counts = Counter(v[field] for name, v in model[DUAL].items() if name != target)
        for candidate, count in peer_counts.items():
            advantage = count - peer_counts[current[field]]
            if candidate != current[field] and advantage > 0:
                options.append((advantage, field, candidate))
    _, field, schedule = max(options, default=(0, HEAT, current[HEAT]))
    return {"object": target, "field": field, "schedule": schedule}


def diagnostics(reference, observed):
    # Signed errors by hour retain occupancy transitions while limiting prompt length.
    values = []
    for hour in range(24):
        pairs = list(zip(reference[hour::24], observed[hour::24]))
        values.append([hour+1, round(sum(b[4]-a[4] for a,b in pairs)/7, 2),
                       round(sum(b[5]-a[5] for a,b in pairs)/7, 3)])
    return {"columns": ["hour_ending", "mean_power_error_W", "mean_zone_temperature_error_C"],
            "observed_minus_reference": values}


def open_loss(residuals, original_residuals):
    """Normalize each channel by its pre-repair RMS using only the public residuals."""
    loss = 0
    for col in (1, 2):
        scale = sum(row[col] ** 2 for row in original_residuals)
        loss += sum(row[col] ** 2 for row in residuals) / max(scale, 1e-12)
    return loss


def ranked_schedule_edits(model, zone):
    """Search the same zone and edit vocabulary exposed to the language model."""
    first = graph_patch(model, zone)
    target = first["object"]
    yield first
    # Peers in the same field provide a stronger prior than unrelated schedules.
    peers = {field: Counter(v[field] for name, v in model[DUAL].items() if name != target)
             for field in (HEAT, COOL)}
    candidates = []
    for name, schedule in model["Schedule:Compact"].items():
        if schedule.get("schedule_type_limits_name", "").lower() != "temperature":
            continue
        for field in (HEAT, COOL):
            if name == model[DUAL][target][field] or (name == first["schedule"] and field == first["field"]):
                continue
            candidates.append((-peers[field][name], field, name))
    for _, field, name in sorted(candidates):
        yield {"object": target, "field": field, "schedule": name}
