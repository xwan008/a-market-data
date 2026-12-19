#!/usr/bin/env python3
"""Validate published routes and the registry, health and handoff before a new publication.

The publishing adapter always supplies all three documents. The real GitHub
branch-update/readback stage is separate; a PASS here is not proof of a publish.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

try:
    from scripts import trend_health, trend_priority
    from scripts.industry_lifecycle import industry_route_lifecycle, industry_review_phase
except ModuleNotFoundError:
    import trend_health, trend_priority
    from industry_lifecycle import industry_route_lifecycle, industry_review_phase

SW3_CONTRACT = "SW3_V1"


def blob(raw):
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def verify_close_input(registry, root, *, publication=False):
    """Bind a new close to the exact model input or its raw audit fallback."""
    data = root / "data/research"
    expected = registry["scan_audit"].get("source_latest_blob_sha")
    audit = (data / "sector_discovery_audit.json").read_bytes()
    audit_sha = blob(audit)
    sector = json.loads(audit)
    if sector["trade_date"] != registry["trade_date"]:
        raise ValueError("TREND_AUDIT_DATE_MISMATCH")
    market_path = "data/research/sector_discovery_audit.json"
    if expected != audit_sha:
        market_path = "data/research/sector_discovery_model_input.jsonl"
        view = (root / market_path).read_bytes()
        if expected != blob(view):
            raise ValueError("TREND_CLOSE_INPUT_SHA_MISMATCH")
        meta = json.loads(view.partition(b"\n")[0])
        if meta["trade_date"] != registry["trade_date"] or meta["source_blob"] != audit_sha:
            raise ValueError("TREND_MODEL_AUDIT_MISMATCH")
    if publication:
        if __package__:
            from .validate_trend_discovery_checkpoint import validate_close
        else:
            from validate_trend_discovery_checkpoint import validate_close
        try:
            snapshot = (data / "theme_evidence_snapshot.json").read_bytes()
            auxiliary = json.loads(snapshot)
        except (OSError, ValueError):
            snapshot, auxiliary = None, None
        errors = validate_close(registry, market_path=market_path, snapshot=auxiliary)
        if errors:
            raise ValueError("; ".join(errors))
        # GitHub /blob/ links take a commit or ref, never a file's own Git object ID.
        refs = set(re.findall(r"github\.com/xwan008/a-market-data/blob/([0-9a-f]{40})/",
                              json.dumps(registry, ensure_ascii=False)))
        if refs.intersection({expected, audit_sha}) or (snapshot and blob(snapshot) in refs):
            raise ValueError("EVIDENCE_URL_USES_FILE_BLOB_AS_COMMIT")
    return sector


def build_handoff(registry, health):
    """Project the verified order without changing any industry membership."""
    if registry["trade_date"] != health["trade_date"]:
        raise ValueError("HEALTH_HANDOFF_DATE_MISMATCH")
    signals = []
    for theme in trend_priority.ordered_selection(registry):
        allowed = trend_priority.eligible_industries(theme)
        name = theme["trend_name"]
        names = [row["industry_name"] for row in allowed]
        lifecycles = [industry_route_lifecycle(row) for row in allowed]
        signals.append({
            "rank": len(signals) + 1,
            "trend_name": name,
            "trend_state": theme["trend_state"],
            "market_state": "趋势确认",
            "industry_codes": [row["industry_code"] for row in allowed],
            "industry_names": names,
            "mapping_status": "resolved",
            "mapping_note": "仅交接" + "、".join(
                life["d123_stage"] + "确认的" + label
                for label, life in zip(names, lifecycles)
            ) + "。",
            "theme_market_state": theme["market_state"],
            "industry_display_names": [name + " - " + label for label in names],
            "industry_lifecycles": lifecycles,
            "theme_health": trend_health.handoff_observation(theme, health),
        })
    return {
        "schema_version": 1,
        "result_kind": "a_share_trend_handoff",
        "trade_date": registry["trade_date"],
        "generated_at": registry["generated_at"],
        "source": {"task": "A股板块趋势榜"},
        "signals": signals,
    }


def validate(registry, handoff, health=None, *, require_health=False, sector=None):
    errors = []
    if registry.get("schema_version") != 2 or handoff.get("schema_version") != 1:
        errors.append("schema_version_mismatch")
    if registry.get("result_kind") != "a_share_trend_registry":
        errors.append("registry_result_kind_invalid")
    if handoff.get("result_kind") != "a_share_trend_handoff":
        errors.append("handoff_result_kind_invalid")
    if registry.get("status") != "COMPLETE":
        errors.append("registry_not_complete")
    if (not registry.get("trade_date") or
            registry.get("trade_date") != handoff.get("trade_date")):
        errors.append("trade_date_mismatch")
    scan = registry.get("scan_audit") or {}
    if scan.get("full_market_scan_completed") is not True:
        errors.append("full_market_scan_incomplete")
    gate = scan.get("state_migration_gate") or {}
    if gate.get("mode") != "full_close" or gate.get("current_trade_date") != registry.get("trade_date"):
        errors.append("migration_gate_missing")
    trends = registry.get("trends")
    signals = handoff.get("signals")
    if not isinstance(trends, list) or not isinstance(signals, list):
        return errors + ["trends_or_signals_not_list"]
    if not all(isinstance(x, dict) for x in trends + signals):
        return errors + ["trends_or_signals_invalid_items"]
    if ((require_health or health is not None or any("theme_health" in s for s in signals))
            and not all("theme_health" in s for s in signals)):
        errors.append("incomplete_health_handoff")
    names = [t.get("trend_name") for t in trends]
    if len(set(names)) != len(names):
        errors.append("duplicate_registry_trend")
    if any(t.get("market_state") not in {"趋势确认","候选趋势","观察"} or t.get("lifecycle_status") == "已失效" for t in trends):
        errors.append("nontracking_persisted")
    if scan.get("sw3_lifecycle_contract") != SW3_CONTRACT:
        errors.append("sw3_contract_required")
    if scan.get("active_research_contract") != "ACTIVE_ONLY_V1":
        errors.append("active_research_contract_required")
    for theme in trends:
        if any(theme.get(key) is not None for key in ("backfill_audit", "d123_backfill_audit")):
            errors.append(f"{theme.get('trend_name')}:historical_backfill_not_allowed")
        rows = theme.get("industry_assessments") or []
        codes, labels = theme.get("industry_codes") or [], theme.get("industry_names") or []
        if (not isinstance(rows, list) or len(codes) != len(labels)
                or len(rows) != len(codes)
                or any(not isinstance(a, dict) for a in rows)
                or [(a.get("industry_code"), a.get("industry_name")) for a in rows] != list(zip(codes, labels))):
            errors.append(f"{theme.get('trend_name')}:industry_identity_mismatch")
            continue
        for row in rows:
            life = row.get("industry_lifecycle") or {}
            episodes = life.get("episodes")
            if (set(life) != {"episodes"} or not isinstance(episodes, list)
                    or len(episodes) != 1 or not isinstance(episodes[0], dict)
                    or any(episodes[0].get(key) is not None for key in ("backfill_audit", "d123_backfill_audit"))
                    or industry_review_phase(row)[1] not in {"PENDING", "CONFIRMED", "NOT_CONFIRMED"}):
                errors.append(f"{row.get('industry_code')}:independent_industry_episode_required")
    ids = [t.get("episode_id") for t in trends]
    if not all(isinstance(x, str) and x for x in ids) or len(set(ids)) != len(ids):
        errors.append("duplicate_or_missing_episode_ids")
    for theme in trends:
        issue = trend_priority.selection_error(theme)
        if issue:
            errors.append(f"{theme.get('trend_name')}:{issue}")
    expected_health = {}
    if health is not None:
        try:
            expected_ids = [t["episode_id"] for t in trends if t["market_state"] == "趋势确认"]
            if (health["trade_date"] != registry["trade_date"] or health["schema_version"] != trend_health.SCHEMA
                    or health["status"] != "FORMAL_AUXILIARY_NON_BINDING"
                    or [r["episode_id"] for r in health["latest"]] != expected_ids
                    or health["daily_observations"][-1] != {"trade_date": registry["trade_date"], "trends": health["latest"]}):
                errors.append("health_publication_mismatch")
            for theme in trends:
                if theme["market_state"] == "趋势确认" or theme.get("in_new_position_priority") is True:
                    expected_health[theme["trend_name"]] = trend_health.handoff_observation(theme, health)
            trend_health.validate_latest(registry, health, sector)
        except ValueError as exc:
            errors.append("health_publication_invalid:" + str(exc))
        except (KeyError, TypeError, AttributeError, IndexError, OverflowError):
            errors.append("health_publication_invalid")
    try:
        priority = trend_priority.ordered_selection(
            registry, {s["trend_name"]: s.get("theme_health") for s in signals})
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        return errors + ["priority_invalid:" + str(exc)]
    actual = [s.get("trend_name") for s in signals]
    expected = [t.get("trend_name") for t in priority]
    if actual != expected:
        errors.append("priority_names_or_order_mismatch")
    if len(set(actual)) != len(actual):
        errors.append("duplicate_handoff_signal")
    lookup = {t.get("trend_name"): t for t in priority}
    for n, signal in enumerate(signals, start=1):
        name = signal.get("trend_name")
        if not isinstance(name, str) or not name.strip() or signal.get("mapping_status") != "resolved":
            errors.append(f"{name}:theme_route_not_resolved")
            continue
        source = lookup.get(name)
        if type(signal.get("rank")) is not int or signal["rank"] != n:
            errors.append(f"{name}:nonsequential_rank")
        if source is None:
            continue
        try:
            if name in expected_health and signal.get("theme_health") != expected_health[name]:
                errors.append(f"{name}:health_handoff_mismatch")
            if "theme_health" in signal:
                trend_health.validate_observation(source, signal["theme_health"])
        except ValueError as exc:
            errors.append(f"{name}:invalid_health_handoff:{exc}")
        except (KeyError, TypeError, AttributeError):
            errors.append(f"{name}:invalid_health_handoff")
        if signal.get("theme_market_state") != source.get("market_state"):
            errors.append(f"{name}:theme_market_state_mismatch")
        if signal.get("market_state") != "趋势确认":
            errors.append(f"{name}:route_market_state_not_confirmed")
        if signal.get("trend_state") != source.get("trend_state"):
            errors.append(f"{name}:trend_state_mismatch")
        allowed = trend_priority.eligible_industries(source)
        expected_codes = [x.get("industry_code") for x in allowed]
        expected_names = [x.get("industry_name") for x in allowed]
        codes = signal.get("industry_codes")
        labels = signal.get("industry_names")
        if codes != expected_codes or labels != expected_names:
            errors.append(f"{name}:confirmed_route_order_or_membership_mismatch")
        expected_display_names = [name + " - " + label for label in expected_names]
        if signal.get("industry_display_names") != expected_display_names:
            errors.append(f"{name}:industry_display_names_mismatch")
        route_lifecycles = signal.get("industry_lifecycles")
        expected_lifecycles = [industry_route_lifecycle(row) for row in allowed]
        if route_lifecycles != expected_lifecycles:
            errors.append(f"{name}:industry_lifecycle_handoff_mismatch")
        if (not isinstance(codes, list) or not codes or
                not isinstance(labels, list) or len(codes) != len(labels)):
            errors.append(f"{name}:invalid_industry_route")
        elif not all(isinstance(code, str) and re.fullmatch(r"S\d{6}", code) for code in codes):
            errors.append(f"{name}:not_sw_level3_code")
        elif len(codes) != len(set(codes)):
            errors.append(f"{name}:theme_route_identity_mismatch_or_duplicate")
        if source.get("lifecycle_status") == "已失效":
            errors.append(f"{name}:invalidated_theme_handed_off")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--handoff", required=True)
    parser.add_argument("--health", type=Path)
    parser.add_argument("--close-input-root", type=Path)
    args = parser.parse_args()
    receipt = {}
    try:
        raw = {"registry": Path(args.registry).read_bytes(), "handoff": Path(args.handoff).read_bytes()}
        a = json.loads(raw["registry"].decode("utf-8"))
        b = json.loads(raw["handoff"].decode("utf-8"))
        if args.health:
            raw["health"] = args.health.read_bytes()
            health = json.loads(raw["health"].decode("utf-8"))
            if not isinstance(health, dict):
                raise ValueError("INVALID_HEALTH_FILE")
        else:
            health = None
        sector = None
        if args.close_input_root:
            if health is None:
                raise ValueError("TREND_CLOSE_HEALTH_REQUIRED")
            sector = verify_close_input(a, args.close_input_root, publication=True)
        errors = validate(a, b, health, sector=sector)
        if not errors and args.close_input_root:
            if a.get("priority_scores") != trend_priority.calculate_scores(a, health, sector):
                raise ValueError("priority_source_mismatch")
            # Hash exactly the validated bytes, before transport or any re-read.
            receipt = {f"proposed_{name}_blob_sha": blob(data) for name, data in raw.items()}
            receipt["trade_date"] = a["trade_date"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        errors = ["input_error:" + str(exc)]
    print(json.dumps({"status": "PASS" if not errors else "BLOCKED",
                      "checks": "PREPUBLICATION",
                      "errors": errors, **receipt}, ensure_ascii=False))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
