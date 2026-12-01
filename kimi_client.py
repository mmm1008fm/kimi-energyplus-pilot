"""Metered Kimi calls with durable reservations and idempotent local replay."""

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing

import httpx
from openai import OpenAI, RateLimitError, APIStatusError

MODEL = "kimi-k3.1-pro"
BASE = "https://api.moonshot.ai/v1"
OUTPUT_LIMIT = 12000
VALID_EFFORTS = ("none", "minimal", "low", "high", "max")


class MeteredClient:
    def __init__(self, directory, budget):
        self.budget = budget
        self.db = directory / "calls.sqlite"
        key = os.environ.get("MOONSHOT_API_KEY")
        if not key and os.name == "nt":
            from windows_key import load
            key = load()
        if not key:
            raise RuntimeError("Set MOONSHOT_API_KEY or save it with the Windows launcher")
        self.client = OpenAI(api_key=key, base_url=BASE,
                             max_retries=0, timeout=900)
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS calls (key TEXT PRIMARY KEY, cost REAL, record TEXT)")

    def call(self, label, messages, short_limit=None, reasoning_effort="high"):
        if reasoning_effort not in VALID_EFFORTS:
            raise ValueError(f"Invalid reasoning_effort: {reasoning_effort}")
        payload = {"model": MODEL, "messages": messages, "reasoning_effort": reasoning_effort,
                   "max_completion_tokens": OUTPUT_LIMIT}
        payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        key = hashlib.sha256(json.dumps([label, payload], sort_keys=True).encode()).hexdigest()
        with closing(sqlite3.connect(self.db)) as con, con:
            row = con.execute("SELECT record FROM calls WHERE key=?", (key,)).fetchone()
        if row:
            if row[0] is None:
                raise RuntimeError(f"{label}: unresolved billing reservation; inspect the provider ledger before retrying")
            record = json.loads(row[0])
            # Records written before transport IDs were tracked used this key
            # for the completion ID returned in the JSON body.
            if "completion_id" not in record:
                record["completion_id"] = record.pop("request_id", None)
            return {**record, "payload_sha256": payload_hash, "replayed": True}
        estimate = self.client.with_options(max_retries=3).post("/tokenizers/estimate-token-count", cast_to=httpx.Response,
                                    body={"model": MODEL, "messages": messages}).json()["data"]["total_tokens"]
        if short_limit and estimate > short_limit:
            raise ValueError(f"{label}: short-context limit exceeded ({estimate})")
        if estimate + OUTPUT_LIMIT > 1048576:
            raise ValueError(f"{label}: model context limit exceeded")
        reserve = ((estimate + 256) * 2 + OUTPUT_LIMIT * 10) / 1e6
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            total = con.execute("SELECT coalesce(sum(cost),0) FROM calls").fetchone()[0]
            if total + reserve > self.budget:
                raise RuntimeError(f"Budget cap: committed USD {total:.4f}, next reserve {reserve:.4f}")
            con.execute("INSERT INTO calls VALUES (?,?,NULL)", (key, reserve))
        started = time.monotonic()
        for attempt in range(10):
            try:
                answer = self.client.chat.completions.create(**payload)
                break
            except RateLimitError as exc:
                if attempt == 9:
                    self.release(key)
                    raise
                retry = exc.response.headers.get("retry-after", "")
                if retry == "0":
                    time.sleep(0)
                else:
                    hdr_wait = float(retry) if retry.isdigit() else 0.0
                    time.sleep(max(hdr_wait, min(60, 2 ** (attempt + 1))))
            except APIStatusError as exc:
                if 400 <= exc.status_code < 500 and exc.status_code != 408:
                    self.release(key)
                raise
        usage = answer.usage.model_dump()
        details = usage.get("prompt_tokens_details") or {}
        completion_details = usage.get("completion_tokens_details") or {}
        cached = details.get("cached_tokens") or 0
        reasoning_tokens = completion_details.get("reasoning_tokens")
        cost = ((usage["prompt_tokens"]-cached)*2 + cached*0.2 + usage["completion_tokens"]*10)/1e6
        record = {"request_id": getattr(answer, "_request_id", None), "completion_id": answer.id,
                  "created_unix": answer.created, "payload_sha256": payload_hash,
                  "model": answer.model, "reasoning_effort": reasoning_effort,
                  "usage": usage, "reasoning_tokens": reasoning_tokens,
                  "dispatch_attempts": attempt + 1,
                  "cost_usd": cost, "elapsed_s": round(time.monotonic()-started, 3),
                  "finish_reason": answer.choices[0].finish_reason,
                  "content": answer.choices[0].message.content or ""}
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("UPDATE calls SET cost=?,record=? WHERE key=?", (cost,json.dumps(record),key))
        return {**record, "replayed": False}

    def release(self, key):
        with closing(sqlite3.connect(self.db)) as con, con:
            con.execute("DELETE FROM calls WHERE key=? AND record IS NULL", (key,))
