"""A country run by several models, or by a person with models under them (docs/team-play.md).

``roster``  who owns which control-profile domain; ``routing``  which member an alert goes to;
``state``  the team's goals, areas, reservations and requests on disk; ``ledger``  every order from
accepted to seen in a save; ``budget``  the shared resources; ``gate``  the one check every order
passes before it leaves the harness; ``talk``  bounded requests between members; ``lane``  a
member's own turns; ``crew``  all of it wired to one Responder; ``seat``  what a member can do in
a country a person plays; ``hands``  the person's own changes in a delegated area.

Nothing here runs unless a country is started with a team: one model per country is the default.
"""
