import json
import re
from collections import Counter
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
TURNS = ROOT / "data" / "raw" / "turns"
SPLIT = "2026-03-24"
SCAFFOLD = {"mouse_move", "screenshot"}
# one char per repeat in the bare branch, a nested + here backtracks forever
PATH = r"""(?:"[^"]*"|'[^']*'|\\.|[^\s;&|"'\\])+"""
CD = re.compile(rf"\s*cd\s+{PATH}[ \t]*(?:&&|;)")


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


def first_word(command):
    prefixed = False
    while m := CD.match(command):
        command, prefixed = command[m.end():], True
    words = command.split()
    word = words[0] if words else "(none)"
    # never print the value of a leading assignment, it can be anything
    assign = re.match(r"[A-Za-z_]\w*=", word)
    return (assign.group() if assign else word), prefixed


def session_rows(actions):
    rows, prev = [], None
    for a in actions:
        kind = action_type(a)
        repeat = None
        if kind != "talk":
            if prev is not None:
                repeat = a == prev
            prev = a
        word, cd = first_word(a["command"]) if kind == "command" else (None, None)
        rows.append({"action_type": kind, "repeat": repeat, "word": word, "cd": cd})
    return rows


def load():
    sample = pd.read_csv(ROOT / "sample.csv")
    agents = pd.read_csv(ROOT / "agents.csv", keep_default_na=False).set_index("id")
    rows, firsts = [], Counter()
    for s in sample.itertuples():
        if agents.flag[s.agent_id] == "claude-code":
            print(f"skipped claude-code session: {s.date} {s.agent_name} {s.session_id}")
            continue
        turns = json.loads((TURNS / f"{s.session_id}.json").read_bytes())["turns"]
        actions = [t["agentAction"] for t in sorted(turns, key=lambda t: t["createdAt"])]
        kind = action_type(actions[0])
        drop = kind in SCAFFOLD
        firsts[kind, "dropped" if drop else "kept"] += 1
        regime = "early" if s.date < SPLIT else "late"
        model = agents.model[s.agent_id]
        for r in session_rows(actions[1:] if drop else actions):
            rows.append(r | {"regime": regime, "model": model, "session": s.session_id})
    print("\nfirst turns")
    for (kind, what), n in sorted(firsts.items(), key=lambda x: (x[0][1], -x[1])):
        print(f"  {what:7} {kind:26} {n}")
    return pd.DataFrame(rows)


def inventory(df):
    out = df.groupby(["action_type", "regime"]).size().rename("count").reset_index()
    out["share"] = (out["count"] / out.groupby("regime")["count"].transform("sum")).round(4)
    out.to_csv(ROOT / "inventory.csv", index=False)
    wide = out.pivot(index="action_type", columns="regime", values=["count", "share"]).fillna(0)
    wide = wide.sort_values(("count", "late"), ascending=False)
    wide = wide.astype({c: int for c in wide.columns if c[0] == "count"})
    print("\naction type x regime")
    print(wide.to_string(float_format=lambda x: f"{x:.3f}"))


def commands(df):
    for regime, g in df[df.action_type == "command"].groupby("regime"):
        print(f"\n{regime}: {len(g)} commands, cd-prefixed {g.cd.sum()} ({g.cd.mean():.1%})")
        for word, n in g.word.value_counts().head(30).items():
            print(f"  {n:5}  {n / len(g):6.1%}  {word[:40]}")


def repeats(df):
    # repeat is empty for talk turns and for the first non-talk turn of a session
    d = df.dropna(subset=["repeat"]).astype({"repeat": bool})
    for by in ["regime", "model"]:
        t = d.groupby(by).agg(repeats=("repeat", "sum"), turns=("repeat", "size"),
                              sessions=("session", "nunique"), share=("repeat", "mean"))
        print(f"\nrepeats by {by}")
        print(t.sort_values("share", ascending=False).to_string(float_format=lambda x: f"{x:.3f}"))


def check():
    ls = {"command": "ls"}
    r = session_rows([ls, None, dict(ls), {"command": "pwd"}, None])
    assert [x["repeat"] for x in r] == [None, None, True, False, None]
    assert first_word('cd "/a b" && git log') == ("git", True)
    assert first_word("cd /x; cd y && ls") == ("ls", True)
    assert first_word("cd /x") == ("cd", False)
    assert first_word("cd /" + "a" * 5000 + " || ls") == ("cd", False)
    assert first_word("TOKEN=abc curl x") == ("TOKEN=", False)
    assert action_type({"command": "ls", "restart": True}) == "command"
    assert action_type({"restart": True}) == "restart"
    assert action_type({"coordinate": [1, 2], "text": None}) == "unknown"


def main():
    check()
    df = load()
    print(f"\nsessions {df.session.nunique()}  turns {len(df)}")
    inventory(df)
    commands(df)
    repeats(df)


if __name__ == "__main__":
    main()
