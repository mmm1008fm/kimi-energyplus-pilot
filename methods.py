"""Model-facing evidence, anonymization, diagnostics, and deterministic graph baselines."""

import copy
import hashlib
import json
import math
import re
from collections import Counter
from simulation import COOL, DUAL, HEAT, SPM

SYSTEM = """Repair one incorrect thermal schedule reference in an EnergyPlus model.
Return one JSON object with exactly three string keys: object, field, schedule.
Use an existing ThermostatSetpoint:DualSetpoint object, one of its two temperature
schedule reference fields, and an existing temperature schedule. You may retain
the previous proposal if feedback supports it. Use only the supplied evidence."""

GEOMETRY_TYPES = frozenset({
    "BuildingSurface:Detailed",
    "FenestrationSurface:Detailed",
    "Shading:Building:Detailed",
    "Shading:Zone:Detailed",
    "Shading:Site:Detailed",
    "InternalMass",
})

HIERARCHICAL_TYPES = (
    "Zone",
    "ZoneControl:Thermostat",
    DUAL,
    SPM,
    "AirLoopHVAC",
    "PlantLoop",
    "Boiler:HotWater",
    "Chiller:Electric:EIR",
    "WaterHeater:Mixed",
)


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
    elif arm == "hierarchical_summary":
        records = [
            (kind, name, fields)
            for kind in HIERARCHICAL_TYPES
            for name, fields in sorted(model.get(kind, {}).items())
        ]
        records.extend(
            ("Schedule:Compact", name, fields)
            for name, fields in sorted(model.get("Schedule:Compact", {}).items())
            if fields.get("schedule_type_limits_name", "").casefold() == "temperature"
        )
    elif arm == "nogeom_hvac":
        records = [
            (kind, name, fields)
            for kind, members in sorted(model.items())
            if not kind.startswith("Output") and kind not in GEOMETRY_TYPES
            for name, fields in sorted(members.items())
        ]
    elif arm in {"full", "bm25", "bm25_50k"}:
        records = [
            (kind, name, fields)
            for kind, members in sorted(model.items())
            if not kind.startswith("Output")
            for name, fields in sorted(members.items())
        ]
    else:
        raise ValueError(f"Unknown evidence arm: {arm}")
    objects = [json.dumps(record, separators=(",", ":")) for record in records]
    if arm not in {"bm25", "bm25_50k"}:
        return "\n".join(objects)
    # Split long objects into windows as well as indexing short objects independently.
    chunks = [obj[i:i + 2000] for obj in objects for i in range(0, len(obj), 1800)]
    counts = [Counter(words(chunk)) for chunk in chunks]
    lengths = [sum(c.values()) for c in counts]
    avg = sum(lengths) / len(lengths)
    if zone:
        query_seed = zone + " "
    elif arm == "bm25_50k":
        query_seed = (
            "SetpointManager Scheduled AirLoopHVAC PlantLoop Boiler Chiller WaterHeater "
            "Coil Cooling Water Fan VariableVolume availability Controller OutdoorAir economizer "
            "BuildingSurface Detailed Construction Material "
        )
    else:
        query_seed = "SetpointManager Scheduled AirLoopHVAC PlantLoop Boiler Chiller WaterHeater "
    query = sorted(set(words(query_seed + "ZoneControl ThermostatSetpoint DualSetpoint Schedule Compact "
                             "heating cooling setpoint temperature schedule construction name")))
    idf = {w: math.log(1 + (len(chunks) - df + 0.5) / (df + 0.5))
           for w in query for df in [sum(w in c for c in counts)]}
    scores = [sum(idf[w] * c[w] * 2.2 / (c[w] + 1.2 * (0.25 + 0.75 * n / avg)) for w in query)
              for c, n in zip(counts, lengths)]
    budget_chars = 50000 if arm == "bm25_50k" else 24000
    result, used = [], 0
    for i in sorted(range(len(chunks)), key=lambda i: -scores[i]):
        size = len(chunks[i]) + 1
        if used + size <= budget_chars:
            result.append(chunks[i])
            used += size
    return "\n".join(result)


def apply_schedule_map(model, orig_to_anon):
    """Apply an existing original-to-anonymized temperature schedule mapping to any epJSON copy."""
    casefold_map = {orig.casefold(): anon for orig, anon in orig_to_anon.items()}

    def rewrite(node):
        if isinstance(node, dict):
            return {k: rewrite(v) for k, v in node.items()}
        if isinstance(node, list):
            return [rewrite(v) for v in node]
        if isinstance(node, str):
            return casefold_map.get(node.casefold(), node)
        return node

    out = rewrite(copy.deepcopy(model))
    if "Schedule:Compact" in out:
        out["Schedule:Compact"] = {orig_to_anon.get(name, name): fields
                                   for name, fields in out["Schedule:Compact"].items()}
    return out


FULL_ANON_CLASSES = (
    ("BLDG", ("Building",)),
    ("SCH", ("Schedule:Compact",)),
    ("CONSTR", ("Construction",)),
    ("MAT", ("Material", "Material:NoMass", "Material:AirGap")),
)


def apply_name_map(model, orig_to_anon, class_names=None):
    """Apply an original-to-pseudonym mapping across all string values and target class keys."""
    if class_names is None:
        class_names = ("Building", "Schedule:Compact", "Construction", "Material", "Material:NoMass", "Material:AirGap")
    casefold_map = {orig.casefold(): anon for orig, anon in orig_to_anon.items()}

    def rewrite(node):
        if isinstance(node, dict):
            return {k: rewrite(v) for k, v in node.items()}
        if isinstance(node, list):
            return [rewrite(v) for v in node]
        if isinstance(node, str):
            return casefold_map.get(node.casefold(), node)
        return node

    out = rewrite(copy.deepcopy(model))
    for cls in class_names:
        if cls in out:
            out[cls] = {orig_to_anon.get(name, name): fields for name, fields in out[cls].items()}
    return out


def anonymize_model_full(model, opaque_ids=False):
    """SHA-256-pseudonymize Building, Schedule:Compact, Construction, and Material names while keeping physics."""
    orig_to_anon = {}
    all_classes = []
    for prefix, classes in FULL_ANON_CLASSES:
        items = []
        for cls in classes:
            all_classes.append(cls)
            for name, fields in model.get(cls, {}).items():
                digest = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
                items.append((digest, cls, name, fields))
        ranked = sorted(items, key=lambda it: (it[0], it[1], it[2]))
        used = set()
        for idx, (digest, _, name, _) in enumerate(ranked, 1):
            if opaque_ids:
                tag = hashlib.sha256(f"{digest}:{name}".encode()).hexdigest()[:6].upper()
                while f"{prefix}_{tag}" in used:
                    tag = hashlib.sha256(tag.encode()).hexdigest()[:6].upper()
                token = f"{prefix}_{tag}"
                used.add(token)
                orig_to_anon[name] = token
            else:
                orig_to_anon[name] = f"{prefix}_{idx:02d}"
    anon_to_orig = {anon: orig for orig, anon in orig_to_anon.items()}
    return apply_name_map(model, orig_to_anon, all_classes), orig_to_anon, anon_to_orig


def anonymize_schedules(model):
    """Replace temperature Schedule:Compact names with content-hashed opaque IDs."""
    temp_items = [
        (name, fields)
        for name, fields in model.get("Schedule:Compact", {}).items()
        if fields.get("schedule_type_limits_name", "").casefold() == "temperature"
    ]
    ranked = sorted(
        temp_items,
        key=lambda item: (hashlib.sha256(json.dumps(item[1], sort_keys=True).encode()).hexdigest(), item[0]),
    )
    orig_to_anon = {name: f"TEMP_SCH_{idx:02d}" for idx, (name, _) in enumerate(ranked, 1)}
    anon_to_orig = {anon: orig for orig, anon in orig_to_anon.items()}
    return apply_schedule_map(model, orig_to_anon), orig_to_anon, anon_to_orig


def _legal_temp_schedules(model):
    return [
        name for name, schedule in model.get("Schedule:Compact", {}).items()
        if schedule.get("schedule_type_limits_name", "").casefold() == "temperature"
    ]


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
    fallback = []
    legal = _legal_temp_schedules(model)
    for field in (HEAT, COOL):
        peer_counts = Counter(v[field] for name, v in model[DUAL].items() if name != target)
        for candidate in legal:
            if candidate == current[field]:
                continue
            count = peer_counts[candidate]
            advantage = count - peer_counts[current[field]]
            if advantage > 0:
                options.append((advantage, field, candidate))
            fallback.append((-count, field, candidate))
    if options:
        _, field, schedule = max(options)
    elif fallback:
        _, field, schedule = min(fallback)
    else:
        raise ValueError(f"No legal alternative temperature schedule for {target}")
    return {"object": target, "field": field, "schedule": schedule}


def diagnostics(reference, observed):
    # Signed errors by hour retain occupancy transitions while limiting prompt length.
    values = []
    for hour in range(24):
        pairs = list(zip(reference[hour::24], observed[hour::24]))
        values.append([hour + 1, round(sum(b[4] - a[4] for a, b in pairs) / 7, 2),
                       round(sum(b[5] - a[5] for a, b in pairs) / 7, 3)])
    return {"columns": ["hour_ending", "mean_power_error_W", "mean_zone_temperature_error_C"],
            "observed_minus_reference": values}


def diagnostics_split(reference, observed, include_zone=True):
    """Return weekday (Mon-Fri) and weekend (Sat-Sun) signed 24h mean residuals."""
    cols = ["hour_ending", "mean_elec_error_W", "mean_gas_error_W"]
    if include_zone:
        cols.append("mean_zone_temp_error_C")

    def bucket(ref_slice, obs_slice):
        days = len(ref_slice) // 24
        out = []
        for hour in range(24):
            pairs = list(zip(ref_slice[hour::24], obs_slice[hour::24]))
            row = [
                hour + 1,
                round(sum(b[4] - a[4] for a, b in pairs) / days, 2),
                round(sum(b[5] - a[5] for a, b in pairs) / days, 2),
            ]
            if include_zone:
                row.append(round(sum(b[6] - a[6] for a, b in pairs) / days, 3))
            out.append(row)
        return out

    return {
        "columns": cols,
        "weekday_observed_minus_reference": bucket(reference[:120], observed[:120]),
        "weekend_observed_minus_reference": bucket(reference[120:], observed[120:]),
    }


def open_loss(residuals, original_residuals):
    """Normalize each channel by its pre-repair RMS using only the public residuals."""
    loss = 0
    for col in range(1, len(original_residuals[0])):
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
    for name in _legal_temp_schedules(model):
        for field in (HEAT, COOL):
            if name == model[DUAL][target][field] or (name == first["schedule"] and field == first["field"]):
                continue
            candidates.append((-peers[field][name], field, name))
    for _, field, name in sorted(candidates):
        yield {"object": target, "field": field, "schedule": name}
