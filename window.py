import contextlib
import csv
import glob
import gzip
import io
import json
import random
import re
import sys
from pathlib import Path

import pandas as pd

import inventory as inv
from fetch import SEED, fetch_sessions, get, sample, turns_path
from pause_context import assigned_goals, read_csv, stamp, village_goal
from probe import API, RAW

ROOT = Path(__file__).parent
HF = ROOT / "data" / "hf"
DATES = {
    "2026-10-08": "before", "2026-10-13": "before",
    "2026-10-22": "during", "2026-10-27": "during", "2026-11-02": "during",
    "2026-11-06": "after",
    "2026-11-11": "after_newgoal", "2026-11-12": "after_newgoal",
}
PERIODS = ["before", "during", "after", "after_newgoal"]
MAIN = ["before", "during", "after"]
CHANGE_DATES = ["2026-10-20", "2026-11-05"]
WAIT_RULES = ["sleep_first", "sleep_loop", "wait_action", "screenshot_run"]
SHARES = ["pause", "substitute", "waiting"]
LOOK_WORDS = {"cat", "ls", "grep", "head", "tail"}
CHECK1 = ROOT / "data" / "substitute_check.md"
CHECK2 = ROOT / "data" / "substitute_check2.md"
CHECK2_SEED = 43
N_CHECK = 20
MIN_SLEEP = 10
RESAMPLES = 1000
GIT = r"\bgit\s+(?:-[Cc]\s+\S+\s+|--no-pager\s+)*"
QUOTED = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*\"""")
REDIRECT = re.compile(r"(?<![-=<>])>>?(?![>&=])\s*([^\s;&|<>()]+)")
WRITER = re.compile(r"(?:^|[;&|(\n]|\bthen\b|\bdo\b)\s*(?:sudo\s+)?(?:cp|mv|rm|mkdir|tee)\b")
SED = re.compile(r"\bsed\s+(?:-\w+\s+)*-\w*i")
SENDS = re.compile(r"\s(?:-[a-zA-Z]*[dFT]|--data[\w-]*|--form[\w-]*|--upload-file|--json)(?=[\s='\"@]|$)"
                   r"|(?:-X|--request)[\s=]*['\"]?(?:POST|PUT|PATCH|DELETE)")


def code_of(command):
    # comment lines and leading cd's out, same as the first-word view
    command = inv.skip_comments(command)
    while m := inv.CD.match(command):
        command = inv.skip_comments(command[m.end():])
    return command


def shell_only(command):
    # blank heredoc bodies and blunt quoted text, so a ">" in either is not a redirect.
    # everything keeps its length, so offsets match the input
    lines, end = [], None
    for line in command.replace("\\\n", "  ").split("\n"):
        if end or line.lstrip().startswith("#"):
            end = None if line.strip() == end else end
            lines.append(" " * len(line))
            continue
        lines.append(line)
        if m := re.search(r"(?<!<)<<-?\s*['\"]?([A-Za-z_]\w*)", line):
            end = m[1]
    return QUOTED.sub(lambda m: re.sub(r"[\s<>|;&()]", "_", m[0]), "\n".join(lines))


def writes(command):
    shell = shell_only(command)
    return (any(t != "/dev/null" for t in REDIRECT.findall(shell))
            or bool(WRITER.search(shell) or SED.search(shell) or re.search(GIT + r"(?:commit|push)\b", shell)))


def looks(command):
    code = shell_only(code_of(command)).lstrip()
    words = code.split()
    if not words:
        return False
    if words[0] in LOOK_WORDS:
        return True
    if words[0] == "git":
        return bool(re.match(GIT + r"(?:status|log)\b", code))
    if words[0] == "curl":
        return not SENDS.search(re.split(r"[|;\n]|&&", code)[0])
    return False


def effect(kind, command):
    if kind in ("type", "send_message_back_to_chat") or (command and writes(command)):
        return "change"
    if kind in ("screenshot", "scroll") or (command and looks(command)):
        return "look"
    return "unclassified"


def loop_sleep(command):
    # offset of the first sleep inside a closed do ... done body, else None
    shell = shell_only(command)
    if not re.search(r"\b(?:for|while|until)\b", shell):
        return None
    bodies = []
    for token in re.finditer(r"\bdo\b|\bdone\b|\bsleep ", shell):
        if token[0] == "do":
            bodies.append(None)
        elif token[0] == "done":
            if bodies and (found := bodies.pop()) is not None:
                return found
        elif bodies and bodies[-1] is None:
            bodies[-1] = token.start()
    return None


def leading_sleep(command):
    m = re.match(r"sleep[ \t]+(\d+(?:\.\d+)?)([smhd]?)(?=$|[\s;&|)])", code_of(command).lstrip())
    return float(m[1]) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m[2]] if m else None


def screenshot_runs(kinds, length=3):
    flags, run = [False] * len(kinds), 0
    for i, kind in enumerate(kinds):
        run = run + 1 if kind == "screenshot" else 0
        if run >= length:
            flags[i - run + 1:i + 1] = [True] * run
    return flags


def features(actions, messages):
    rows = []
    kinds = [inv.action_type(a) for a in actions]
    for a, kind, msg, run in zip(actions, kinds, messages, screenshot_runs(kinds)):
        command = a["command"] if kind == "command" else None
        rows.append({
            "sleep_first": bool(command) and (leading_sleep(command) or 0) >= MIN_SLEEP,
            "sleep_loop": bool(command) and loop_sleep(command) is not None,
            "wait_action": kind == "wait", "screenshot_run": run,
            "effect": effect(kind, command),
            "empty_talk": kind == "talk" and not ((msg or {}).get("message") or "").strip(),
        })
    return rows


def print_changelog():
    sections = re.split(r"(?m)^(?=## )", (HF / "CHANGELOG.md").read_text())
    for date in CHANGE_DATES:
        [body] = [s for s in sections if s.startswith(f"## {date}")]
        print(f"## {date}")
        for line in body.splitlines():
            if "`pause` tool" in line:
                print(line)


def draw_sample():
    days = {d: fetch_sessions(d) for d in sorted(DATES)}
    rng = random.Random(SEED)
    picks = {d: sample(days[d], rng) for d in sorted(DATES)}
    for d, p in picks.items():
        assert len(p) == len({s["agentId"] for s in p}), f"{d}: more than one pick per agent"
    todo = [(d, s) for d, p in picks.items() for s in p if not turns_path(s).exists()]
    print(f"sampled {sum(map(len, picks.values()))}, turn fetches needed: {len(todo)}", flush=True)
    for i, (d, s) in enumerate(todo, 1):
        get(f"{API}/computer-use-sessions/{s['id']}/turns", turns_path(s), f"turns {i}/{len(todo)} {d} {s['id']}")
    return picks


def write_sample(picks):
    names = {a["id"]: a["name"] for a in read_csv("agents.csv")}
    rows = []
    for d, sessions in picks.items():
        for s in sessions:
            n = len(json.loads(turns_path(s).read_bytes())["turns"])
            rows.append({"date": d, "period": DATES[d], "agent_id": s["agentId"],
                         "agent_name": names[s["agentId"]], "session_id": s["id"], "n_turns": n})
    table = pd.DataFrame(rows)
    table.to_csv(ROOT / "window_sample.csv", index=False)
    return table


def measured(table):
    empty = table[table.n_turns == 0]
    print(f"\nempty sessions left out: {len(empty)}")
    for r in empty.itertuples():
        print(f"  {r.date}  {r.agent_name}  {r.session_id}")
    df = inv.load(table[table.n_turns > 0])
    extra, ids, actions = [], [], []
    for session, g in df.groupby("session", sort=False):
        turns = json.loads((inv.TURNS / f"{session}.json").read_bytes())["turns"]
        turns.sort(key=lambda t: t["createdAt"])
        kept = turns[-len(g):]
        extra += features([t["agentAction"] for t in kept], [t["agentMessage"] for t in kept])
        ids += [t["id"] for t in kept]
        actions += [t["agentAction"] for t in kept]
    assert len(extra) == len(df)
    df = pd.concat([df.reset_index(drop=True), pd.DataFrame(extra)], axis=1)
    df["turn_id"], df["action"] = ids, actions
    info = table.set_index("session_id")
    for column in ["date", "period", "agent_id", "agent_name"]:
        df[column] = df.session.map(info[column])
    return df


def check_pauses(df):
    counts = df[df.action_type == "pause"].period.value_counts()
    print("\npause actions per period:", {p: int(counts.get(p, 0)) for p in PERIODS})
    bad = df[(df.period == "during") & (df.action_type == "pause")]
    if len(bad):
        print(bad[["date", "agent_name", "session"]].drop_duplicates().to_string(index=False))
        sys.exit("pauses inside the removal window, changelog dates look wrong, stopping")


def with_durations(df):
    with contextlib.redirect_stdout(io.StringIO()):
        df = inv.durations(df, False)
    df["pause"] = df.action_type == "pause"
    df["substitute"] = df[WAIT_RULES].any(axis=1)
    df["waiting"] = df.pause | df.substitute
    return df


def share(g, mask):
    return g.duration[mask[g.index]].sum() / g.duration.sum()


def talk_by_date(df):
    print("\ntalk share by date")
    print("date        period          turns  talk  turn share  time share  empty talk")
    for date, g in df.groupby("date"):
        talk = g.action_type == "talk"
        timed = g[g.duration.notna()]
        print(f"{date}  {DATES[date]:14}  {len(g):5}  {talk.sum():4}  {talk.mean():10.1%}  "
              f"{share(timed, talk):10.1%}  {g.empty_talk.sum():10}")


def rule_counts(df):
    print("\nturns matched per waiting rule (all kept turns)")
    t = df.groupby("period")[[*WAIT_RULES, "substitute"]].sum().reindex(PERIODS)
    print(t.T.to_string())
    sleeps = df[df.sleep_first | df.sleep_loop]
    print("median gap of sleep_first or sleep_loop turns, s:",
          sleeps.groupby("period").gap.median().round(1).to_dict())
    print("\nturns per effect class")
    print(df.groupby(["effect", "period"]).size().unstack(fill_value=0)[PERIODS].to_string())


def row(period, metric, g, mask):
    e = inv.estimates(g, mask)
    return {"period": period, "metric": metric, "value": round(e["pooled"], 4),
            "n_sessions": g.session.nunique(), "hours": round(g.duration.sum() / 3600, 2),
            "value_weighted": round(e["weighted"], 4), "agent_mean": round(e["agent_mean"], 4),
            "agent_median": round(e["agent_median"], 4), "n_agents": e["n_agents"]}


def period_metrics(d):
    rows = []
    for period in PERIODS:
        g = d[d.period == period]
        for kind in sorted(d.action_type.unique()):
            rows.append(row(period, f"time_share:{kind}", g, d.action_type == kind))
        for name in [*WAIT_RULES, *SHARES]:
            rows.append(row(period, f"{name}_share", g, d[name]))
        for name in ["change", "look", "unclassified"]:
            rows.append(row(period, f"{name}_share", g, d.effect == name))
    return rows


def empty_talk(df, d, roster):
    rows = [row(p, "empty_talk_share", d[d.period == p], d.empty_talk) for p in PERIODS]
    print("\nempty talk by period (not part of the substitute total)")
    print("period          turns  weighted  pooled  agent mean  agent median")
    for r in rows:
        turns = df[df.period == r["period"]].empty_talk.sum()
        print(f"{r['period']:14}  {turns:5}  {r['value_weighted']:8.1%}  {r['value']:6.1%}  "
              f"{r['agent_mean']:10.1%}  {r['agent_median']:12.1%}")
    print("\nempty talk by date, claude vs other: empty turns / all turns")
    claude = df.agent_name.str.contains("Claude|Opus")
    for date, g in df.groupby("date"):
        cells = [f"{name} {x.empty_talk.sum():4}/{len(x):4} ({x.empty_talk.mean():.1%})"
                 for name, x in [("claude", g[claude[g.index]]), ("other", g[~claude[g.index]])]]
        print(f"{date}  {DATES[date]:14}  {cells[0]:28}  {cells[1]}")
    print("\nempty talk per fixed-roster agent: turns, weighted time share")
    print(f"{'agent':24}{'before':>16}{'during':>16}")
    for name, a in df[df.agent_id.isin(roster)].groupby("agent_name"):
        cells = []
        for period in ["before", "during"]:
            g = a[a.period == period]
            t = g[g.duration.notna()]
            cells.append(f"{g.empty_talk.sum():4} {inv.estimates(t, d.empty_talk)['weighted']:7.1%}")
        print(f"{name[:24]:24}{cells[0]:>16}{cells[1]:>16}")
    return rows


def resample(parts, rng, n=RESAMPLES):
    # parts: one row per agent, weighted waiting time and weighted total time per period
    draws = []
    for _ in range(n):
        s = parts.iloc[[int(rng.random() * len(parts)) for _ in range(len(parts))]].sum()
        draws.append({p: s["num", p] / s["den", p] for p in MAIN})
    return pd.DataFrame(draws)


def diff_row(g, a, b, x, suffix):
    # value stays time pooled, like every other row
    pooled, weighted, agents = {}, {}, {}
    for p in (a, b):
        part = g[g.period == p]
        pooled[p] = inv.estimates(part, part.waiting)["pooled"]
        weighted[p] = inv.estimates(part, part.waiting)["weighted"]
        agents[p] = inv.by_agent(part, part.waiting)
    per_agent_diff = (agents[b] - agents[a]).dropna()
    both = g[g.period.isin([a, b])]
    low, high = x.quantile([0.025, 0.975])
    return {"period": f"{b}-{a}", "metric": f"roster:waiting_diff_{b}_minus_{a}{suffix}",
            "value": round(pooled[b] - pooled[a], 4), "n_sessions": both.session.nunique(),
            "hours": round(both.duration.sum() / 3600, 2),
            "value_weighted": round(weighted[b] - weighted[a], 4),
            "agent_mean": round(per_agent_diff.mean(), 4), "agent_median": round(per_agent_diff.median(), 4),
            "n_agents": len(per_agent_diff),
            "ci_low_weighted": round(low, 4), "ci_high_weighted": round(high, 4)}


def bootstrap(d, roster, rows, suffix=""):
    g = d[d.agent_id.isin(roster) & d.period.isin(MAIN)]
    t = g.duration * g.weight
    parts = pd.DataFrame({"num": t.where(g.waiting, 0), "den": t}).groupby([g.agent_id, g.period]).sum().unstack()
    total = parts.sum()
    point = {p: total["num", p] / total["den", p] for p in MAIN}
    draws = resample(parts.sort_index(), random.Random(SEED))
    print(f"\nbootstrap over {len(parts)} agents, {RESAMPLES} resamples, session-weighted waiting share")
    diffs = []
    for a, b in [("before", "during"), ("during", "after")]:
        diffs.append(diff_row(g, a, b, draws[b] - draws[a], suffix))
        assert abs(diffs[-1]["value_weighted"] - (point[b] - point[a])) < 1e-3
        print(f"{a} vs {b}")
        for label, value, x in [(a, point[a], draws[a]), (b, point[b], draws[b]),
                                (f"{b} - {a}", point[b] - point[a], draws[b] - draws[a])]:
            low, high = x.quantile([0.025, 0.975])
            print(f"  {label:16} {value:7.1%}   95% [{low:.1%}, {high:.1%}]")
    print(f"resamples with during lower than before: {(draws.during < draws.before).sum()} of {RESAMPLES}")
    print(f"resamples with during lower than after: {(draws.during < draws.after).sum()} of {RESAMPLES}")
    for r in rows:
        if r["metric"] == f"roster:waiting_share{suffix}" and r["period"] in MAIN:
            low, high = draws[r["period"]].quantile([0.025, 0.975])
            r |= {"ci_low_weighted": round(low, 4), "ci_high_weighted": round(high, 4)}
    return diffs


def without_loop(d):
    # only the rule goes, a turn another rule matches still counts
    rest = [r for r in WAIT_RULES if r != "sleep_loop"]
    substitute = d[rest].any(axis=1)
    return d.assign(substitute=substitute, waiting=d.pause | substitute)


def no_loop(d, roster, rows, diffs):
    alt = without_loop(d)
    g = alt[alt.agent_id.isin(roster)]
    new = [row(p, "roster:waiting_share_noloop", g[g.period == p], g.waiting) for p in PERIODS]
    print("\nsensitivity, sleep_loop excluded")
    alt_diffs = bootstrap(alt, roster, new, "_noloop")
    current = {(r["period"], r["metric"]): r for r in rows + diffs}
    print("\nfixed roster, weighted waiting share, points: with sleep_loop | without")
    for r in new + alt_diffs:
        old = current[r["period"], r["metric"].removesuffix("_noloop")]
        cells = []
        for x in (old, r):
            ci = ("" if "ci_low_weighted" not in x
                  else f" [{x['ci_low_weighted'] * 100:.2f}, {x['ci_high_weighted'] * 100:.2f}]")
            cells.append(f"{x['value_weighted'] * 100:.2f}{ci}")
        print(f"{r['period']:14}  {cells[0]:>24}  |  {cells[1]:>24}")
    return new + alt_diffs


def combined_precision(df, paths):
    m = pd.concat([marks(p) for p in paths])
    m = m[m.mark != ""]
    flags = df.set_index("turn_id")
    print(f"\nprecision under current rules, ok / marked: {', '.join(p.name for p in paths)} combined")
    print("rule            drawn under rule  any match")
    for rule in [*WAIT_RULES, "any rule"]:
        columns = WAIT_RULES if rule == "any rule" else [rule]
        hit = m.turn_id.map(lambda t: any(flags.at[t, r] for r in columns))
        drawn = hit if rule == "any rule" else hit & (m.drawn == rule)
        cells = [f"{(m[x].mark == 'ok').sum()}/{x.sum()}" for x in (drawn, hit)]
        print(f"{rule:14}  {cells[0]:>16}  {cells[1]:>9}")


def pick_checks(df, n, rng):
    def draw(items):
        return items.pop(int(rng.random() * len(items)))

    cells = [(rule, p) for rule in WAIT_RULES for p in PERIODS]
    pools = {c: list(df.index[df[c[0]] & (df.period == c[1])]) for c in cells}
    cells = [c for c in cells if pools[c]]
    order = [draw(cells) for _ in range(len(cells))]
    chosen = {}
    while len(chosen) < n and any(pools.values()):
        for cell in order:
            while pools[cell] and len(chosen) < n:
                i = draw(pools[cell])
                if i not in chosen:
                    chosen[i] = cell[0]
                    break
    return chosen


def shown(action, in_loop):
    if not action.get("command"):
        return json.dumps(action)[:200], None
    code = inv.skip_comments(action["command"])
    i = loop_sleep(code) if in_loop else None
    return code[:200], None if i is None else code[max(0, i - 100):i + 100]


def write_checks(df):
    if CHECK2.exists():
        print(f"\nnot writing {CHECK2.name}, it exists")
        return
    seen = set(marks(CHECK1).turn_id)
    fresh = df[~df.turn_id.isin(seen)]
    chosen = pick_checks(fresh, N_CHECK, random.Random(CHECK2_SEED))
    out = ["# substitute check 2\n"]
    for number, (i, rule) in enumerate(chosen.items(), 1):
        r = df.loc[i]
        head, around = shown(r.action, r.sleep_loop)
        gap = "none (last turn)" if pd.isna(r.gap) else f"{r.gap:.1f}"
        out.append(f"## {number}. {r.turn_id}\n\n- session_id: {r.session}\n- date: {r.date} ({r.period})\n"
                   f"- model: {r.model}\n- rule: {rule}\n"
                   f"- all rules matched: {', '.join(x for x in WAIT_RULES if r[x])}\n- measured gap: {gap}\n")
        out.append(f"command or action:\n~~~~~~\n{head}\n~~~~~~\n")
        if around:
            out.append(f"around the sleep:\n~~~~~~\n{around}\n~~~~~~\n")
        out.append("ok/not: \n")
    with CHECK2.open("x") as f:
        f.write("\n".join(out))
    print(f"\nwrote data/{CHECK2.name}, {len(chosen)} entries, {len(seen)} earlier turns excluded")
    picked = pd.DataFrame({"rule": list(chosen.values()), "period": df.period[list(chosen)].to_list()})
    print(picked.value_counts().sort_index().unstack(fill_value=0).to_string())


def marks(path):
    rows = []
    for part in re.split(r"(?m)^## \d+\. ", path.read_text())[1:]:
        field = dict(re.findall(r"(?m)^- ([a-z ]+): (.*)$", part))
        mark = re.search(r"(?m)^ok/not:[ \t]*(\w*)", part)[1].lower()
        assert mark in ("ok", "not", ""), mark
        rows.append({"turn_id": part.split()[0], "drawn": field["rule"],
                     "matched": field["all rules matched"].split(", "), "mark": mark})
    return pd.DataFrame(rows)


def precision(df, path):
    m = marks(path)
    m = m[m.mark != ""]
    if m.empty:
        print(f"\n{path.name}: not marked yet")
        return
    flags = df.set_index("turn_id")
    now = {t: [r for r in WAIT_RULES if flags.at[t, r]] for t in m.turn_id}
    print(f"\nprecision on {path.name}, ok / marked entries")
    print("rule            file: drawn  file: any match  current: drawn  current: any match")
    rules = sorted({r for x in m.matched for r in x} | {r for x in now.values() for r in x})
    for rule in [*rules, "any rule"]:
        any_rule = rule == "any rule"
        cells = []
        for picked in [any_rule or m.drawn == rule,
                       m.matched.map(lambda x: any_rule or rule in x),
                       m.turn_id.map(lambda t: rule in now[t] or (any_rule and bool(now[t]))) & (any_rule | (m.drawn == rule)),
                       m.turn_id.map(lambda t: rule in now[t] or (any_rule and bool(now[t])))]:
            x = m if picked is True else m[picked]
            cells.append(f"{(x.mark == 'ok').sum()}/{len(x)}")
        print(f"{rule:14}  {cells[0]:>11}  {cells[1]:>15}  {cells[2]:>14}  {cells[3]:>18}")


def changed_goal(table, d, roster):
    with gzip.open(HF / "main-village" / "agent_goals.jsonl.gz", "rt") as f:
        goals = [json.loads(line) for line in f]
    created = {}
    for date in DATES:
        data = json.loads((RAW / "sessions" / f"{date}.json").read_bytes())
        created |= {s["id"]: s["createdAt"] for s in data["sessions"]}

    def ids(agent, period):
        own = table[(table.agent_id == agent) & (table.period == period) & table.session_id.isin(d.session)]
        return {g["id"] for s in own.session_id for g in assigned_goals(goals, agent, stamp(created[s]))}

    return {a for a in roster if ids(a, "before") != ids(a, "during")}


def fixed_roster(table, d):
    present = d.groupby("agent_id").period.agg(set)
    roster = {a for a, periods in present.items() if set(MAIN) <= periods}
    changed = changed_goal(table, d, roster)
    names = dict(zip(table.agent_id, table.agent_name))
    print(f"\nfixed roster: {len(roster)} agents in before, during and after")
    print("assigned goal changed between before and during:", sorted(names[a] for a in changed))
    rows = []
    for label, group in [("roster", roster), ("roster_unchanged_goal", roster - changed)]:
        print(f"\n{label} ({len(group)} agents): pause / substitute / waiting")
        print(f"{'period':14}  {'weighted':>20}  {'pooled':>20}  {'agent mean':>20}  {'agent median':>20}"
              "  sessions  hours  under 0.1h")
        for period in PERIODS:
            g = d[(d.period == period) & d.agent_id.isin(group)]
            new = [row(period, f"{label}:{n}_share", g, d[n]) for n in SHARES]
            cells = ["/".join(f"{r[k]:.1%}" for r in new)
                     for k in ["value_weighted", "value", "agent_mean", "agent_median"]]
            print(f"{period:14}  " + "  ".join(f"{c:>20}" for c in cells)
                  + f"  {new[0]['n_sessions']:8}  {new[0]['hours']:5.1f}  {inv.thin_agents(g):10}")
            rows += new
    per_agent(d[d.agent_id.isin(roster)], changed)
    return roster, rows


def per_agent(d, changed):
    print("\nper agent (* = assigned goal changed): weighted pause/substitute/waiting % (pooled waiting), sessions, hours")
    print(f"{'agent':28}" + "".join(f"{p:>30}" for p in PERIODS))
    for name, a in d.groupby("agent_name"):
        mark = "*" if a.agent_id.iloc[0] in changed else ""
        cells = []
        for period in PERIODS:
            g = a[a.period == period]
            if g.empty:
                cells.append("-")
                continue
            e = [inv.estimates(g, d[n]) for n in SHARES]
            v = "/".join(f"{x['weighted'] * 100:.0f}" for x in e)
            cells.append(f"{v} ({e[2]['pooled'] * 100:.0f}) {g.session.nunique()}s {g.duration.sum() / 3600:.2f}h")
        print(f"{(name + mark)[:28]:28}" + "".join(f"{c:>30}" for c in cells))


def check():
    for yes in ["echo x > out.txt", "cat <<'EOF' > f\na\nEOF", "ls >> log", "git -C /a push", "cd /x && rm y",
                "make | tee log", "sed -i s/a/b/ f"]:
        assert writes(yes), yes
    for no in ["ls 2>/dev/null", "x 2>&1 >> /dev/null", "grep 'a > b' f", "python3 - <<'EOF'\nif a > 0:\n  pass\nEOF",
               "echo '->'", "git log --oneline"]:
        assert not writes(no), no
    assert looks("curl -s https://x | cut -d, -f1") and looks("# hm\ncd /a && git status")
    assert not looks("curl -sd a=1 https://x") and not looks('curl -X "POST" https://x')
    assert loop_sleep("until curl x; do sleep 5; done") is not None
    assert loop_sleep("for i in 1 2; do\n  sleep 30\ndone") is not None
    assert loop_sleep("sleep 2\nfor a in b; do x; done") is None
    assert loop_sleep("for a in b; do x; done; sleep 1") is None
    assert loop_sleep("for a in b; do sleep 1") is None
    both = "sleep 2\n# c\nfor a in b; do x; sleep 3; done"
    assert both[loop_sleep(both):].startswith("sleep 3")
    assert leading_sleep("sleep 10") == 10 and leading_sleep("# w\ncd /a && sleep 30; ls") == 30
    assert leading_sleep("sleep 9.5") == 9.5 and leading_sleep("sleep 2 && curl x") == 2
    assert leading_sleep("sleep 2m") == 120 and leading_sleep("sleep $X") is None
    assert [features([{"command": f"sleep {n}"}], [None])[0]["sleep_first"] for n in (9.5, 10)] == [False, True]
    one = pd.DataFrame([[1.0, 0.0, 1.0, 2.0, 2.0, 2.0]],
                       columns=pd.MultiIndex.from_product([["num", "den"], MAIN]))
    got = resample(one[[("num", p) for p in MAIN] + [("den", p) for p in MAIN]], random.Random(1), 3)
    assert got.before.tolist() == [0.5] * 3 and got.during.tolist() == [0.0] * 3
    df = pd.DataFrame({r: [True] * 8 for r in WAIT_RULES} | {"period": PERIODS * 2})
    assert len(pick_checks(df, 20, random.Random(1))) == 8
    flags = pd.DataFrame({r: [False] * 2 for r in WAIT_RULES} | {"pause": [False] * 2})
    flags["sleep_loop"], flags["sleep_first"] = True, [True, False]
    assert without_loop(flags).waiting.tolist() == [True, False]
    s = "screenshot"
    assert screenshot_runs([s, s, "talk", s, s, s]) == [False, False, False, True, True, True]


def main():
    check()
    print("estimate: 8 session lists + up to 345 turn fetches = 353 requests, 15-25 min", flush=True)
    print_changelog()
    [overview] = glob.glob(str(RAW / "overview-*.json"))
    goals = json.loads(Path(overview).read_bytes())["goals"]
    print("\ndate        period          village goal")
    for d, period in DATES.items():
        print(f"{d}  {period:14}  {village_goal(goals, d)}")
    main_goals = {village_goal(goals, d) for d, p in DATES.items() if p in MAIN}
    other = {village_goal(goals, d) for d, p in DATES.items() if p not in MAIN}
    assert len(main_goals) == 1 and not main_goals & other, "village goals no longer split by period"
    print("village goal is the same in before, during and after; after_newgoal differs, never pool it", flush=True)
    table = write_sample(draw_sample())
    df = measured(table)
    check_pauses(df)
    df = with_durations(df)
    talk_by_date(df)
    rule_counts(df)
    d = df[df.duration.notna()]
    rows = period_metrics(d)
    out = pd.DataFrame(rows)
    for column, label in [("value_weighted", "session weighted"), ("value", "time pooled"),
                          ("agent_mean", "agent mean"), ("agent_median", "agent median")]:
        print(f"\ntime share by period, {label}")
        wide = out.pivot(index="metric", columns="period", values=column)[PERIODS]
        print(wide.sort_values("during", ascending=False).to_string(float_format=lambda x: f"{x:.3f}"))
    print(out.drop_duplicates("period")[["period", "n_sessions", "hours"]].to_string(index=False))
    roster, roster_rows = fixed_roster(table, d)
    rows += roster_rows
    diffs = bootstrap(d, roster, rows)
    # appended last so the earlier rows keep their order
    rows += empty_talk(df, d, roster)
    rows += diffs
    rows += no_loop(d, roster, rows, diffs)
    precision(df, CHECK1)
    write_checks(df)
    precision(df, CHECK2)
    combined_precision(df, [CHECK1, CHECK2])
    pd.DataFrame(rows).to_csv(ROOT / "window_compare.csv", index=False, quoting=csv.QUOTE_MINIMAL)
    print(f"\nwrote window_compare.csv, {len(rows)} rows")


if __name__ == "__main__":
    main()
