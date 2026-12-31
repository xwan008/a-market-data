"""Read-only Markdown for the private intraday consumer. No storage, network or orders."""
import json
import re
from datetime import datetime


ROLES = {"TOP1": "正式 TOP1、非持仓", "HOLDING": "已核实持仓", "UNKNOWN": "正式 TOP1、持仓待核"}
ADVICE = {"TOP1": ("买入", "等待"), "HOLDING": ("持有", "加仓", "减仓", "卖出"), "UNKNOWN": ("观察",)}
DIMENSIONS = ("趋势", "量能", "资金", "板块共振")
WATCH = {"CONFIRMED": "已确认买点", "CONDITIONAL": "条件入场", "SKIP": "不监听"}


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("REPORT_TEXT_REQUIRED")
    return " ".join(value.split()).replace("|", "｜").replace("`", "｀")


def _fields(values, size):
    if not isinstance(values, (list, tuple)) or len(values) != size:
        raise ValueError("REPORT_COLUMN_COUNT")
    return values


def _table(headers, rows):
    def line(values):
        return "| " + " | ".join(map(_text, values)) + " |"

    return "\n".join([line(headers), line(["---"] * len(headers)), *map(line, rows)])


def _clock(iso):
    return datetime.fromisoformat(iso).strftime("%H:%M:%S")


def _market(snapshot):
    cells = []
    for code in ("sh000001", "sz399001", "sz399006"):
        item = snapshot.get("market_indexes", {}).get(code, {})
        quote = item.get("data") or {}
        if item.get("status") == "ok" and quote.get("quality") == "LIVE":
            cells.append(f"{quote['change_pct']:+.2f}% · {_clock(quote['quote_at'])}")
        else:
            cells.append("不可用")
    item = snapshot.get("market_breadth", {})
    counts = "不可用"
    if item.get("status") == "ok":
        data = item["data"]
        total = data["sh_sz"]
        bj = next((r for r in data["rows"] if r["code"] == "899050"), None)
        source = "新浪（家数时刻未知）" if data["source"] == "sina" else "东方财富"
        counts = (f"{source} 沪深 {total['up']}/{total['down']}/{total['flat']}"
                  f"（上涨 {total['up_ratio']:.1%}）")
        if bj:
            counts += f" · 北证 {bj['up']}/{bj['down']}/{bj['flat']}"
    return _table(["上证指数", "深证成指", "创业板指", "上涨／下跌／平盘"], [[*cells, counts]])


def _notice(snapshot, code, status, plan):
    payload = dict(date=snapshot["trade_date"], slot="09:37", source_run_id=snapshot["run_id"],
                   code=code, status=status, range=plan["range"] if plan else None,
                   invalid=plan["invalid"] if plan else None)
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return f"**触价监听｜{WATCH[status]}** `{raw}`"


def _entry(plan, note):
    if not plan:
        return ["盘中独立入场区间", "暂无", note]
    low, top, cap = plan["entry"]
    high = min(top, cap)
    if plan["range"] != [low, high] or not 0 < plan["invalid"] < low <= high:
        raise ValueError("REPORT_FROZEN_ENTRY")
    space = "未知" if plan["space"] is None else f"{plan['space']:.2f} 元"
    stop = plan["invalid"]
    stop_text = f"{stop:.2f}" if round(stop, 2) == stop else str(stop)
    return ["盘中独立入场区间", f"**{low:.2f}–{high:.2f} 元**",
            f"{_text(note)}。最高 **{cap:.2f}**，失效 **{stop_text}**，"
            f"每股价差 {plan['risk']:.2f} 元，压力空间 {space}"]


def _card(snapshot, symbol, role, card, review, plan, slot):
    code = symbol[2:]
    row = snapshot["stocks"].get(symbol, {})
    identity = ROLES[role]
    morning = slot == "09:37" and role != "HOLDING"
    if row.get("core_gate") != "CORE_VALID" or "blocked" in card:
        name = _text(card.get("name", code))
        title = f"{name} {code}" if name != code else code
        reason = _text(card["blocked"])
        parts = [f"### {title}｜{identity}", f"**不可研判** · {reason}"]
        if morning:
            parts.append(_notice(snapshot, code, "SKIP", None))
        return [title, identity, "不可研判", reason], "\n\n".join(parts), False

    components = row["components"]
    source = row["metrics"]["turnover_alignment"].get("quote_source")
    quotes = (components.get(f"{key}_quote", {}).get("data") or {} for key in (source, "tencent", "sina"))
    base = next((q for q in quotes if q.get("quality") == "LIVE"), None)
    if not base or base["symbol"] != symbol:
        raise ValueError("REPORT_BASE_QUOTE")
    title = f"{_text(base['name'])} {code}"
    checked = review.get("status") == "CHECKED"
    quote = review if checked else base
    price = quote["price"]
    change = (price / base["prev_close"] - 1) * 100
    label = "" if checked else " · 原快照，复核未通过"
    advice = _text(card["advice"])
    if advice not in ADVICE[role] or (plan and role != "TOP1"):
        raise ValueError("REPORT_IDENTITY")
    if advice == "买入" and not (checked and plan and review.get("in_entry") is True
                              and plan["range"][0] <= price <= plan["range"][1]):
        raise ValueError("REPORT_BUY_UNVERIFIED")
    if advice == "加仓" and not checked:
        raise ValueError("REPORT_ADD_UNVERIFIED")
    if type(card["new"]) is not bool:
        raise ValueError("REPORT_ACTION_FLAG")
    action = "本轮新增动作" if card["new"] else "本轮无新增动作"
    parts = [f"### {title}｜{identity}",
             f"**{price:.2f} 元（{change:+.2f}%）** · {_clock(quote['quote_at'])}{label}",
             f"> **{advice}** · {action}\n>\n> {_text(card['reason'])}"]
    evidence = card["evidence"]
    parts.append(_table(["维度", "判断", "关键证据"],
                        [[key, *_fields(evidence[key], 2)] for key in DIMENSIONS]))
    levels = []
    for level in card["levels"]:
        kind, value, condition = _fields(level, 3)
        levels.append([kind, f"**{_text(value)}**", condition])
    if role == "TOP1":
        levels.append(_entry(plan, card["entry_note"]))
    if not levels:
        raise ValueError("REPORT_LEVELS_REQUIRED")
    parts.append(_table(["类型", "价格", "触发条件"], levels))
    listening = False
    if morning:
        status = card["watch"]
        listening = status != "SKIP"
        if listening and not (role == "TOP1" and checked and plan and "in_entry" in review
                              and (status, advice) in {("CONFIRMED", "买入"), ("CONDITIONAL", "等待")}):
            raise ValueError("REPORT_WATCH_UNVERIFIED")
        if advice == "买入" and status != "CONFIRMED":
            raise ValueError("REPORT_WATCH_CONFLICT")
        parts.append(_notice(snapshot, code, status, plan if listening else None))
    parts.append(f"**较上轮变化** {_text(card['continuity'])} · {snapshot['trade_date']} "
                 f"{slot} · `{snapshot['run_id']}`")
    return [title, identity, advice, _text(card["change"])], "\n\n".join(parts), listening


def render_report(snapshot, roster, draft, final, pricing):
    """Render only the checked round. See INTRADAY_FOCUS_PROTOCOL §6 for private inputs.

    roster is independently verified before drafting. pricing contains surviving
    price_entry results. final is the output of finalize, or None on recheck failure.
    """
    slot = _clock(snapshot["slot"])[:5]
    status = draft["status"]
    heading = f"# 盘中研判｜{slot}"
    if status not in ("PASS", "PARTIAL", "FAIL") or draft["run_id"] != snapshot["run_id"]:
        raise ValueError("REPORT_ROUND")
    if status == "FAIL" and (not draft.get("cards") or any("blocked" not in c for c in draft["cards"].values())):
        return f"{heading}\n\n{snapshot['trade_date']} · **FAIL** · {_text(draft['diagnosis'])}"
    if final is not None and (final["run_id"] != snapshot["run_id"] or final["slot"] != snapshot["slot"]
                              or not final.get("pre_publish_at")):
        raise ValueError("REPORT_REVIEW_ROUND")
    reviews = final["reviews"] if final is not None else {}
    cards = draft["cards"]
    if set(cards) != set(roster) or not set(pricing) <= set(cards):
        raise ValueError("REPORT_ROSTER")
    candidates = {s for s, role in roster.items() if role != "HOLDING"}
    if candidates and (draft["candidates_verified"] is not True
                       or not candidates <= set(snapshot["baseline"]["data"]["symbols"])):
        raise ValueError("REPORT_CANDIDATE_SOURCE")
    if len({s[2:] for s in roster}) != len(roster):
        raise ValueError("REPORT_DUPLICATE_CODE")
    meta = (f"{snapshot['trade_date']} · **{status}** · 行情截至 {_text(draft['asof'])} · "
            f"研判 {_text(draft['scan_at'])} · 首读报价年龄 {_text(draft['age'])}")
    parts = [heading, meta]
    if draft.get("warning"):
        parts.append(f"**{_text(draft['warning'])}**")
    if not roster:
        if snapshot["status"] != "NO_TARGETS":
            raise ValueError("REPORT_ROSTER_EMPTY")
        parts.append("**本轮重点** 无监测标的。")
    else:
        rows, bodies, listening = [], [], False
        for symbol, card in cards.items():
            if not re.fullmatch(r"(sh|sz|bj)[0-9]{6}", symbol):
                raise ValueError("REPORT_SYMBOL")
            review = reviews.get(symbol, {})
            if status == "PASS" and (review.get("status") != "CHECKED" or "blocked" in card):
                raise ValueError("REPORT_REVIEW_INCOMPLETE")
            row, body, watch = _card(snapshot, symbol, roster[symbol], card, review, pricing.get(symbol), slot)
            rows.append(row)
            bodies.append(body)
            listening |= watch
        focus = _text(draft["focus"])
        if slot == "09:37" and not listening and draft.get("candidates_verified") is True:
            focus += " 无可监听标的。"
        parts.extend(["## 决策总览", f"**本轮重点** {focus}",
                      _table(["标的", "身份", "当前建议", "本轮变化"], rows),
                      "## 市场环境", _market(snapshot), _text(draft["market_note"]),
                      "## 个股研判", "\n\n---\n\n".join(bodies)])
    if status != "PASS":
        parts.extend(["## 运行诊断", _text(draft["diagnosis"])])
    return "\n\n".join(parts)
