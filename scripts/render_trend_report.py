#!/usr/bin/env python3
"""Render the official trend tables from the validated registry/handoff.

This is a read-only projection. It cannot discover, confirm, rank or route
industries. The research model may append context outside these tables.
"""
import argparse
import hashlib
import shutil
import json
from pathlib import Path

try:
    from scripts.industry_lifecycle import industry_review_phase, industry_tracking_active
    from scripts.validate_trend_publication_pair import validate
    from scripts.trend_research_boundary import research_view
except ModuleNotFoundError:
    from industry_lifecycle import industry_review_phase, industry_tracking_active
    from validate_trend_publication_pair import validate
    from trend_research_boundary import research_view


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
    return "维持" if before == after else f"{before} → {after}"


def render_protection(registry, health=None, health_verified=False, unavailable_reason=None):
    """Project verified auxiliary results only; never alter the formal report."""
    heading = f"### 趋势健康度与应对建议｜{registry['trade_date']}"
    confirmed = [t for t in registry["trends"] if t.get("market_state") == "趋势确认"]
    if not confirmed:
        return heading + "\n\n本轮无已确认主题。"

    reason = unavailable_reason or "未取得已核验的同轮保护结果"
    usable = (health_verified and isinstance(health, dict)
              and health.get("trade_date") == registry["trade_date"]
              and health.get("status") == "FORMAL_AUXILIARY_NON_BINDING"
              and isinstance(health.get("latest"), list))
    if health_verified and not usable:
        reason = "保护文件日期、格式或来源状态不匹配"
    latest = health["latest"] if usable else []
    changes = {"WORSENED": "恶化", "IMPROVED": "改善", "UNCHANGED": "不变",
               "NOT_COMPARABLE": "不可比较"}
    signals = {"RELATIVE_STRENGTH_DECAY": "相对强度衰减",
               "MOMENTUM_DECAY": "动能衰减", "BREADTH_NARROWING": "广度收缩",
               "SEVERE_SAME_DAY_CONTRACTION": "当日强分歧"}
    rows, missing = [], False
    for theme in confirmed:
        core = set((theme.get("confirmation_audit") or {}).get("core_industry_codes")
                   or theme.get("industry_codes") or [])
        names = {a["industry_code"]: a.get("industry_name") or a["industry_code"]
                 for a in theme.get("industry_assessments") or []
                 if a.get("market_state") == "趋势确认" and a.get("industry_code") in core}
        display = theme["trend_name"] + ("－" + "、".join(names[c] for c in sorted(names)) if names else "")
        if theme.get("trend_basis", "A_SHARE") != "A_SHARE":
            rows.append((display, *PENDING, "不可比较", "商品第一锚未评估"))
            continue
        matches = [x for x in latest if isinstance(x, dict)
                   and x.get("episode_id") == theme.get("episode_id")]
        row = matches[0] if len(matches) == 1 else {}
        status = row.get("protection_status")
        # A same-date file can still describe a different formal revision.
        valid = (isinstance(row.get("confirmed_core_industry_codes"), list)
                 and sorted(row["confirmed_core_industry_codes"]) == sorted(names)
                 and row.get("formal_market_state") == "趋势确认"
                 and ((row.get("status") == "ASSESSED" and status in ADVICE_LABELS
                       and row.get("health") in HEALTH_LABELS
                       and bool(names) and bool(row.get("protection_reason")))
                      or (row.get("status") in {"NO_CONFIRMED_CORE_SW3", "INSUFFICIENT_HISTORY",
                                                "INCOMPLETE_CORE_COVERAGE", "TREND_HEALTH_UNAVAILABLE"}
                          and status == "待评估" and bool(row.get("reason")))))
        if not valid:
            missing = True
            rows.append((display, *PENDING, "不可比较",
                         "保护结果缺失、重复或核心行业不匹配" if usable else reason))
            continue
        if row["status"] != "ASSESSED":
            rows.append((display, *PENDING, "不可比较", row["reason"]))
            continue
        trigger = row["protection_reason"]
        flags = row.get("signals") or []
        if isinstance(flags, list) and flags:
            trigger = "、".join(signals.get(flag, str(flag)) for flag in flags) + "；" + trigger
        rows.append((display, *_observation_labels(row),
                     changes.get(row.get("protection_change_vs_previous_observation"), "不可比较"),
                     trigger))
    parts = [heading, _table(["主题－核心三级行业", "趋势健康度", "应对建议", "保护状态变化", "判断依据"], rows)]
    if not usable or missing:
        parts.append("TREND_HEALTH_UNAVAILABLE：全部或部分当轮保护结果不可用。")
    return "\n\n".join(parts)


def _priority_summary(signal, health_verified):
    """Scope both columns to the same covered industries without changing route order."""
    industries = "、".join(signal["industry_names"])
    observation = signal.get("theme_health") or {}
    if not health_verified or observation.get("status") != "ASSESSED":
        return (*PENDING, industries)
    core = set(observation["confirmed_core_industry_codes"])
    covered = [name for code, name in zip(signal["industry_codes"], signal["industry_names"])
               if code in core]
    if not covered:
        return (*PENDING, industries)
    if len(covered) != len(signal["industry_codes"]):
        industries += "（两项仅适用于" + "、".join(covered) + "，其余待评估）"
    return (*_observation_labels(observation), industries)


def render(registry, handoff, *, health_verified=False):
    """Render the formal industry pool, terminal decisions and priority routes."""
    errors = validate(registry, handoff)
    if errors:
        raise ValueError("正式趋势账本与交接文件不一致：" + "; ".join(errors))
    return _render_tables(registry, handoff, health_verified)


def _review_note(row, support, day):
    """Only annotate a previously confirmed industry. Never change its state or routing."""
    _, decision, confirmed_on = industry_review_phase(row)
    if decision != "CONFIRMED" or not confirmed_on or confirmed_on >= day:
        return ""
    if "MARKET_STRUCTURE" not in support:
        return "【待复核·缺少当日结构支持】" if row["market_state"] == "趋势确认" else "【待复核·缺少修复依据】"
    history = row["industry_lifecycle"]["episodes"][-1].get("state_history") or []
    if (row["market_state"] == "趋势确认" and history and history[-1].get("from") in {"候选趋势", "观察"}
            and not {"MARKET_BREADTH", "RELATIVE_STRENGTH"} <= support):
        return "【待复核·重新确认依据不全】"
    return ""


def _render_tables(registry, handoff, health_verified):
    active, expired = [], []
    scan = registry["scan_audit"]
    gate = scan["state_migration_gate"]
    support = {}
    reviews = list(gate.get("reviews") or [])
    for revision in scan.get("same_day_revisions") or []:
        reviews.extend(revision.get("changes") or [])
    for review in reviews:
        for item in review.get("evidence") or []:
            if item.get("trade_date") == registry["trade_date"] and item.get("direction") == "SUPPORT":
                key = (review.get("episode_id"), item.get("industry_code"))
                support.setdefault(key, set()).add(item.get("dimension"))
    for theme in registry["trends"]:
        name = theme["trend_name"]
        for row in theme.get("industry_assessments") or []:
            display = name + "－" + row["industry_name"]
            phase = _phase_label(row)
            evidence = row.get("market_reason") or row.get("benefit_reason")
            if not industry_tracking_active(row):
                if industry_review_phase(row)[2] == registry["trade_date"]:
                    expired.append((display, phase, evidence))
                continue
            key = (theme["episode_id"], row["industry_code"])
            note = _review_note(row, support.get(key, set()), registry["trade_date"])
            if note:
                evidence = note + (evidence or "")
            active.append((display, row["market_state"], phase, evidence, _change(row)))
    # Whole themes disappear from trends on the close they exit. A later
    # container closure must retain the date of the original D3 verdict.
    for exit_row in gate.get("exits") or []:
        if exit_row.get("exit_reason_code") != "D3_NOT_CONFIRMED":
            continue
        day = exit_row["d123_final_audit"]["d123_decision_trade_date"]
        name = exit_row["episode_id"].rsplit("#", 1)[0]
        phase = f"D3未确认（{day}）"
        if day != registry["trade_date"]:
            phase += "，本轮结束行业跟踪"
        expired.append((name + "（整主题）", phase, exit_row["reason"]))
    order = {"趋势确认": 0, "候选趋势": 1, "观察": 2}
    active.sort(key=lambda row: order[row[1]])
    parts = [f"### 完整趋势池｜{registry['trade_date']}",
             _table(["主题－三级行业", "当前市场状态", "D阶段", "核心证据", "本轮变化"], active)]
    if expired:
        parts += ["### 验证期限退出", _table(["退出对象", "D阶段结论", "依据"], expired)]
    scores = registry.get("priority_scores") if health_verified else None
    headers = ["排名", "方向", "趋势健康度", "应对建议", "交接行业"]
    if scores:
        headers.extend(["综合分", "健康扣分", "最终分"])
    priority = []
    for signal in handoff["signals"]:
        row = [signal["rank"], signal["trend_name"], *_priority_summary(signal, health_verified)]
        if scores:
            score = scores[signal["theme_health"]["episode_id"]]
            row.extend([f"{score['base']:.2f}", str(score["health_penalty"]), f"{score['total']:.2f}"])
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


def research_input(registry, handoff):
    """Previous close active industry rows, after independent discovery."""
    errors = validate(registry, handoff)
    if errors:
        raise ValueError("正式趋势账本与交接文件不一致：" + "; ".join(errors))
    return research_view(registry)


def export_research_bundle(registry_path, handoff_path, destination):
    """Transport the validated view and exact machine-only runtime together."""
    registry_raw = registry_path.read_bytes()
    handoff_raw = handoff_path.read_bytes()
    view = research_input(json.loads(registry_raw), json.loads(handoff_raw))

    def blob_sha(raw):
        return hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw).hexdigest()

    destination.mkdir(parents=True, exist_ok=False)
    runtime = destination / "runtime"
    scripts = runtime / "scripts"
    scripts.mkdir(parents=True)
    (runtime / "trend_registry.json").write_bytes(registry_raw)
    (runtime / "trend_handoff.json").write_bytes(handoff_raw)
    for name in ("render_trend_report.py", "industry_lifecycle.py",
                 "trend_research_boundary.py", "trend_registry.py", "trend_health.py", "trend_priority.py",
                 "validate_trend_publication_pair.py", "validate_trend_state_migrations.py"):
        shutil.copyfile(Path(__file__).resolve().with_name(name), scripts / name)
    (destination / "active_industry_input.json").write_text(
        json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8")
    (destination / "source.json").write_text(json.dumps({
        "trade_date": view["trade_date"],
        "registry_blob_sha": blob_sha(registry_raw),
        "handoff_blob_sha": blob_sha(handoff_raw),
        "active_industry_count": len(view["active_industries"]),
    }, ensure_ascii=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--handoff", required=True, type=Path)
    parser.add_argument("--research-input", action="store_true")
    parser.add_argument("--research-bundle", type=Path, help="Export a read-only research view and program runtime")
    parser.add_argument("--health", type=Path, help="Health from the same verified publication")
    parser.add_argument("--health-verified", action="store_true", help="Caller verified the published files and exact input revision")
    parser.add_argument("--health-unavailable-reason", help="Actual auxiliary verification failure, if any")
    args = parser.parse_args()
    if args.research_bundle:
        export_research_bundle(args.registry, args.handoff, args.research_bundle)
        return
    registry = json.loads(args.registry.read_text("utf-8"))
    handoff = json.loads(args.handoff.read_text("utf-8"))
    if args.research_input:
        print(json.dumps(research_input(registry, handoff), ensure_ascii=False, indent=2))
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
