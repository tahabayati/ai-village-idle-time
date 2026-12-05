import contextlib
import csv
import glob
import gzip
import io
import json
import random
import re
import sys
from collections import Counter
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
WAIT_RULES = ["sleep_first", "timeout_first", "sleep_loop", "wait_action", "screenshot_run"]
SHARES = ["pause", "substitute", "waiting"]
LOOK_WORDS = {"cat", "ls", "grep", "head", "tail"}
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
    # drop heredoc bodies and blunt quoted text, so a ">" in either is not a redirect
    lines, end = [], None
    for line in command.replace("\\\n", " ").split("\n"):
        if end:
            end = None if line.strip() == end else end
            continue
        if line.lstrip().startswith("#"):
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


def sleep_in_loop(command):
    shell = shell_only(command)
    if not re.search(r"\b(?:for|while|until)\b", shell):
        return False
    depth = 0
    for token in re.findall(r"\bdo\b|\bdone\b|\bsleep ", shell):
        if token == "do":
            depth += 1
        elif token == "done":
            depth -= 1
        elif depth > 0:
            return True
    return False


def after_timeout(command):
    for word in code_of(command).split()[1:]:
        if not word.startswith("-") and not re.fullmatch(r"[\d.]+[smhd]?", word):
            return inv.first_word(word)[0][:30]
    return "(none)"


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
        word = inv.first_word(command)[0] if command else None
        rows.append({
            "sleep_first": word == "sleep", "timeout_first": word == "timeout",
            "sleep_loop": bool(command) and sleep_in_loop(command),
            "wait_action": kind == "wait", "screenshot_run": run,
            "effect": effect(kind, command),
            "timeout_wraps": after_timeout(command) if word == "timeout" else None,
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
    extra = []
    for session, g in df.groupby("session", sort=False):
        turns = json.loads((inv.TURNS / f"{session}.json").read_bytes())["turns"]
        turns.sort(key=lambda t: t["createdAt"])
        kept = turns[-len(g):]
        extra += features([t["agentAction"] for t in kept], [t["agentMessage"] for t in kept])
    assert len(extra) == len(df)
    df = pd.concat([df.reset_index(drop=True), pd.DataFrame(extra)], axis=1)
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
    print("word after timeout:", Counter(df.timeout_wraps.dropna()).most_common(15))
    print("\nturns per effect class")
    print(df.groupby(["effect", "period"]).size().unstack(fill_value=0)[PERIODS].to_string())


def period_metrics(d):
    rows = []

    def add(period, g, metric, mask):
        rows.append({"period": period, "metric": metric, "value": round(share(g, mask), 4),
                     "n_sessions": g.session.nunique(), "hours": round(g.duration.sum() / 3600, 2)})

    for period in PERIODS:
        g = d[d.period == period]
        for kind in sorted(d.action_type.unique()):
            add(period, g, f"time_share:{kind}", d.action_type == kind)
        for name in [*WAIT_RULES, *SHARES]:
            add(period, g, f"{name}_share", d[name])
        for name in ["change", "look", "unclassified"]:
            add(period, g, f"{name}_share", d.effect == name)
    return rows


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
        print(f"\n{label} ({len(group)} agents), time pooled")
        print("period          pause  substitute  waiting  sessions  hours")
        for period in PERIODS:
            g = d[(d.period == period) & d.agent_id.isin(group)]
            values = {n: share(g, d[n]) for n in SHARES}
            sessions, hours = g.session.nunique(), g.duration.sum() / 3600
            print(f"{period:14}  {values['pause']:5.1%}  {values['substitute']:10.1%}  "
                  f"{values['waiting']:7.1%}  {sessions:8}  {hours:5.1f}")
            rows += [{"period": period, "metric": f"{label}:{n}_share", "value": round(v, 4),
                      "n_sessions": sessions, "hours": round(hours, 2)} for n, v in values.items()]
    per_agent(d[d.agent_id.isin(roster)], changed)
    return rows


def per_agent(d, changed):
    print("\nper agent (* = assigned goal changed): pause/substitute/waiting %, sessions, hours")
    print(f"{'agent':28}" + "".join(f"{p:>26}" for p in PERIODS))
    for name, a in d.groupby("agent_name"):
        mark = "*" if a.agent_id.iloc[0] in changed else ""
        cells = []
        for period in PERIODS:
            g = a[a.period == period]
            if g.empty:
                cells.append("-")
                continue
            v = "/".join(f"{share(g, d[n]) * 100:.0f}" for n in SHARES)
            cells.append(f"{v} {g.session.nunique()}s {g.duration.sum() / 3600:.2f}h")
        print(f"{(name + mark)[:28]:28}" + "".join(f"{c:>26}" for c in cells))


def check():
    for yes in ["echo x > out.txt", "cat <<'EOF' > f\na\nEOF", "ls >> log", "git -C /a push", "cd /x && rm y",
                "make | tee log", "sed -i s/a/b/ f"]:
        assert writes(yes), yes
    for no in ["ls 2>/dev/null", "x 2>&1 >> /dev/null", "grep 'a > b' f", "python3 - <<'EOF'\nif a > 0:\n  pass\nEOF",
               "echo '->'", "git log --oneline"]:
        assert not writes(no), no
    assert looks("curl -s https://x | cut -d, -f1") and looks("# hm\ncd /a && git status")
    assert not looks("curl -sd a=1 https://x") and not looks('curl -X "POST" https://x')
    assert sleep_in_loop("until curl x; do sleep 5; done") and not sleep_in_loop("for a in b; do x; done; sleep 1")
    assert after_timeout("timeout -k 5 60s python3 x.py") == "python3"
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
    print("\ntime share by period")
    wide = out.pivot(index="metric", columns="period", values="value")[PERIODS]
    print(wide.sort_values("during", ascending=False).to_string(float_format=lambda x: f"{x:.3f}"))
    print(out.drop_duplicates("period")[["period", "n_sessions", "hours"]].to_string(index=False))
    rows += fixed_roster(table, d)
    pd.DataFrame(rows).to_csv(ROOT / "window_compare.csv", index=False, quoting=csv.QUOTE_MINIMAL)
    print(f"\nwrote window_compare.csv, {len(rows)} rows")


if __name__ == "__main__":
    main()
