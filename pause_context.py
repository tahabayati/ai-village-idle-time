import contextlib
import csv
import glob
import gzip
import io
import json
import random
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

import inventory as inv

ROOT = Path(__file__).parent
RAW = ROOT / "data" / "raw"
REVIEW = ROOT / "data" / "pause_review.md"
LABELS = ROOT / "pause_labels.csv"
CHOICES = "waiting_external, nothing_to_do, goal_rest, scheduled, unclear"
N = 40
PER_SESSION = 2
SEED = 42


def read_csv(name):
    with (ROOT / name).open(newline="") as f:
        return list(csv.DictReader(f))


def stamp(text):
    # hub timestamps are utc without a suffix, api ones end in Z
    t = datetime.fromisoformat(text)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def village_goal(goals, date):
    [g] = [g for g in goals if g["startDate"] <= date <= (g.get("endDate") or "9999")]
    return g["goal"].strip()


def assigned_goals(goals, agent_id, at):
    return [g for g in goals
            if g["agent_id"] == agent_id
            and (not g["start_time"] or stamp(g["start_time"]) <= at)
            and (not g["end_time"] or at <= stamp(g["end_time"]))]


def pause_pool(sample):
    sessions = {}
    for path in (RAW / "sessions").glob("*.json"):
        sessions |= {s["id"]: s for s in json.loads(path.read_bytes())["sessions"]}
    agents = {a["id"]: a for a in read_csv("agents.csv")}
    pool = []
    for s in sample:
        if s["date"] < inv.SPLIT or agents[s["agent_id"]]["flag"] == "claude-code":
            continue
        turns = json.loads((inv.TURNS / f"{s['session_id']}.json").read_bytes())["turns"]
        turns.sort(key=lambda t: t["createdAt"])
        gaps = inv.gaps(turns)
        scaffold = inv.action_type(turns[0]["agentAction"]) in inv.SCAFFOLD
        for i, t in enumerate(turns):
            if inv.action_type(t["agentAction"]) != "pause":
                continue
            pool.append(s | {
                "model": agents[s["agent_id"]]["model"], "turn": t, "gap": gaps[i],
                "prev": turns[i - 1] if i else None, "prev_is_scaffold": i == 1 and scaffold,
                "next": turns[i + 1] if i + 1 < len(turns) else None,
                "session_goal": sessions[s["session_id"]]["sessionGoal"],
            })
    return pool


def pick(pool, n, rng):
    def draw(items):
        return items[int(rng.random() * len(items))]

    left = sorted({p["model"] for p in pool})
    order = [left.pop(int(rng.random() * len(left))) for _ in range(len(left))]
    chosen, used, taken = [], {}, set()
    while len(chosen) < n:
        before = len(chosen)
        for model in order:
            if len(chosen) == n:
                break
            free = [p for p in pool if p["model"] == model and p["turn"]["id"] not in taken
                    and used.get(p["session_id"], 0) < PER_SESSION]
            if not free:
                continue
            fresh = [p for p in free if p["session_id"] not in used]
            p = draw(fresh or free)
            chosen.append(p)
            taken.add(p["turn"]["id"])
            used[p["session_id"]] = used.get(p["session_id"], 0) + 1
        if len(chosen) == before:
            break
    return chosen


def block(title, text, limit=None):
    text = (text or "").strip()[:limit] or "(empty)"
    # tildes, because messages often contain backtick fences
    return f"{title}:\n~~~~~~\n{text}\n~~~~~~\n"


def turn_block(title, turn, limit):
    msg = turn["agentMessage"] or {}
    return (f"**{title}** (action: {inv.action_type(turn['agentAction'])})\n\n"
            + block("message", msg.get("message"), limit)
            + block("thinking", msg.get("thinking"), limit))


def entry(number, p, goal, assigned):
    gap = "none (last turn)" if p["gap"] is None else f"{p['gap']:.1f}"
    out = [f"## {number}. {p['turn']['id']}\n",
           f"- turn_id: {p['turn']['id']}\n- session_id: {p['session_id']}\n"
           f"- date: {p['date']}\n- model: {p['model']}\n"
           f"- requested seconds: {p['turn']['agentAction']['seconds']}\n- measured gap: {gap}\n"
           f"- village goal: {goal}\n"]
    if not assigned:
        out.append("- assigned goal: none active\n")
    for g in assigned:
        out.append(block("assigned goal", f"{g['name']}\n{g['description'] or ''}"))
    out.append(block("session goal", p["session_goal"], 200))
    if p["prev"] is None:
        out.append("**turn before**: none\n")
    elif p["prev_is_scaffold"]:
        out.append("**turn before**: scaffold opening move, not the agent's own\n")
    else:
        out.append(turn_block("turn before", p["prev"], 400))
    out.append(turn_block("pause turn", p["turn"], 400))
    if p["next"] is None:
        out.append("**turn after**: none (session ended)\n")
    else:
        out.append(turn_block("turn after", p["next"], 200))
    out.append("label: \n")
    return "\n".join(out)


def write_review(chosen, goals, agent_goals):
    entries = []
    for number, p in enumerate(chosen, 1):
        assigned = assigned_goals(agent_goals, p["agent_id"], stamp(p["turn"]["createdAt"]))
        entries.append(entry(number, p, village_goal(goals, p["date"]), assigned))
    with REVIEW.open("x") as f:
        f.write(f"# pause review\n\nlabels: {CHOICES}\n\n" + "\n".join(entries))


def write_labels(chosen):
    with LABELS.open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(["turn_id", "label"])
        w.writerows([p["turn"]["id"], ""] for p in chosen)


def write_files(chosen, goals, agent_goals):
    ids = [p["turn"]["id"] for p in chosen]
    same = None
    if LABELS.exists():
        same = ids == [r["turn_id"] for r in read_csv(LABELS.name)]
        print(f"\nturn_ids in {LABELS.name} match this selection: {'yes' if same else 'NO'}")
    # neither file is ever overwritten, and a new one is never paired with ids that differ
    if REVIEW.exists():
        print(f"kept {REVIEW.name}")
    elif same is False:
        print(f"not writing {REVIEW.name}")
    else:
        write_review(chosen, goals, agent_goals)
        print(f"wrote {REVIEW.name}")
        if same is None:
            write_labels(chosen)
            print(f"wrote {LABELS.name}")


def date_shares(sample, goals):
    with contextlib.redirect_stdout(io.StringIO()):
        df = inv.load()
        df = inv.durations(df, inv.pause_check(df))
    df["date"] = df.session.map({s["session_id"]: s["date"] for s in sample})
    d = df[(df.regime == "late") & df.duration.notna()]
    saved = pd.read_csv(ROOT / "inventory.csv")
    [expected] = saved[(saved.regime == "late") & (saved.action_type == "pause")].itertuples()
    total = inv.estimates(d, d.action_type == "pause")
    assert round(total["pooled"], 4) == expected.time_share, "does not match inventory.csv"
    assert round(total["weighted"], 4) == expected.time_share_weighted, "does not match inventory.csv"
    print(f"\nlate pause time share by date (weighted {total['weighted']:.1%}, pooled {total['pooled']:.1%})")
    print("date        weighted  pooled  hours  sessions  village goal")
    for date, g in d.groupby("date"):
        e = inv.estimates(g, g.action_type == "pause")
        print(f"{date}  {e['weighted']:8.1%}  {e['pooled']:6.1%}  {g.duration.sum() / 3600:5.1f}  "
              f"{g.session.nunique():8}  {village_goal(goals, date)}")


def check():
    pool = [{"model": m, "session_id": s, "turn": {"id": f"{s}{i}"}}
            for m, s in [("a", "s1"), ("a", "s2"), ("b", "s3")] for i in range(5)]
    got = pick(pool, 40, random.Random(1))
    assert len(got) == 6 and len({p["turn"]["id"] for p in got}) == 6
    assert len({p["session_id"] for p in pick(pool, 4, random.Random(1))}) == 3
    g = [{"agent_id": "x", "start_time": "2026-01-01 10:00:00", "end_time": None}]
    assert assigned_goals(g, "x", stamp("2026-01-01T10:00:01.000Z")) == g
    assert assigned_goals(g, "x", stamp("2026-01-01T09:59:59Z")) == []


def main():
    check()
    sample = read_csv("sample.csv")
    [overview] = glob.glob(str(RAW / "overview-*.json"))
    goals = json.loads(Path(overview).read_bytes())["goals"]
    with gzip.open(ROOT / "data" / "hf" / "main-village" / "agent_goals.jsonl.gz", "rt") as f:
        agent_goals = [json.loads(line) for line in f]

    print(f"village goals from the goals list in {Path(overview).name}")
    for date in sorted({s["date"] for s in sample}):
        print(f"{date}  {village_goal(goals, date)}")

    pool = pause_pool(sample)
    saved = pd.read_csv(ROOT / "inventory.csv")
    [expected] = saved[(saved.regime == "late") & (saved.action_type == "pause")]["count"]
    assert len(pool) == expected, (len(pool), expected)
    chosen = pick(pool, N, random.Random(SEED))
    write_files(chosen, goals, agent_goals)

    c = pd.DataFrame(chosen)
    print(f"\npicked {len(c)} of {len(pool)} pauses, {c.session_id.nunique()} sessions, "
          f"{c.model.nunique()} models, {c.gap.isna().sum()} session-ending")
    print(c.model.value_counts().to_string(header=False))
    print(c.date.value_counts().sort_index().to_string(header=False))
    date_shares(sample, goals)


if __name__ == "__main__":
    main()
