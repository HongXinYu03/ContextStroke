"""Pull a selection JSON out of a model reply and map option numbers back to tracks."""

from __future__ import annotations

import json
import re


def parse_selection(text: str, *, reasoning: str | None, option_to_track_id: dict[str, str], option_to_signature: dict[str, str]) -> dict:
    thinking, body = _split_think(text)
    if reasoning:
        thinking = "\n".join(part for part in (thinking, reasoning) if part)
    payload, warnings = _extract_json(body)
    valid = set(option_to_track_id)
    if payload is None:
        return _failure(text, thinking, warnings or ["回复里没有可解析的 JSON。"])

    best = _normalize(payload.get("best_choice"), valid)
    ranking = _ranking(payload.get("top3_ranking"), valid)
    if best and best not in ranking:
        ranking = [best, *[item for item in ranking if item != best]]
    elif best is None and ranking:
        best = ranking[0]
        warnings.append("best_choice 缺失，已用 top3 的第一项。")
    ranking = ranking[:3]
    if best is None:
        warnings.append("没有合法的候选编号。")
        return _failure(text, thinking, warnings, payload)

    evals = _evals(payload.get("top3_eval"), valid)
    top3 = []
    for rank, option in enumerate(ranking, start=1):
        detail = evals.get(option, {})
        top3.append(
            {
                "rank": rank,
                "option": option,
                "track_id": option_to_track_id[option],
                "signature": option_to_signature[option],
                "plausibility_score": detail.get("plausibility_score"),
                "is_physically_plausible": detail.get("is_physically_plausible"),
                "perceived_behavior": detail.get("perceived_behavior") or "",
                "reason": detail.get("reason") or "",
            }
        )
    eliminated = []
    for item in payload.get("eliminated_implausible") or []:
        if not isinstance(item, dict):
            continue
        option = _normalize(item.get("option"), valid)
        if option is None:
            warnings.append(f"丢弃越界淘汰编号：{item.get('option')}")
            continue
        eliminated.append(
            {
                "option": option,
                "track_id": option_to_track_id[option],
                "signature": option_to_signature[option],
                "reason": str(item.get("reason") or ""),
            }
        )
        if len(eliminated) >= 5:
            break
    return {
        "status": "ok",
        "best_option": best,
        "best_track_id": option_to_track_id[best],
        "best_signature": option_to_signature[best],
        "top3": top3,
        "inferred_intent": str(payload.get("inferred_intent") or ""),
        "selection_rationale": str(payload.get("selection_rationale") or ""),
        "eliminated": eliminated,
        "parse_warnings": warnings,
        "parsed_json": payload,
        "thinking": thinking or None,
        "raw_response": text,
    }


def _failure(text: str, thinking: str, warnings: list[str], payload: dict | None = None) -> dict:
    return {
        "status": "parse_error",
        "best_option": None,
        "best_track_id": None,
        "best_signature": None,
        "top3": [],
        "inferred_intent": "",
        "selection_rationale": "",
        "eliminated": [],
        "parse_warnings": warnings,
        "parsed_json": payload,
        "thinking": thinking or None,
        "raw_response": text,
    }


def _split_think(text: str) -> tuple[str, str]:
    parts = re.findall(r"<think>([\s\S]*?)</think>", text)
    body = re.sub(r"<think>[\s\S]*?</think>", "", text)
    if "<think>" in body and "</think>" not in body:
        head, _, tail = body.partition("<think>")
        parts.append(tail)
        body = head
    return "\n".join(part.strip() for part in parts if part.strip()), body.strip()


def _extract_json(text: str) -> tuple[dict | None, list[str]]:
    warnings: list[str] = []
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    candidates = []
    if fenced:
        candidates.append(fenced.group(1).strip())
    candidates.append(text.strip())
    balanced = _balanced_object(text)
    if balanced:
        candidates.append(balanced)
    for candidate in candidates:
        parsed = _loads(candidate)
        if isinstance(parsed, dict):
            return parsed, warnings
    warnings.append("JSON 解析失败。")
    return None, warnings


def _loads(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            return None


def _balanced_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for index, char in enumerate(text[start:], start=start):
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def _normalize(raw, valid: set[str]) -> str | None:
    if raw is None:
        return None
    match = re.search(r"(\d+)", str(raw))
    if not match:
        return None
    option = f"#{int(match.group(1))}"
    if option not in valid:
        return None
    return option


def _ranking(raw, valid: set[str]) -> list[str]:
    if not isinstance(raw, list):
        return []
    found: list[str] = []
    for item in raw:
        option = _normalize(item, valid)
        if option and option not in found:
            found.append(option)
    return found


def _evals(raw, valid: set[str]) -> dict[str, dict]:
    if not isinstance(raw, list):
        return {}
    out: dict[str, dict] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        option = _normalize(item.get("option"), valid)
        if option:
            out[option] = item
    return out
