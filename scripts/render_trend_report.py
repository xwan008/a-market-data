#!/usr/bin/env python3
"""Render the official trend tables from the validated registry/handoff.

This is a read-only projection. It cannot discover, confirm, rank or route
industries. The research model may append context outside these tables.
"""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

try:
    from scripts import trend_health
    from scripts.industry_lifecycle import (
        REPAIR_LIMIT, industry_expiry_date, industry_repair_dates, industry_review_phase, industry_tracking_active,
    )
    from scripts.validate_trend_publication_pair import blob, validate
    from scripts.trend_research_boundary import research_brief, research_view
except ModuleNotFoundError:
    import trend_health
    from industry_lifecycle import (
        REPAIR_LIMIT, industry_expiry_date, industry_repair_dates, industry_review_phase, industry_tracking_active,
    )
    from validate_trend_publication_pair import blob, validate
    from trend_research_boundary import research_brief, research_view


HEALTH_LABELS = {"正常/未触发": "🟢 正常", "放缓": "🟡 放缓",
                 "衰减": "🟠 衰减", "高风险": "🔴 高风险"}
ADVICE_LABELS = {"持有": "🟢 正常参与", "警戒": "🟡 谨慎参与",
                 "防御": "🟠 暂缓参与", "退出": "🔴 退出预警"}
PENDING = ("待评估", "待评估")


def _observation_labels(row):
    """Read both fields from a verified, assessed observation."""
    return HEALTH_LABELS[row["health"]], ADVICE_LABELS[row["protection_status"]]


def _cell(value):
    return str(value or "—").replace("|", "｜").replace("\n", " ").replace("\r", " ")


def _table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    lines.extend("| " + " | ".join(_cell(v) for v in row) + " |" for row in rows)
    return "\n".join(lines)


def _phase_label(row):
    stage, decision, day = industry_review_phase(row)
    if decision == "PENDING":
        return f"{stage}验证中"
    if decision in {"CONFIRMED", "NOT_CONFIRMED"}:
        label = "确认" if decision == "CONFIRMED" else "未确认"
        return f"{stage}{label}（{day}）"
    return "待核验"


def _change(row):
    life = row.get("industry_lifecycle") or {}
    latest = (life.get("episodes") or [{}])[-1]
    history = latest.get("state_history") or []
    if not history:
        return "延续原有状态"
    event = history[-1]
    before, after = event.get("from"), event.get("to")
    if before is None:
        return "新增"
    change = "维持" if before == after else f"{before} → {after}"
    days = len(industry_repair_dates(row))
    return f"{change}（修复 {days}/{REPAIR_LIMIT}）" if days else change


def render_protection(registry, health=None, health_verified=False, unavailable_reason=None):
    """Project verified auxiliary results only; never alter the formal report."""
    heading = f"### 趋势健康度与应对建议｜{registry['trade_date']}"
    confirmed = trend_health.confirmed_industries(registry)
    if not confirmed:
        return heading + "\n\n本轮无已确认三级行业。"
    if registry.get("schema_version") == 2:
        return heading + "\n\n历史版本仅有主题健康度，三级行业待评估。"

    reason = unavailable_reason or "未取得已核验的同轮保护结果"
    usable = (health_verified and isinstance(health, dict)
              and health.get("trade_date") == registry["trade_date"]
              and health.get("status") == "FORMAL_AUXILIARY_NON_BINDING"
              and isinstance(health.get("latest"), list))
    if health_verified and not usable:
        reason = "保护文件日期、格式或来源状态不匹配"
    changes = {"WORSENED": "恶化", "IMPROVED": "改善", "UNCHANGED": "不变",
               "NOT_COMPARABLE": "不可比较"}
    signals = {"RELATIVE_STRENGTH_DECAY": "相对强度衰减",
               "MOMENTUM_DECAY": "动能衰减", "BREADTH_NARROWING": "广度收缩",
               "SEVERE_SAME_DAY_CONTRACTION": "当日强分歧"}
    rows, missing = [], False
    for industry in confirmed:
        display = industry["industry_name"]
        try:
            item = trend_health.handoff_observation(industry, health) if usable else None
        except (KeyError, TypeError, ValueError):
            item = None
        if item is None:
            missing = True
            rows.append((display, *PENDING, "不可比较", reason))
            continue
        if item["status"] != "ASSESSED":
            rows.append((display, *PENDING, "不可比较", item["reason"]))
            continue
        row = next(r for r in health["latest"] if r["episode_id"] == item["episode_id"])
        trigger = item["reason"]
        if row.get("signals"):
            trigger = "、".join(signals.get(flag, flag) for flag in row["signals"]) + "；" + trigger
        rows.append((display, *_observation_labels(item),
                     changes.get(item["protection_change_vs_previous_observation"], "不可比较"), trigger))
    parts = [heading, _table(["三级行业", "趋势健康度", "应对建议", "保护状态变化", "判断依据"], rows)]
    if not usable or missing:
        parts.append("TREND_HEALTH_UNAVAILABLE：全部或部分当轮保护结果不可用。")
    return "\n\n".join(parts)


def render(registry, handoff, *, health_verified=False):
    """Render the formal industry pool, terminal decisions and priority routes."""
    errors = validate(registry, handoff)
    if errors:
        raise ValueError("正式趋势账本与交接文件不一致：" + "; ".join(errors))
    return _render_tables(registry, handoff, health_verified)


def _pool_summary(active):
    """Count each active industry once, even when it benefits several themes."""
    rows = {row["industry_code"]: row for row in active}
    counts = Counter(row["market_state"] for row in rows.values())
    lines = [f"在跟 {len(rows)} 个行业，趋势确认 {counts['趋势确认']} 个，"
             f"候选趋势 {counts['候选趋势']} 个，观察 {counts['观察']} 个。"]
    groups = defaultdict(list)
    for row in rows.values():
        stage, decision, _ = industry_review_phase(row)
        if decision == "PENDING":
            groups[stage].append(row["industry_name"])
        elif days := len(industry_repair_dates(row)):
            groups[days].append(row["industry_name"])
    labels = [("D1", "首次验证 D1"), ("D2", "首次验证 D2（下个有效收盘到期）")]
    labels.extend((day, f"确认后修复 {day}/{REPAIR_LIMIT}") for day in range(1, REPAIR_LIMIT))
    for key, label in labels:
        if names := groups.get(key):
            lines.append(f"{label} 共 {len(names)} 个，{'、'.join(sorted(names))}。")
    return "  \n".join(lines)


def _render_tables(registry, handoff, health_verified):
    active, expired, tracked = [], [], []
    for theme in registry["trends"]:
        name = theme["trend_name"]
        for row in theme.get("industry_assessments") or []:
            display = name + "－" + row["industry_name"]
            phase = _phase_label(row)
            evidence = row.get("market_reason") or row.get("benefit_reason")
            if not industry_tracking_active(row):
                if industry_expiry_date(row) == registry["trade_date"]:
                    label = "修复到期" if industry_review_phase(row)[1] == "CONFIRMED" else phase
                    expired.append((display, label, evidence))
                continue
            tracked.append(row)
            active.append((display, row["market_state"], phase, evidence, _change(row)))
    order = {"趋势确认": 0, "候选趋势": 1, "观察": 2}
    active.sort(key=lambda row: order[row[1]])
    parts = [f"### 完整趋势池｜{registry['trade_date']}",
             _pool_summary(tracked),
             _table(["主题－三级行业", "当前市场状态", "首次验证", "核心证据", "本轮变化"], active)]
    if expired:
        parts += ["### 验证期限退出", _table(["退出对象", "期限结论", "依据"], expired)]
    scores = registry.get("priority_scores") if health_verified else None
    headers = ["排名", "方向", "趋势健康度", "应对建议", "交接行业"]
    if scores:
        headers.extend(["方向基础分", "方向健康扣分", "方向最终分"])
    priority = []
    ids = {t["trend_name"]: t["episode_id"] for t in registry["trends"]}
    for signal in handoff["signals"]:
        for code, name in zip(signal["industry_codes"], signal["industry_names"]):
            item = signal.get("industry_health", {}).get(code, {})
            labels = (_observation_labels(item) if health_verified and item.get("status") == "ASSESSED"
                      else PENDING)
            row = [signal["rank"], signal["trend_name"], *labels, name]
            if scores:
                score = scores[ids[signal["trend_name"]]]
                row.extend([f"{score['base']:.2f}", f"{score['health_penalty']:g}", f"{score['total']:.2f}"])
            priority.append(row)
    parts += ["### 当期新仓优先榜",
              _table(headers, priority) if priority else "本轮无入选方向。"]
    return "\n\n".join(parts)


def render_report(registry, handoff, health=None, health_verified=False, unavailable_reason=None):
    """Every user-facing report includes the independent protection section."""
    if health_verified and isinstance(health, dict) and not validate(registry, handoff, health):
        tables = _render_tables(registry, handoff, True)
    else:
        if health_verified:
            unavailable_reason = "健康度与正式交接不匹配"
        health_verified = False
        tables = render(registry, handoff)
    return tables + "\n\n" + render_protection(registry, health, health_verified, unavailable_reason)


def research_input(registry, handoff, *, compact=False, industry=None):
    """Previous close active industry rows, after independent discovery."""
    errors = validate(registry, handoff)
    if errors:
        raise ValueError("正式趋势账本与交接文件不一致：" + "; ".join(errors))
    view = research_view(registry)
    if industry:
        rows = [r for r in view["active_industries"] if r["assessment"]["industry_code"] == industry]
        if not rows:
            raise ValueError("行业不在有效工作集内")
        themes = {r["theme_episode_id"] for r in rows}
        view["active_industries"] = rows
        view["active_themes"] = [t for t in view["active_themes"] if t["episode_id"] in themes]
    return research_brief(view) if compact else view


RUNTIME_SCRIPTS = ("render_trend_report.py", "industry_lifecycle.py", "trend_research_boundary.py",
                   "trend_registry.py", "auxiliary_evidence.py", "trend_health.py", "trend_priority.py",
                   "validate_trend_publication_pair.py", "validate_trend_state_migrations.py")


def export_research_bundle(registry_path, handoff_path, destination, *, verify=False):
    """Export or verify the same files against this checkout, never against the bundled code."""
    registry_raw = registry_path.read_bytes()
    handoff_raw = handoff_path.read_bytes()
    view = research_input(json.loads(registry_raw), json.loads(handoff_raw), compact=True)
    scripts = {name: Path(__file__).resolve().with_name(name).read_bytes() for name in RUNTIME_SCRIPTS}
    source = {
        "trade_date": view["trade_date"],
        "registry_blob_sha": blob(registry_raw),
        "handoff_blob_sha": blob(handoff_raw),
        "script_blob_shas": {name: blob(raw) for name, raw in scripts.items()},
        "active_industry_count": len(view["active_industries"]),
    }
    files = {"runtime/trend_registry.json": registry_raw, "runtime/trend_handoff.json": handoff_raw,
             **{"runtime/scripts/" + name: raw for name, raw in scripts.items()},
             "active_industry_input.json": json.dumps(view, ensure_ascii=False, indent=0).encode(),
             "source.json": json.dumps(source, ensure_ascii=False).encode()}
    if not verify:
        destination.mkdir(parents=True, exist_ok=False)
        (destination / "runtime/scripts").mkdir(parents=True)
    for name, expected in files.items():
        path = destination / name
        if verify:
            if not path.is_file() or path.read_bytes() != expected:
                raise ValueError("RESEARCH_BUNDLE_MISMATCH:" + name)
        else:
            path.write_bytes(expected)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--handoff", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--research-input", action="store_true")
    mode.add_argument("--research-brief", action="store_true", help="Compact model input, as in the bundle")
    mode.add_argument("--industry", help="Full active context for one SW3 code")
    mode.add_argument("--research-bundle", type=Path, help="Export a read-only research view and program runtime")
    mode.add_argument("--verify-research-bundle", type=Path, help="Compare a bundle with the trusted checkout")
    parser.add_argument("--health", type=Path, help="Health from the same verified publication")
    parser.add_argument("--health-verified", action="store_true", help="Caller verified the published files and exact input revision")
    parser.add_argument("--health-unavailable-reason", help="Actual auxiliary verification failure, if any")
    args = parser.parse_args()
    if args.verify_research_bundle:
        export_research_bundle(args.registry, args.handoff, args.verify_research_bundle, verify=True)
        print("RESEARCH_BUNDLE_VERIFIED")
        return
    if args.research_bundle:
        export_research_bundle(args.registry, args.handoff, args.research_bundle)
        return
    registry = json.loads(args.registry.read_text("utf-8"))
    handoff = json.loads(args.handoff.read_text("utf-8"))
    if args.research_input or args.research_brief or args.industry:
        view = research_input(registry, handoff, compact=args.research_brief, industry=args.industry)
        print(json.dumps(view, ensure_ascii=False, indent=0))
    else:
        health = None
        reason = args.health_unavailable_reason
        if args.health and args.health_verified:
            try:
                health = json.loads(args.health.read_text("utf-8"))
            except (OSError, ValueError) as exc:
                reason = f"保护文件读取失败：{exc}"
        print(render_report(registry, handoff, health,
                     args.health_verified and health is not None, reason))


if __name__ == "__main__":
    main()
