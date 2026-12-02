"""Tolerant extraction of a JSON array from LLM text output — shared by the
discover and dupes_scan finders. Handles code fences, a prose preamble, and a
{"key": [...]} wrapper; returns [] when no JSON array of objects is found."""
import json
import re


def extract_json_array(raw):
    text = re.sub(r"```(?:json)?", "", raw).strip()
    try:
        val = json.loads(text)
        if isinstance(val, list):
            return val
        if isinstance(val, dict):
            for v in val.values():
                if isinstance(v, list):
                    return v
    except json.JSONDecodeError:
        pass
    for start in (i for i, ch in enumerate(text) if ch == "["):
        depth = 0
        for end in range(start, len(text)):
            if text[end] == "[":
                depth += 1
            elif text[end] == "]":
                depth -= 1
                if depth == 0:
                    try:
                        val = json.loads(text[start:end + 1])
                    except json.JSONDecodeError:
                        break
                    if isinstance(val, list) and (not val or isinstance(val[0], dict)):
                        return val
                    break
    return []
