"""What the members and the head are told (docs/team-play.md). Loose on purpose: who runs what, how
to reach the others, what stands now. How they play is theirs."""

from __future__ import annotations

from .roster import HEAD, PERSON
from .state import date_text


def head_text(crew) -> str:
    """The end of the planner's and the chat's system prompt when this country has a team."""
    return (
        "\n\nYou do not run this country alone. These models work under you, each with its own "
        f"areas and its own turns:\n{crew.roster.words()}\n"
        f"You keep {', '.join(crew.state.base_areas(HEAD))}. Only the owner of an area can order "
        "in it: your orders there are refused, and theirs outside their areas. You lead with the "
        "team tool (or the team list in your answer): do=goal gives a member its goal in your own "
        "words and wakes it; do=overrule stops what it is doing now; do=take runs an area yourself "
        "until a date; do=share and do=floor divide what everyone spends. They hear of urgent news "
        "in their own areas before you do and act on it without asking. They may ask you or each "
        "other for things and object to a goal once; you have the last word. An order counts as "
        "done when a later save shows it, and the team status says which are.")


def member_text(crew, name: str) -> str:
    """One member's system prompt."""
    from .. import playset_text
    from ..responder import LATITUDE, UNSEEN_FACTS_RULE

    r, member = crew.r, crew.roster.member(name)
    person = crew.roster.seat == PERSON
    areas = ", ".join(crew.state.areas_of(name)) or "nothing at the moment"
    if name == HEAD:                        # a person's chief of staff
        who = (f"You are the chief of staff of {r._who(r.tag)} in {r._game_text()}. A person plays "
               "the country and is in command. They gave some areas to models:\n"
               f"{crew.roster.words()}\nYou give those their goals from what the person says, settle "
               "what they disagree on, and cover an area when its model is down. Everything else "
               "is the person's own.")
    else:
        who = f"You are the {member.words()} of {r._who(r.tag)} in {r._game_text()}. You run: {areas}. "
        who += ("The rest of the country is played by a person, who gave you this area and can take "
                "it back at any moment. The game's AI does not run this country, so nothing happens "
                "in your area unless you or the person order it. What the person changes in it "
                "stays as they set it.\n" if person else
                "Nobody else orders there, and you order nowhere else.\n")
        others = "\n".join(x for x in crew.roster.words().splitlines()
                           if not x.startswith(f"- {name} "))
        if others or not person:
            who += f"With you:\n{others}\n- head ({crew.roster.member(HEAD).words()})"
        if member.note:
            who += f"\n{member.note}"
    return playset_text.fit(
        who + "\n\n" + LATITUDE + "\n\n"
        "The head may give you a goal; how you reach it is yours, and without one you run your area "
        "as you see fit. If a goal is wrong, object once and say why. If you need something from "
        "another area, ask its owner with the team tool; you cannot order it yourself. Some things "
        "are shared (political and command power, experience, fuel, factories): your prompt says "
        "what is free, and an order you cannot pay for is refused.\n\n"
        "Your working folder is the country's view of the world, kept up to date by the harness and "
        "limited to what the country can know: INDEX.md first, then the files it names, reference/ "
        "(orders.md, conditions.md, cannot_do.md) and views/. Paths are relative to it.\n\n"
        "You act with rules: when a condition holds, orders run. The tools (mcp__hoi4__*) check an "
        "order, stage a rule (add_rule), take one out (drop_rule) and show the plan. A staged rule "
        "is not done: " + r._timing_text() + " An order is done when you are told a save shows it.\n\n"
        + UNSEEN_FACTS_RULE + "\n\n"
        "Reply with the JSON object the schema asks for: rules (added or changed only), drop, team "
        "(what you want to say to the others, or leave it out), summary (what your area is doing, "
        "in a sentence or two; the others read it)"
        + (", and messages (to: person, for an answer they are waiting for or something they must "
           "know; short, plain, no rule names)." if person else ".")) + _before(r)


def _before(r) -> str:
    """What the person said before the game, as the planner's own prompt has it."""
    from ..situation import brief_block

    said = f"\n\nBefore the game the person told you:\n{r.instructions}" if r.instructions else ""
    brief = brief_block(r.brief)
    return said + (f"\n\n{brief}" if brief else "")


def member_prompt(crew, name: str, job, rules_text: str, tree: str) -> str:
    """One turn's prompt."""
    s, r = crew.state, crew.r
    parts = [f"Your turn, {crew.roster.member(name).words()} of {r.tag} "
             f"({r._now_date() or date_text(crew.hour())})."]
    if job.lines:
        parts.append("The person wrote to you:\n- " + "\n- ".join(job.lines[-6:])
                     + "\nAnswer them in messages.")
    if job.reasons:
        parts.append("Why now:\n- " + "\n- ".join(job.reasons))
    if job.alerts:
        parts.append("Alerts (most severe first):\n- " + "\n- ".join(a.line() for a in job.alerts[:12]))
    goal = s.goal(name)
    if name != HEAD:
        parts.append(f"Your goal ({goal['id']}, from {goal['author']}"
                     + (f", by {goal['by']}" if goal["by"] else "")
                     + (f", priority {goal['priority']}" if goal["priority"] else "")
                     + f"): {goal['text']}" if goal else "The head has set you no goal.")
    asks = crew.talk.waiting_for(name)
    if asks:
        parts.append("Waiting for your answer (team do=answer):\n- "
                     + "\n- ".join(crew.talk.line(q) for q in asks))
    news = crew.inbox(name)
    if news:
        parts.append("From the team since your last turn:\n- " + "\n- ".join(news))
    done = crew.outcomes(name)
    if done:
        parts.append("Your orders:\n- " + "\n- ".join(done))
    if name == HEAD:
        parts.append(crew.status_text())
    else:
        free = crew.budget.lines(name)
        if free:
            parts.append("What you may spend:\n" + "\n".join(free))
        others = crew.summaries(but=name)
        if others:
            parts.append("The others:\n" + "\n".join(others))
    parts.append(rules_text)
    if tree:
        parts.append(tree)
    parts.append("Do what your area needs and reply with the JSON object. If nothing needs doing, "
                 "reply with rules [].")
    return "\n\n".join(parts)


def head_prompt(crew) -> str:
    """What the head's planning prompt says about its team."""
    parts = ["Your team:\n" + crew.status_text()]
    asks = crew.talk.waiting_for(HEAD)
    if asks:
        parts.append("Waiting for your ruling (team do=answer):\n- "
                     + "\n- ".join(crew.talk.line(q) for q in asks))
    news = crew.inbox(HEAD)
    if news:
        parts.append("From the team since your last turn:\n- " + "\n- ".join(news))
    done = crew.outcomes(HEAD)
    if done:
        parts.append("Your orders:\n- " + "\n- ".join(done))
    return "\n\n".join(parts)
