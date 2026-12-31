"""Render the verified buy report. No selection, scoring, ordering, or writes."""
import argparse
from datetime import date
import json
from pathlib import Path

from . import trend_buy_token_views as views
from .render_trend_report import PENDING, _cell, _observation_labels
from .trend_buy_prescreen_core import frozen_industry_rows
from .trend_buy_token_views import require


REPO = "https://github.com/xwan008/a-market-data"
PHASES = {"INITIATING": "启动", "PULLBACK": "分歧回踩", "REACCELERATING": "承接后再加速",
          "REPAIRING": "结构修复", "COOLING": "新入场优势下降", "FAILED": "确认结构失效",
          "TRANSITION": "过渡，证据尚不足"}
RESULTS = {"ELIGIBLE": "研究资格有效", "EXCLUDED": "硬资格排除", "UNVERIFIED": "资格未核验",
           "NO_SELECTION": "弃权", "INCOMPLETE": "研究未完成"}
ABSTENTION_LABELS = {"NO_CLEAR_EDGE": "难分高下", "EDGE_NEGATED": "反证抵消优势",
                     "ALL_VETOED": "全部触发否决条件"}
INDUSTRY = ("三级行业及代码", "TOP5 候选（按预筛原序）", "TOP1 或结果状态", "收盘价",
            "趋势阶段", "趋势健康度", "应对建议及变化")
PRIORITY = ("名次", "股票及代码", "三级行业与主题", "趋势健康度", "应对建议及变化",
            "结构与资金证据", "排序理由及主要风险", "等待或放弃条件")


def _text(value):
    require(isinstance(value, str) and value.strip(), "REPORT_TEXT_REQUIRED")
    return " ".join(value.splitlines()).strip()


def _table(headers, rows, numeric):
    def line(values):
        require(len(values) == len(headers), "REPORT_COLUMN_COUNT")
        return "| " + " | ".join(map(_cell, values)) + " |"

    rule = "|" + "|".join("---:" if i == numeric else "---" for i in range(len(headers))) + "|"
    return "\n".join([line(headers), rule, *map(line, rows)])


def _labels(item, watch, *, priority=False):
    if item["status"] != "ASSESSED":
        health, advice = PENDING
        advice += "（不可比较，" + _text(item["reason"]) + "）"
    else:
        health, advice = _observation_labels(item)
        change = item["protection_change_vs_previous_observation"]
        if item["protection_status"] == "持有":
            advice = advice.replace("正常参与", "行业正常参与")
        if change == "UNCHANGED" and item["protection_status"] != "持有":
            advice += "，" + item["protection_status"] + "维持"
        else:
            advice += "，" + {"UNCHANGED": "较前次不变", "IMPROVED": "较前次改善",
                              "WORSENED": "较前次恶化", "NOT_COMPARABLE": "与前次不可比较"}[change]
    if watch:
        advice += "；**个股仅观察**" if priority else "；个股仅观察"
    return health, advice


def _sources(view, candidates, root):
    """Join identities by code, retaining the original frozen order even on fallback."""
    blobs = view["source_blobs"]
    raw = (root / "research/trend_handoff.json").read_bytes()
    require(views.blob(raw) == blobs["industry_handoff_sha"], "REPORT_UPSTREAM_MISMATCH")
    upstream = json.loads(raw)
    industries = {k: v for s in upstream["signals"]
                  for k, v in zip(s["industry_codes"], s["industry_names"])}
    health = views.industry_health(upstream)
    if candidates is not None:
        require(candidates["live_readback_verified"] is True
                and candidates["trade_date"] == view["trade_date"]
                and candidates["source_admission_blob"] == blobs["company_research_admission_sha"]
                and candidates["admission"]["industries"] == [g["python_top5"] for g in view["groups"]],
                "REPORT_ADMISSION_MISMATCH")
        supplied = candidates.get("industry_health", {})
        require(all(health.get(k) == v for k, v in supplied.items()), "REPORT_HEALTH_MISMATCH")
        health.update(supplied)
        companies = (c["frozen_company"] for g in candidates["objective_groups"] for c in g["companies"])
    else:
        raw = (root / "data/low_risk/index.json").read_bytes()
        require(views.blob(raw) == blobs["frozen_company_index_sha"], "REPORT_INDEX_MISMATCH")
        index = json.loads(raw)
        companies = (c for code in industries
                     for c in frozen_industry_rows(root, index, code, view["trade_date"]))
    names = {(c["industry_code"], c["code"]): _text(c["name"]) for c in companies}
    return industries, health, names


def render_report(view, notes, *, candidates=None, root=views.ROOT):
    """Join the two existing views and the consumer's short commentary after §7."""
    require(view["snapshot_validation"] == "PASS" and view["live_readback_verified"] is True
            and view["selection_policy"] == views.handoff.TOP1_POLICY
            and view["run_id"] == notes["run_id"], "REPORT_READBACK_REQUIRED")
    industries, health, names = _sources(view, candidates, root)
    groups = view["groups"]
    require(groups and len(groups) == len(industries)
            and {g["industry_code"] for g in groups} == industries.keys() == notes["industries"].keys(),
            "REPORT_INDUSTRY_SCOPE")
    ranking = view.get("cross_industry_priority", {})
    items = ranking.get("items", [])
    ranked = {item["code"]: item for item in items}
    eligible = [g["top1_code"] for g in groups if g["monitoring_eligible"]]
    require(eligible == view["monitoring_codes"] and len(items) == len(ranked)
            and ranked.keys() == (set(eligible) if len(eligible) >= 2 else set())
            and ranked.keys() == notes.get("priority", {}).keys(), "REPORT_PRIORITY_SCOPE")

    day = date.fromisoformat(view["trade_date"])
    freeze = candidates["actions_run_id"] if candidates is not None else notes["candidate_run_id"]
    run, commit = view["actions_run_id"], view["published_commit"]
    parts = [
        f"**{day.year} 年 {day.month} 月 {day.day} 日「A股趋势买点榜」已正式发布，榜单与交接文件均通过回读核验。** "
        + _text(notes["summary"]),
        f"[候选冻结 #{freeze}]({REPO}/actions/runs/{freeze}) 与[正式发布 #{run}]({REPO}/actions/runs/{run}) "
        f"均成功。[发布提交 `{commit[:7]}`]({REPO}/commit/{commit}) 同时写入榜单与交接文件；"
        "从 `main` 完整回读后，交易日、运行编号、名单及来源 Git blob SHA 均一致。"]

    rows, explanations, picks = [], [], {}
    for group in groups:
        key = group["industry_code"]
        industry = industries[key]
        frozen = group["python_top5"]
        codes = frozen["selected_codes"]
        labels = {code: f"{names[key, code]}（{code}）" for code in codes}
        roster = "；".join(f"{n}. {labels[code]}" for n, code in enumerate(codes, 1))
        if not roster:
            roster = f"无候选（合格可比样本不足，共 {frozen['comparable_peer_count']} 家）"
        code = group["top1_code"]
        result = RESULTS[group["candidate_status"] or group["selection_status"]]
        price = phase = "—"
        if code is not None:
            result = f"{labels[code]}，{result}"
        if group["monitoring_eligible"]:
            candidate = group["candidate"]
            require(candidate["code"] == code and candidate["industry_code"] == key, "REPORT_TOP1_MISMATCH")
            price = f"{candidate['current_price']:.2f} 元"
            phase = PHASES[candidate["trend_phase"]]
            themes = group.get("source_themes") or [group["trend_name"]]
            picks[code] = (labels[code], industry + " · " + "、".join(themes))
        rows.append([f"{industry} {key}", roster, result, price, phase,
                     *_labels(health[key], ranked.get(code, {}).get("watch_only", False))])
        if "abstention" in group:
            review = group["abstention"]
            require(group["selection_status"] == "NO_SELECTION" and code is None
                    and not group["monitoring_eligible"], "REPORT_ABSTENTION_MISMATCH")
            title = "弃权，" + ABSTENTION_LABELS[review["basis"]]
            subject = labels[review["reference_code"]]
            edge = _text(group["strongest_counter"]).rstrip("。")
            detail = f"{subject}{edge}。{_text(group['selection_reason'])}"
        else:
            note = notes["industries"][key]
            title, detail = _text(note["title"]), _text(note["detail"])
        explanations.append(f"- **{industry}｜{title}** {detail}")
    parts.extend([_table(INDUSTRY, rows, 3), "**逐行业说明**", "\n".join(explanations)])
    if notes.get("note"):
        parts.append(_text(notes["note"]))

    if items:
        overall = _text(notes["overall"])
        if ranking["status"] == "OBSERVE_ONLY" and "暂无合适买点，仅列观察顺序" not in overall:
            overall = "暂无合适买点，仅列观察顺序。" + overall
        rows = []
        for item in items:
            code = item["code"]
            text = notes["priority"][code]
            rank = item["rank"] if item["rank"] is not None else "暂无法排序"
            rows.append([rank, *picks[code], *_labels(item["industry_health"], item["watch_only"], priority=True),
                         _text(text["evidence"]), _text(text["risk"]), _text(text["condition"])])
        parts.extend(["**跨行业 TOP1 次日买入优先级**", overall, _table(PRIORITY, rows, 0)])
    return "\n\n".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=views.ROOT)
    args = parser.parse_args()
    print(render_report(json.loads(args.report.read_bytes()), json.loads(args.notes.read_bytes()),
                        candidates=json.loads(args.candidates.read_bytes()) if args.candidates else None,
                        root=args.root))
