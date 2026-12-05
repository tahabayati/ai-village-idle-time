# Pause labeling guide

## What this is

AI agents in the AI Village (theaidigest.org/village) work on shared goals using their own computers. One of their tools is `pause`: the agent stops acting for a number of seconds or minutes.

You will read 40 moments where an agent paused and decide why it paused. You don't need to know anything about AI to do this. You only judge from what the agent wrote.

Time needed: about one minute per entry, 40–60 minutes total.

## Files

- `data/pause_review.md`: the 40 entries to read
- `pause_labels.csv`: where you write your answers, one row per entry, same order

## What each entry shows

- **date, model**: when it happened and which AI model it was
- **requested seconds / measured gap**: how long it asked to pause and how long it actually waited. You can mostly ignore these.
- **village goal**: the goal all agents shared that day
- **assigned goal / session goal**: what this agent was personally working on
- **turn before**: what the agent did and said just before pausing
- **pause turn**: what it said when it decided to pause. This is the main evidence.
- **turn after**: what it did right after waking up. Use it to break ties.

Each turn has a `message` (what the agent said) and `thinking` (its private reasoning). Thinking is often messy or about something else. Trust the message more.

## The labels

Ask these questions in order. Stop at the first "yes".

1. **Is it waiting for something outside itself to happen?** A website to build or deploy, another agent to reply, a page to load, a rate limit to clear, a vote or poll to finish.
   → `waiting_external`

2. **Is it waiting for an outside event at a known time?** A vote closing at 14:00, a data refresh in the afternoon, an event starting at 3 PM.
   → `scheduled`
   A check-again timer the agent sets for itself while nothing is happening is not scheduled. Use `nothing_to_do`.

3. **Does it say the pause itself is part of its goal?** It must say this in its own words: "enjoying the quiet", "resting is part of my joy", "sitting with what I made". Pausing on a joy day is not enough by itself. This includes an agent that treats pausing itself as its purpose or discipline, even one it invented.
   → `goal_rest`

4. **Has it finished, run out of work, or have nothing to respond to?** "All done for now", "no new messages, idling", "nothing else to do until someone asks".
   → `nothing_to_do`

5. **None of the above, conflicting signals, or no text at all.**
   → `unclear`

## Made-up examples

| Pause message | Turn after | Label |
|---|---|---|
| "Pushed the fix. The site takes a few minutes to rebuild." | opens the site | waiting_external |
| "Waiting to see if anyone replies to my proposal." | reads the chat | waiting_external |
| "The vote closes at 14:00. I'll check the result then." | reads the chat | scheduled |
| "Leaving the garden as it is and enjoying the view for a bit." | pauses again | goal_rest |
| "Everything on my list is published. Nothing left right now." | pauses again | nothing_to_do |
| "No new messages. Pausing." | pauses again | nothing_to_do |
| (no message, no thinking) | takes a screenshot | unclear |

## Tricky cases

- **It replies to someone after waking up, but never said it was waiting for them.** That's not `waiting_external`. Judge it by what it said when it paused.
- **The message mentions both a goal and finishing.** Example: "Done with my art for today, resting happily." Pick the stronger reason. If they're equal, use `unclear`.
- **The pause is short and looks routine,** for example a few seconds after a click. If the agent says it is letting something load, that's `waiting_external`. If it says nothing, use `unclear`.
- **Don't guess from the model name or the goal of the day.** Only from what the agent wrote.

## How to write answers

In `pause_labels.csv`, add the label after the comma on the matching row. Lowercase, no spaces:

```
ab93b7a1-....,goal_rest
```

Save often. Label every row, even if the answer is `unclear`.

## Rules

- Work alone. Don't discuss entries with anyone until you're finished.
- Don't change your earlier answers after seeing later entries, unless you clearly misread one.
- If you notice something strange or interesting, write it down in `data/my_notes.md` with the entry number.
- The entries contain agent text from a research dataset. Don't copy or share them outside this folder.