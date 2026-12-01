"""Offline regression checks for billing, proposal selection, and error attribution."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import OpenAI

from coupled_pilot import parse_json_edits, unknown_object_search_v2
from crossover_pilot import parse_general_edits
from kimi_client import BASE, MODEL, OUTPUT_LIMIT, MeteredClient
from methods import (anonymize_model_full, anonymize_schedules, apply_name_map,
                     apply_schedule_map, diagnostics_split, graph_patch,
                     model_context, ranked_schedule_edits)
from pilot import evaluate_patch, parse_json_action, report, run_case
from simulation import (COOL, DOE_MODELS_16, CLIMATES_3, DUAL, HEAT, SPM,
                        SPM_FIELD, max_conditioned_zone_rmse, patched_any,
                        patched_general, patched_multi, score_multi)


class BillingTests(unittest.TestCase):
    def test_budget_retry_replay_and_provider_ids(self):
        dispatched = []
        def server(request):
            if request.url.path.endswith("estimate-token-count"):
                return httpx.Response(200, json={"data": {"total_tokens": 1000}})
            dispatched.append(request.url.path)
            if len(dispatched) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"message": "fixture"}})
            return httpx.Response(200, headers={"x-request-id": "transport-fixture"},
                json={"id": "completion-fixture", "object": "chat.completion", "created": 1, "model": MODEL,
                      "choices": [{"index": 0, "finish_reason": "stop",
                                   "message": {"role": "assistant", "content": "{}"}}],
                      "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
                                "completion_tokens_details": {"reasoning_tokens": 60},
                                "prompt_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 500}}})
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MOONSHOT_API_KEY="offline-fixture"):
            api = MeteredClient(Path(tmp), 1.0)
            api.client.close()
            with OpenAI(api_key="fixture", base_url=BASE, max_retries=0,
                        http_client=httpx.Client(transport=httpx.MockTransport(server))) as client:
                api.client = client
                messages = [{"role": "user", "content": "Offline check."}]
                fresh = api.call("fixture", messages)
                self.assertEqual(fresh["request_id"], "transport-fixture")
                self.assertEqual(fresh["completion_id"], "completion-fixture")
                self.assertEqual(fresh["reasoning_tokens"], 60)
                self.assertAlmostEqual(fresh["cost_usd"], .00264)
                self.assertFalse(fresh["replayed"])
                self.assertTrue(api.call("fixture", messages)["replayed"])
                api.budget = fresh["cost_usd"] + OUTPUT_LIMIT * 10 / 1e6
                with self.assertRaisesRegex(RuntimeError, "Budget cap"):
                    api.call("replicate-2/fixture", messages)
                self.assertEqual(len(dispatched), 2)


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.case = ("building", "fixture", "zone", HEAT, "broken")
        self.gold = {"object": "zone DualSPSched", "field": HEAT, "schedule": "correct"}
        self.clean = {DUAL: {"zone DualSPSched": {HEAT: "correct", COOL: "cool"}},
                      "Schedule:Compact": {s: {"schedule_type_limits_name": "Temperature"}
                                           for s in ("correct", "broken", "cool")}}
        self.broken = {**self.clean, DUAL: {"zone DualSPSched": {HEAT: "broken", COOL: "cool"}}}

    def test_infrastructure_error_is_not_a_model_failure(self):
        def failed_simulator(*args):
            raise RuntimeError("unavailable simulator")
        with self.assertRaisesRegex(RuntimeError, "unavailable simulator"):
            evaluate_patch(self.gold, self.broken, failed_simulator, {})

    def test_better_first_edit_stops_further_calls_and_counts_cost_once(self):
        class Api:
            def call(api, label, messages, short_limit):
                calls.append(label)
                return {"finish_reason": "stop", "content": json.dumps(self.gold),
                        "usage": {"prompt_tokens": 100, "completion_tokens": 20}, "cost_usd": .0004,
                        "model": MODEL, "elapsed_s": 1, "replayed": False}
        calls = []
        cached = set()
        def traces(work, exe, weather, model, zone, month, start, on_lookup):
            current = model[DUAL]["zone DualSPSched"][HEAT]
            key = (current, start)
            on_lookup(key in cached)
            cached.add(key)
            temp = 20 if current == "correct" else 24
            return [[month, start+i//24, i%24+1, 0, 10, temp] for i in range(168)]
        with (patch("pilot.load_case", return_value=(self.clean, self.broken, self.gold)),
              patch("pilot.graph_patch", return_value=self.gold),
              patch("pilot.model_context", return_value="offline evidence"),
              patch("pilot.traces", side_effect=traces), tempfile.TemporaryDirectory() as tmp):
            rows = run_case(self.case, None, None, None, Api(), replicate=2)
            self.assertEqual(len(calls), 3)
            self.assertTrue(all(x.startswith("replicate-2/") for x in calls))
            for row in (r for r in rows if r["method"].endswith("_selected")):
                self.assertTrue(row["pass"])
                self.assertEqual(row["proposals"], 1)
                self.assertEqual(row["new_completions"], 1)
                self.assertEqual(row["open_evaluations"], 1)
                self.assertEqual(row["open_simulations_executed"], 0)
                self.assertEqual(row["cost_usd"], .0004)
            report(Path(tmp), rows, 1)
            total = json.loads((Path(tmp)/"results.json").read_text())["experiment_totals"]
            self.assertAlmostEqual(total["cost_usd"], 3*.0004)
            self.assertEqual(total["proposals"], 3)

    def test_parse_json_action_handles_fences_and_truncation(self):
        expected = {"object": "zone DualSPSched", "field": HEAT, "schedule": "correct"}
        raw = json.dumps(expected)
        self.assertEqual(parse_json_action(raw, "stop"), expected)
        self.assertEqual(parse_json_action(f"```json\n{raw}\n```", "stop"), expected)
        self.assertEqual(parse_json_action(f"```\n{raw}\n```", "stop"), expected)
        self.assertIsNone(parse_json_action(raw, "length"))
        self.assertIsNone(parse_json_action("[]", "stop"))

    def test_multi_turn_history_and_static_prefix_ordering(self):
        prompts = []
        class Api:
            def call(api, label, messages, short_limit):
                prompts.append(list(messages))
                if label.endswith("/1"):
                    bad = {"object": "zone DualSPSched", "field": HEAT, "schedule": "cool"}
                    return {"finish_reason": "stop", "content": json.dumps(bad),
                            "usage": {"prompt_tokens": 100, "completion_tokens": 20}, "cost_usd": .0004,
                            "model": MODEL, "elapsed_s": 1, "replayed": False}
                return {"finish_reason": "stop", "content": json.dumps(self.gold),
                        "usage": {"prompt_tokens": 120, "completion_tokens": 20}, "cost_usd": .0005,
                        "model": MODEL, "elapsed_s": 1, "replayed": False}
        def traces(work, exe, weather, model, zone, month, start, on_lookup):
            current = model[DUAL]["zone DualSPSched"][HEAT]
            on_lookup(True)
            temp = 20 if current == "correct" else (26 if current == "cool" else 24)
            return [[month, start+i//24, i%24+1, 0, 10, temp] for i in range(168)]
        with (patch("pilot.load_case", return_value=(self.clean, self.broken, self.gold)),
              patch("pilot.graph_patch", return_value=self.gold),
              patch("pilot.model_context", return_value="STATIC_MODEL_JSON"),
              patch("pilot.traces", side_effect=traces)):
            run_case(self.case, None, None, None, Api(), arms=("full",))
        self.assertEqual(len(prompts), 2)
        first_user = prompts[0][1]["content"]
        self.assertLess(first_user.index("Model records:\nSTATIC_MODEL_JSON"), first_user.index("Affected zone:"))
        self.assertEqual(len(prompts[1]), 4)
        self.assertEqual(prompts[1][2]["role"], "assistant")
        self.assertEqual(prompts[1][3]["role"], "user")


class MethodsAndStage2Tests(unittest.TestCase):
    def test_graph_patch_and_ranked_edits_never_emit_noop(self):
        model = {
            "ZoneControl:Thermostat": {
                "Z1 Ctrl": {"zone_or_zonelist_name": "Z1", "control_1_object_type": DUAL, "control_1_name": "Z1 Dual"}
            },
            DUAL: {
                "Z1 Dual": {HEAT: "H1", COOL: "C1"}
            },
            "Schedule:Compact": {
                "H1": {"schedule_type_limits_name": "Temperature"},
                "H2": {"schedule_type_limits_name": "Temperature"},
                "C1": {"schedule_type_limits_name": "Temperature"},
            },
        }
        patch_first = graph_patch(model, "Z1")
        self.assertNotEqual(patch_first["schedule"], model[DUAL]["Z1 Dual"][patch_first["field"]])
        edits = list(ranked_schedule_edits(model, "Z1"))
        self.assertEqual(len(edits), 4)
        for e in edits:
            self.assertNotEqual(e["schedule"], model[DUAL]["Z1 Dual"][e["field"]])

    def test_anonymize_nogeom_and_patched_multi(self):
        model = {
            "ZoneControl:Thermostat": {
                "Z1 Ctrl": {"zone_or_zonelist_name": "Z1", "control_1_object_type": DUAL, "control_1_name": "Z1 Dual"}
            },
            DUAL: {
                "Z1 Dual": {HEAT: "Kitchen_Htg", COOL: "Office_Clg"}
            },
            "Schedule:Compact": {
                "Kitchen_Htg": {"schedule_type_limits_name": "Temperature", "data": [1]},
                "Office_Clg": {"schedule_type_limits_name": "Temperature", "data": [2]},
            },
            "BuildingSurface:Detailed": {"Wall_1": {"vertices": [0, 0, 0]}},
        }
        anon, orig_to_anon, anon_to_orig = anonymize_schedules(model)
        dumped = json.dumps(anon)
        self.assertNotIn("Kitchen_Htg", dumped)
        self.assertNotIn("Office_Clg", dumped)
        self.assertEqual(set(anon_to_orig.values()), {"Kitchen_Htg", "Office_Clg"})
        nogeom = model_context(anon, None, "nogeom_hvac")
        self.assertNotIn("BuildingSurface:Detailed", nogeom)
        self.assertIn("ZoneControl:Thermostat", nogeom)
        patched = patched_multi(model, [
            {"object": "Z1 Dual", "field": HEAT, "schedule": "Office_Clg"},
            {"object": "Z1 Dual", "field": COOL, "schedule": "Kitchen_Htg"},
        ])
        self.assertEqual(patched[DUAL]["Z1 Dual"][HEAT], "Office_Clg")
        self.assertEqual(patched[DUAL]["Z1 Dual"][COOL], "Kitchen_Htg")
        with self.assertRaises(ValueError):
            patched_multi(model, [
                {"object": "Z1 Dual", "field": HEAT, "schedule": "Office_Clg"},
                {"object": "Z1 Dual", "field": HEAT, "schedule": "Kitchen_Htg"},
            ])

    def test_patched_any_hierarchical_bm25_and_score_multi_gating(self):
        model = {
            "Zone": {"Z1": {"floor_area": 100}},
            "ZoneControl:Thermostat": {
                "Z1 Ctrl": {"zone_or_zonelist_name": "Z1", "control_1_object_type": DUAL, "control_1_name": "Z1 Dual"}
            },
            DUAL: {"Z1 Dual": {HEAT: "H1", COOL: "C1"}},
            SPM: {"Loop SPM": {SPM_FIELD: "L1"}, "Boiler SPM": {SPM_FIELD: "L1"}},
            "PlantLoop": {"HeatSys1": {"loop_temperature_setpoint_node_name": "N1"}},
            "Schedule:Compact": {
                "H1": {"schedule_type_limits_name": "Temperature", "data": [1]},
                "C1": {"schedule_type_limits_name": "Temperature", "data": [2]},
                "L1": {"schedule_type_limits_name": "Temperature", "data": [3]},
            },
            "BuildingSurface:Detailed": {"Wall_1": {"vertices": [0, 0, 0]}},
        }
        anon, o2a, _ = anonymize_schedules(model)
        broken = {**model, SPM: {"Loop SPM": {SPM_FIELD: "H1"}, "Boiler SPM": {SPM_FIELD: "H1"}}}
        broken_anon = apply_schedule_map(broken, o2a)
        self.assertEqual(broken_anon[SPM]["Loop SPM"][SPM_FIELD], o2a["H1"])

        hier = model_context(broken_anon, None, "hierarchical_summary")
        self.assertIn("SetpointManager:Scheduled", hier)
        self.assertIn("PlantLoop", hier)
        self.assertNotIn("BuildingSurface:Detailed", hier)

        bm = model_context(broken_anon, None, "bm25")
        self.assertIn("SetpointManager:Scheduled", bm)

        fixed = patched_any(broken_anon, [
            {"object": "Loop SPM", "field": SPM_FIELD, "schedule": o2a["L1"]},
            {"object": "Boiler SPM", "field": SPM_FIELD, "schedule": o2a["L1"]},
        ])
        self.assertEqual(fixed[SPM]["Boiler SPM"][SPM_FIELD], o2a["L1"])
        with self.assertRaises(ValueError):
            patched_any(broken_anon, [{"object": "NoSuch", "field": SPM_FIELD, "schedule": o2a["L1"]}])

        ref = [[1, 8 + i // 24, i % 24 + 1, 0, 100.0, 50.0, 21.0] for i in range(168)]
        obs = [[1, 8 + i // 24, i % 24 + 1, 0, 100.0, 50.0, 22.0] for i in range(168)]
        split = diagnostics_split(ref, obs, include_zone=False)
        self.assertEqual(len(split["weekday_observed_minus_reference"]), 24)
        self.assertEqual(len(split["weekend_observed_minus_reference"]), 24)
        self.assertTrue(score_multi(ref, obs, include_zone=False)["pass"])
        self.assertFalse(score_multi(ref, obs, include_zone=False, true_zone_rmse_c=1.0)["pass"])
        self.assertTrue(score_multi(ref, obs, include_zone=False, true_zone_rmse_c=0.15)["pass"])

    def test_coupled_json_parser_and_reasoning_effort_validation(self):
        arr = [{"object": "Loop SPM", "field": SPM_FIELD, "schedule": "TEMP_SCH_01"}]
        self.assertEqual(parse_json_edits(json.dumps(arr), "stop"), arr)
        self.assertEqual(parse_json_edits(f"```json\n{json.dumps(arr[0])}\n```", "stop"), arr)
        self.assertIsNone(parse_json_edits(json.dumps(arr), "length"))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, MOONSHOT_API_KEY="offline-fixture"):
            api = MeteredClient(Path(tmp), 1.0)
            with self.assertRaisesRegex(ValueError, "Invalid reasoning_effort"):
                api.call("bad", [{"role": "user", "content": "x"}], reasoning_effort="extreme")


class Stage2DAndVerifierTests(unittest.TestCase):
    def test_pinned_registries_16_models_and_3_climates(self):
        self.assertEqual(len({name for name, _ in DOE_MODELS_16}), 16)
        self.assertEqual(len({name for name, _, _ in CLIMATES_3}), 3)

    def test_score_multi_zero_gas_spurious_consumption_fails_and_max_zone_gate(self):
        ref = [[1, 8 + i // 24, i % 24 + 1, 0, 100.0, 0.0] for i in range(168)]
        spurious_gas = [[1, 8 + i // 24, i % 24 + 1, 0, 100.0, 25.0] for i in range(168)]
        res = score_multi(ref, spurious_gas, include_zone=False)
        self.assertFalse(res["pass"])
        self.assertGreater(res["gas_rmse_w"], 24.0)
        self.assertEqual(res["gas_nrmse"], float("inf"))
        zero_ok = score_multi(ref, ref, include_zone=False, max_zone_rmse_c=0.19)
        self.assertTrue(zero_ok["pass"])
        zone_fail = score_multi(ref, ref, include_zone=False, max_zone_rmse_c=0.25)
        self.assertFalse(zone_fail["pass"])

    def test_max_conditioned_zone_rmse_filters_unconditioned_plenums(self):
        model = {
            "ZoneControl:Thermostat": {"Z1 Ctrl": {"zone_or_zonelist_name": "Z1"}},
        }
        ref_all = {"zones": {"Z1": [21.0] * 168, "PLENUM": [15.0] * 168}}
        obs_all = {"zones": {"Z1": [21.1] * 168, "PLENUM": [25.0] * 168}}
        zmax, zmean, worst = max_conditioned_zone_rmse(ref_all, obs_all, model)
        self.assertAlmostEqual(zmax, 0.1, places=5)
        self.assertAlmostEqual(zmean, 0.1, places=5)
        self.assertEqual(worst, "Z1")

    def test_patched_general_all_classes_and_validation(self):
        model = {
            "Building": {"RefBldg": {}},
            DUAL: {"Z1 Dual": {HEAT: "H1", COOL: "C1"}},
            SPM: {"Loop SPM": {SPM_FIELD: "L1"}},
            "Coil:Cooling:Water": {"C1": {"availability_schedule_name": "AV_ON"}},
            "Fan:VariableVolume": {"F1": {"availability_schedule_name": "AV_ON"}},
            "Controller:OutdoorAir": {"OA1": {"economizer_control_type": "NoEconomizer", "minimum_outdoor_air_schedule_name": "MIN_OA"}},
            "BuildingSurface:Detailed": {"Roof1": {"construction_name": "WALL_C"}},
            "Construction": {"ROOF_C": {}, "WALL_C": {}},
            "Schedule:Compact": {
                "H1": {"schedule_type_limits_name": "Temperature"},
                "C1": {"schedule_type_limits_name": "Temperature"},
                "L1": {"schedule_type_limits_name": "Temperature"},
                "AV_ON": {"schedule_type_limits_name": "Fraction"},
                "MIN_OA": {"schedule_type_limits_name": "Fraction"},
            },
        }
        ok = patched_general(model, [
            {"class": "Coil:Cooling:Water", "object": "C1", "field": "availability_schedule_name", "value": "MIN_OA"},
            {"class": "BuildingSurface:Detailed", "object": "Roof1", "field": "construction_name", "value": "ROOF_C"},
        ])
        self.assertEqual(ok["Coil:Cooling:Water"]["C1"]["availability_schedule_name"], "MIN_OA")
        self.assertEqual(ok["BuildingSurface:Detailed"]["Roof1"]["construction_name"], "ROOF_C")
        ok_econ = patched_general(model, [{"class": "Controller:OutdoorAir", "object": "OA1", "field": "economizer_control_type", "value": "DifferentialDryBulb"}])
        self.assertEqual(ok_econ["Controller:OutdoorAir"]["OA1"]["economizer_control_type"], "DifferentialDryBulb")
        with self.assertRaises(ValueError):
            patched_general(model, [{"class": "Coil:Cooling:Water", "object": "C1", "field": "availability_schedule_name", "value": "H1"}])
        with self.assertRaises(ValueError):
            patched_general(model, [{"class": "Controller:OutdoorAir", "object": "OA1", "field": "economizer_control_type", "value": "InvalidMode"}])
        with self.assertRaises(ValueError):
            patched_general(model, [{"class": "BuildingSurface:Detailed", "object": "Roof1", "field": "construction_name", "value": "MISSING"}])

    def test_anonymize_model_full_and_bm25_50k(self):
        model = {
            "Building": {"SecretDOEBuilding": {"north_axis": 0}},
            "Material": {"R30_Insulation": {"thickness": 0.2}},
            "Construction": {"IEAD_Roof": {"outside_layer": "R30_Insulation"}},
            "BuildingSurface:Detailed": {"Roof": {"construction_name": "IEAD_Roof"}},
            "Schedule:Compact": {"Kitchen_Temp": {"schedule_type_limits_name": "Temperature"}},
            DUAL: {"Z1 Dual": {HEAT: "Kitchen_Temp", COOL: "Kitchen_Temp"}},
        }
        anon, o2a, _ = anonymize_model_full(model)
        dumped = json.dumps(anon)
        for leak in ("SecretDOEBuilding", "R30_Insulation", "IEAD_Roof", "Kitchen_Temp"):
            self.assertNotIn(leak, dumped)
        self.assertIn("0.2", dumped)
        bm50 = model_context(anon, None, "bm25_50k")
        self.assertLessEqual(len(bm50), 50000)
        self.assertIn(o2a["IEAD_Roof"], bm50)

    def test_unknown_object_search_v2_pairs_coupled_spms_and_orphans_first(self):
        broken = {
            DUAL: {"Z1": {HEAT: "COMMON_H", COOL: "COMMON_C"}},
            SPM: {
                "Boiler SPM": {SPM_FIELD: "COMMON_H"},
                "Loop SPM": {SPM_FIELD: "COMMON_H"},
                "Other SPM": {SPM_FIELD: "ORPHAN_UNUSED"},
            },
            "Schedule:Compact": {
                "COMMON_H": {"schedule_type_limits_name": "Temperature"},
                "COMMON_C": {"schedule_type_limits_name": "Temperature"},
                "ORPHAN_GOLD": {"schedule_type_limits_name": "Temperature"},
            },
        }
        # Only ORPHAN_GOLD solves when assigned to both Boiler SPM and Loop SPM.
        def sim(model, day):
            ok = (model[SPM]["Boiler SPM"][SPM_FIELD] == "ORPHAN_GOLD"
                  and model[SPM]["Loop SPM"][SPM_FIELD] == "ORPHAN_GOLD")
            val = 100.0 if ok else 200.0
            return [[1, day + i // 24, i % 24 + 1, 0, val, 50.0] for i in range(168)]
        refs = {d: [[1, d + i // 24, i % 24 + 1, 0, 100.0, 50.0] for i in range(168)] for d in (8, 22)}
        init_fb = diagnostics_split(refs[8], sim(broken, 8), include_zone=False)
        init_res = init_fb["weekday_observed_minus_reference"] + init_fb["weekend_observed_minus_reference"]
        dmg_hid = score_multi(refs[22], sim(broken, 22), include_zone=False)
        out = unknown_object_search_v2(broken, sim, refs, init_res, dmg_hid, max_proposals=5)
        self.assertTrue(out["pass"])
        self.assertTrue(out["pass_at_3"])
        self.assertLessEqual(out["proposals_to_solve"], 2)

    def test_parse_general_edits(self):
        edit = [{"class": "BuildingSurface:Detailed", "object": "Building_Roof",
                 "field": "construction_name", "value": "CONSTR_02"}]
        self.assertEqual(parse_general_edits(f"```json\n{json.dumps(edit)}\n```", "stop"), edit)
        self.assertEqual(parse_general_edits(json.dumps(edit[0]), "stop"), edit)
        self.assertIsNone(parse_general_edits(json.dumps(edit), "length"))

    def test_max_conditioned_zone_rmse_resolves_zonelist_zones_key(self):
        model = {
            "ZoneList": {"CoreZones": {"zones": [{"zone_name": "Z1"}, {"zone_name": "Z2"}]}},
            "ZoneControl:Thermostat": {"Ctrl": {"zone_or_zonelist_name": "CoreZones"}},
        }
        ref_all = {"zones": {"Z1": [21.0] * 168, "Z2": [21.5] * 168, "PLENUM": [14.0] * 168}}
        obs_all = {"zones": {"Z1": [21.05] * 168, "Z2": [21.65] * 168, "PLENUM": [29.0] * 168}}
        zmax, _, worst = max_conditioned_zone_rmse(ref_all, obs_all, model)
        self.assertAlmostEqual(zmax, 0.15, places=5)
        self.assertEqual(worst, "Z2")

    def test_anonymize_model_full_airgap_and_opaque_ids(self):
        model = {
            "Building": {"SecretDOEBuilding": {"north_axis": 0}},
            "Material:AirGap": {"F04_WallAirSpace": {"thermal_resistance": 0.15}},
            "Construction": {"Wall_Asm": {"outside_layer": "F04_WallAirSpace"}},
            "Schedule:Compact": {
                "SchedA": {"schedule_type_limits_name": "Temperature"},
                "SchedB": {"schedule_type_limits_name": "Temperature"},
            },
        }
        anon, o2a, _ = anonymize_model_full(model, opaque_ids=True)
        dumped = json.dumps(anon)
        for leak in ("SecretDOEBuilding", "F04_WallAirSpace", "Wall_Asm", "SchedA", "SchedB"):
            self.assertNotIn(leak, dumped)
        self.assertTrue(o2a["F04_WallAirSpace"].startswith("MAT_"))
        self.assertEqual(len(o2a["SchedA"]), len("SCH_") + 6)
        self.assertNotEqual(o2a["SchedA"], o2a["SchedB"])


if __name__ == "__main__":
    unittest.main()
