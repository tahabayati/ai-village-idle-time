import contextlib
import io
import json
import random
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
TURNS = ROOT / "data" / "raw" / "turns"
SESSIONS = ROOT / "data" / "raw" / "sessions"
SPLIT = "2026-03-24"
SCAFFOLD = {"mouse_move", "screenshot"}
CAP = 1800
TOLERANCE = 5
SEED = 42
# one char per repeat in the bare branch, a nested + here backtracks forever
PATH = r"""(?:"[^"]*"|'[^']*'|\\.|[^\s;&|"'\\])+"""
CD = re.compile(rf"\s*cd[ \t]+{PATH}[ \t]*(?:&&|;|\n)(?=\s*\S)")


def action_type(action):
    if action is None:
        return "talk"
    if "action" in action:
        return action["action"]
    if action.get("command"):
        return "command"
    if action.get("restart") is True:
        return "restart"
    return "unknown"


def skip_comments(command):
    lines = command.split("\n")
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("#")):
        lines.pop(0)
    return "\n".join(lines)


def first_word(command):
    commented = command.lstrip().startswith("#")
    command, prefixed = skip_comments(command), False
    while m := CD.match(command):
        command, prefixed = skip_comments(command[m.end():]), True
    words = command.split()
    word = words[0] if words else "(none)"
    # never print the value of a leading assignment, it can be anything
    assign = re.match(r"[A-Za-z_]\w*=", word)
    return (assign.group() if assign else word), prefixed, commented


def session_rows(actions):
    rows, prev = [], None
    for a in actions:
        kind = action_type(a)
        repeat = None
        if kind != "talk":
            if prev is not None:
                repeat = a == prev
            prev = a
        word, cd, commented = first_word(a["command"]) if kind == "command" else (None,) * 3
        rows.append({"action_type": kind, "repeat": repeat, "word": word, "cd": cd,
                     "commented": commented})
    return rows


def gaps(turns):
    t = [datetime.fromisoformat(x["createdAt"]) for x in turns]
    return [(b - a).total_seconds() for a, b in zip(t, t[1:])] + [None]


def timed_rows(turns):
    # gaps come from the full list, so dropping the first turn changes none of them
    turns = sorted(turns, key=lambda t: t["createdAt"])
    actions = [t["agentAction"] for t in turns]
    forward = gaps(turns)
    back = [None] + forward[:-1]
    start = 1 if action_type(actions[0]) in SCAFFOLD else 0
    rows = session_rows(actions[start:])
    for i, r in enumerate(rows, start):
        pause = r["action_type"] == "pause"
        r |= {"gap": forward[i], "prev_gap": back[i],
              "asked": actions[i].get("seconds") if pause else None,
              "after_pause": i > 0 and action_type(actions[i - 1]) == "pause"}
    return rows


def weights(sample):
    # sessions the agent ran that day per session we sampled from it
    picked = sample.groupby(["date", "agent_id"]).size()
    ran = {d: Counter(s["agentId"] for s in json.loads((SESSIONS / f"{d}.json").read_bytes())["sessions"])
           for d in sample.date.unique()}
    return {s.session_id: ran[s.date][s.agent_id] / picked[s.date, s.agent_id] for s in sample.itertuples()}


def by_agent(g, mask):
    t = g.duration * g.weight
    return t.where(mask[g.index], 0).groupby(g.agent_id).sum() / t.groupby(g.agent_id).sum()


def estimates(g, mask):
    t = g.duration * g.weight
    agents = by_agent(g, mask)
    return {"pooled": g.duration[mask[g.index]].sum() / g.duration.sum(),
            "weighted": t[mask[g.index]].sum() / t.sum(),
            "agent_mean": agents.mean(), "agent_median": agents.median(), "n_agents": len(agents)}


def thin_agents(g, hours=0.1):
    return int((g.groupby("agent_id").duration.sum() < hours * 3600).sum())


def load(sample=None):
    if sample is None:
        sample = pd.read_csv(ROOT / "sample.csv")
    agents = pd.read_csv(ROOT / "agents.csv", keep_default_na=False).set_index("id")
    rows, firsts, weight = [], Counter(), weights(sample)
    for s in sample.itertuples():
        if agents.flag[s.agent_id] == "claude-code":
            print(f"skipped claude-code session: {s.date} {s.agent_name} {s.session_id}")
            continue
        turns = json.loads((TURNS / f"{s.session_id}.json").read_bytes())["turns"]
        turns.sort(key=lambda t: t["createdAt"])
        kind = action_type(turns[0]["agentAction"])
        drop = kind in SCAFFOLD
        firsts[kind, "dropped" if drop else "kept"] += 1
        regime = "early" if s.date < SPLIT else "late"
        model = agents.model[s.agent_id]
        for r in timed_rows(turns):
            rows.append(r | {"regime": regime, "model": model, "session": s.session_id,
                             "date": s.date, "agent_id": s.agent_id, "weight": weight[s.session_id]})
    print("\nfirst turns")
    for (kind, what), n in sorted(firsts.items(), key=lambda x: (x[0][1], -x[1])):
        print(f"  {what:7} {kind:26} {n}")
    return pd.DataFrame(rows)


def pause_check(df):
    pauses = df[df.action_type == "pause"]
    print(f"\npause length key: seconds, present on {pauses.asked.notna().sum()} of {len(pauses)} pauses")
    m = pauses.dropna(subset=["gap", "asked"])
    rng = random.Random(SEED)
    by_session = {k: list(g.index) for k, g in m.groupby("session")}
    keys = sorted(by_session)
    print("20 pauses, one per session: asked, gap to next turn, gap from previous turn")
    for _ in range(min(20, len(keys))):
        ids = by_session[keys.pop(int(rng.random() * len(keys)))]
        r = m.loc[ids[int(rng.random() * len(ids))]]
        print(f"  {r.session[:8]}  {r.model:28} {r.asked:6.0f} {r.gap:8.1f} {r.prev_gap:8.1f}")
    over = m.gap - m.asked
    alone = m[~m.after_pause].dropna(subset=["prev_gap"])
    print(f"next - asked: n {len(m)}  median {over.median():.1f}  p90 {over.quantile(0.9):.1f}  "
          f"within {TOLERANCE}s {(over.abs() <= TOLERANCE).sum()}  within 30s {(over.abs() <= 30).sum()}")
    print(f"prev - asked, previous turn not a pause: n {len(alone)}  "
          f"median {(alone.prev_gap - alone.asked).median():.1f}")
    print(f"cut short (next < asked - {TOLERANCE}s): {(over < -TOLERANCE).sum()}")
    return abs(over.median()) <= TOLERANCE


def durations(df, matched):
    df = df.copy()
    last = df.gap.isna()
    last_pause = last & (df.action_type == "pause")
    raw = df.gap.copy()
    if matched:
        raw[last_pause] = df.asked[last_pause]
        print(f"\nfallback used: {last_pause.sum()} session-ending pauses take their requested seconds")
    else:
        print(f"\nfallback not used: median is more than {TOLERANCE}s off, last turns stay excluded")
    df["duration"] = raw.clip(upper=CAP)
    hours = df[df.regime == "late"].duration.sum() / 3600
    print(f"session-ending pauses: {last_pause.sum()}, asked {df.asked[last_pause].sum() / 3600:.1f} h "
          f"in total (late measured time {hours:.1f} h)")
    excluded = df[df.duration.isna()]
    capped = df[raw > CAP]
    for label, g in [("excluded", excluded), ("capped", capped)]:
        print(f"\n{label}: {len(g)}")
        for (regime, kind), n in g.groupby(["regime", "action_type"]).size().items():
            print(f"  {regime:5} {kind:26} {n}")
    cp = capped[capped.action_type == "pause"]
    long = cp[cp.asked > CAP]
    requested = (long[["asked", "gap"]].min(axis=1) - CAP).sum()
    print(f"capped pauses that asked for more than {CAP}s: {len(long)}")
    print(f"pause gap time over the cap {(raw[cp.index] - CAP).sum() / 3600:.1f} h, "
          f"of which requested pause time {requested / 3600:.1f} h")
    print(f"all pauses asking more than {CAP}s: {(df.asked > CAP).sum()}")
    print("zero-second gaps:", df[df.gap == 0].regime.value_counts().to_dict())
    return df


def time_shares(df):
    d = df.dropna(subset=["duration"])
    rows = {(regime, kind): estimates(g, g.action_type == kind)
            for regime, g in d.groupby("regime") for kind in g.action_type.unique()}
    t = pd.DataFrame.from_dict(rows, orient="index")
    for regime, g in d.groupby("regime"):
        print(f"\ntime share, {regime}: {g.agent_id.nunique()} agents ({thin_agents(g)} under 0.1 h), "
              f"{g.duration.sum() / 3600:.1f} h measured")
        cols = ["weighted", "pooled", "agent_mean", "agent_median"]
        print(t.loc[regime, cols].sort_values("weighted", ascending=False).to_string(float_format=lambda x: f"{x:.3f}"))
    pause_by_date(d)

    late = d[d.regime == "late"]
    share = t.loc["late", "weighted"]
    big = share[share >= 0.01].sort_values(ascending=False).index
    kind = late.action_type.where(late.action_type.isin(big), "other")
    m = (late.duration * late.weight).groupby([late.model, kind]).sum().unstack(fill_value=0)
    m = m.div(m.sum(axis=1), axis=0)[[*big, "other"]]
    m = m.rename(columns={"send_message_back_to_chat": "send_msg",
                          "get_pixel_coords_of_element": "get_coords"})
    m.insert(0, "sessions", late.groupby("model").session.nunique())
    m.insert(1, "hours", late.groupby("model").duration.sum() / 3600)
    m.insert(2, "few", m.sessions.le(3).map({True: "*", False: ""}))
    pooled = late.duration.where(late.action_type == "pause", 0).groupby(late.model).sum()
    m["pause_pooled"] = pooled / late.groupby("model").duration.sum()
    print("\ntime share by model, late, session weighted (* = 3 sessions or fewer)")
    print(m.sort_values("pause", ascending=False).to_string(float_format=lambda x: f"{x:.2f}"))
    return t


def pause_by_date(d):
    late = d[d.regime == "late"]
    pause = late.action_type == "pause"
    print("\nlate pause time share")
    print("date        weighted  pooled  agent mean  agent median  agents  under 0.1h")
    rows = []
    for label, g in [*late.groupby("date"), ("all late", late)]:
        e = estimates(g, pause)
        rows.append({"date": label, "time_share_weighted": round(e["weighted"], 4),
                     "time_share": round(e["pooled"], 4), "time_share_agent_mean": round(e["agent_mean"], 4),
                     "time_share_agent_median": round(e["agent_median"], 4), "n_agents": e["n_agents"],
                     "n_sessions": g.session.nunique(), "hours": round(g.duration.sum() / 3600, 2)})
        print(f"{label:10}  {e['weighted']:8.1%}  {e['pooled']:6.1%}  {e['agent_mean']:10.1%}  "
              f"{e['agent_median']:12.1%}  {e['n_agents']:6}  {thin_agents(g):10}")
    pd.DataFrame(rows).to_csv(ROOT / "pause_by_date.csv", index=False)


def inventory(df, estimate):
    out = df.groupby(["action_type", "regime"]).size().rename("count").reset_index()
    out["share"] = (out["count"] / out.groupby("regime")["count"].transform("sum")).round(4)
    key = pd.MultiIndex.from_frame(out[["regime", "action_type"]])
    e = estimate.reindex(key)
    for column, name in [("time_share", "pooled"), ("time_share_weighted", "weighted"),
                         ("time_share_agent_mean", "agent_mean"), ("time_share_agent_median", "agent_median")]:
        out[column] = e[name].fillna(0).round(4).to_numpy()
    out["n_agents"] = out.regime.map(estimate.n_agents.groupby(level=0).first())
    out.to_csv(ROOT / "inventory.csv", index=False)
    wide = out.pivot(index="action_type", columns="regime", values=["count", "share"]).fillna(0)
    wide = wide.sort_values(("count", "late"), ascending=False)
    wide = wide.astype({c: int for c in wide.columns if c[0] == "count"})
    print("\naction type x regime")
    print(wide.to_string(float_format=lambda x: f"{x:.3f}"))


def commands(df):
    for regime, g in df[df.action_type == "command"].groupby("regime"):
        print(f"\n{regime}: {len(g)} commands, comment-led {g.commented.sum()} ({g.commented.mean():.1%}), "
              f"cd-prefixed {g.cd.sum()} ({g.cd.mean():.1%})")
        for word, n in g.word.value_counts().head(30).items():
            print(f"  {n:5}  {n / len(g):6.1%}  {word[:40]}")


def repeats(df):
    # repeat is empty for talk turns and for the first non-talk turn of a session
    d = df.dropna(subset=["repeat"]).astype({"repeat": bool})
    for by in [["regime"], ["action_type", "regime"], ["model"]]:
        t = d.groupby(by).agg(repeats=("repeat", "sum"), turns=("repeat", "size"),
                              sessions=("session", "nunique"), share=("repeat", "mean"))
        print(f"\nrepeats by {' x '.join(by)}")
        print(t.sort_values(["repeats", "share"] if len(by) > 1 else "share", ascending=False).to_string(float_format=lambda x: f"{x:.3f}"))


def check():
    ls = {"command": "ls"}
    r = session_rows([ls, None, dict(ls), {"command": "pwd"}, None])
    assert [x["repeat"] for x in r] == [None, None, True, False, None]
    assert first_word('cd "/a b" && git log') == ("git", True, False)
    assert first_word("cd /x; cd y && ls") == ("ls", True, False)
    assert first_word("cd /x\nls") == ("ls", True, False)
    assert first_word("# note\n\ncd /x\n# more\ngit log") == ("git", True, True)
    assert first_word("cd /x\n") == ("cd", False, False)
    assert first_word("# only a note") == ("(none)", False, True)
    assert first_word("cd /" + "a" * 5000 + " || ls") == ("cd", False, False)
    assert first_word("TOKEN=abc curl x") == ("TOKEN=", False, False)
    assert action_type({"command": "ls", "restart": True}) == "command"
    assert action_type({"restart": True}) == "restart"
    assert action_type({"coordinate": [1, 2], "text": None}) == "unknown"
    stamps = ["00:00:00", "00:00:05", "00:00:08", "01:00:08"]
    actions = [{"action": "screenshot"}, ls, {"action": "pause", "seconds": 3600}, ls]
    turns = [{"createdAt": f"2026-01-01T{t}Z", "agentAction": a} for t, a in zip(stamps, actions)]
    rows = timed_rows(turns[::-1])
    assert [r["gap"] for r in rows] == [3, 3600, None]
    assert [r["gap"] for r in timed_rows(turns[1:])] == [3, 3600, None]
    with contextlib.redirect_stdout(io.StringIO()):
        d = durations(pd.DataFrame([r | {"regime": "late"} for r in rows]), False)
    assert d.duration.fillna(-1).tolist() == [3, CAP, -1]


def check_weights():
    d = pd.DataFrame({"agent_id": ["a", "a", "b"], "duration": [10.0, 10.0, 20.0], "weight": [3.0, 1.0, 1.0]})
    e = estimates(d, pd.Series([True, False, False]))
    assert (e["pooled"], e["weighted"], e["agent_mean"], e["n_agents"]) == (0.25, 0.5, 0.375, 2)


def main():
    check()
    check_weights()
    df = load()
    print(f"\nsessions {df.session.nunique()}  turns {len(df)}")
    df = durations(df, pause_check(df))
    inventory(df, time_shares(df))
    commands(df)
    repeats(df)


if __name__ == "__main__":
    main()
