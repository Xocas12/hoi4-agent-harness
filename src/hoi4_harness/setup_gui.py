"""The setup window.

Its first tab, **Play** (:class:`PlayPane`, #1055), is what a player sees: choose your country and
the AI's, press Play. It runs ``play-ai`` (play_model.py holds everything it decides). The older
tabs, for the native and paid-API modes, are behind "Developer settings".

``SetupController`` is what the window does, with no widget in it (tests drive it headless): edit
the countries, set a model and an instruction for each, hold the API keys without ever handing one
back, save ``setup.json``, start the run and report how it is going. ``SetupWindow`` is the Tk
shell around it. Both are written for someone who has never opened a terminal: plain words, no
flags, and a message (not a traceback) when something is missing.

The window can be closed while the run goes on: Start launches ``hoi4-harness start --setup ...``
as a background process (setup_model.launch), and the chat window or ``players.json`` shows it.
"""

from __future__ import annotations

import queue
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from . import play_model, setup_model
from .players import PlayersRegistry
from .setup_model import PlayerSetup, Setup


@dataclass
class StartResult:
    ok: bool
    problems: list[str]
    pid: int | None = None
    log_path: Path | None = None


@dataclass
class PlayerStatus:
    tag: str
    text: str


class SetupController:
    def __init__(self, setup: Setup | None = None, path: Path | None = None,
                 countries: list[tuple[str, str]] | None = None, launcher=None,
                 registry: PlayersRegistry | None = None, environ=None):
        self.path = Path(path) if path else setup_model.default_path()
        self.setup = setup if setup is not None else self._load()
        self.environ = environ
        self.install = setup_model.find_install(self.setup.game_dir or None, environ)
        if countries is None:
            try:
                countries = setup_model.load_countries(self.install, self._playset(), cached_only=True)
            except OSError:
                countries = []
        self.countries = countries
        self.launcher = launcher or setup_model.launch
        self.registry = registry or PlayersRegistry()
        self.launched: tuple[Path, int] | None = None     # (log path, pid) of the last Start

    def _load(self) -> Setup:
        try:
            return Setup.load(self.path)
        except (FileNotFoundError, ValueError):
            return Setup()

    # --- countries ----------------------------------------------------------

    def search(self, query: str) -> list[tuple[str, str]]:
        return setup_model.filter_countries(self.countries, query)

    def name_of(self, tag: str) -> str:
        return dict(self.countries).get(tag.upper(), "")

    def add_player(self, tag: str) -> PlayerSetup:
        tag = (tag or "").strip().upper()
        if len(tag) != 3 or not tag.isalnum():
            raise ValueError("A country tag is three letters or digits, like POL or GER.")
        if any(p.tag == tag for p in self.setup.players):
            raise ValueError(f"{tag} is already in the list.")
        if tag == self.setup.my_country:
            raise ValueError(f"{tag} is your own country; the AI plays a different one.")
        player = PlayerSetup(tag)
        self.setup.players.append(player)
        return player

    def remove_player(self, tag: str) -> None:
        self.setup.players = [p for p in self.setup.players if p.tag != tag.upper()]

    def player(self, tag: str) -> PlayerSetup:
        for p in self.setup.players:
            if p.tag == tag.upper():
                return p
        raise KeyError(tag)

    def set_provider(self, tag: str, choice_key: str) -> PlayerSetup:
        """Pick the model type for a country: its model name and cap go back to sensible defaults."""
        choice = setup_model.choice_for(choice_key)
        p = self.player(tag)
        p.provider = choice.key
        p.model = "" if choice.needs_url else choice.models[0]
        p.base_url = setup_model.DEFAULT_LOCAL_URL if choice.needs_url else ""
        p.max_usd = setup_model.DEFAULT_CAP_USD if choice.paid else None
        if not choice.paid:
            p.usd_per_m_input = p.usd_per_m_output = None
        return p

    def update_player(self, tag: str, **fields) -> PlayerSetup:
        p = self.player(tag)
        for key, value in fields.items():
            if key not in PlayerSetup.__dataclass_fields__ or key in ("tag", "provider"):
                raise KeyError(key)
            setattr(p, key, value)
        return p

    # --- keys ---------------------------------------------------------------

    def set_key(self, choice_key: str, value: str) -> None:
        """Store a key. An empty value changes nothing (the field is blank once a key is saved)."""
        if choice_key not in setup_model.BY_KEY or setup_model.BY_KEY[choice_key].key_env is None:
            raise KeyError(choice_key)
        if value and value.strip():
            self.setup.keys[choice_key] = value.strip()

    def remove_key(self, choice_key: str) -> None:
        self.setup.keys.pop(choice_key, None)

    def key_status(self, choice_key: str) -> str:
        """``saved``, ``environment`` (the variable is already set) or ``missing``. Never the key."""
        if self.setup.keys.get(choice_key):
            return "saved"
        choice = setup_model.choice_for(choice_key)
        env = self.environ if self.environ is not None else __import__("os").environ
        return "environment" if choice.key_env and env.get(choice.key_env) else "missing"

    # --- options ------------------------------------------------------------

    def set_options(self, **fields) -> None:
        for key, value in fields.items():
            if key not in ("launch_game", "game_dir", "telemetry_hours", "keep_running", "until",
                           "my_country"):
                raise KeyError(key)
            setattr(self.setup, key, value)
        self.install = setup_model.find_install(self.setup.game_dir or None, self.environ)
        self.countries = setup_model.load_countries(self.install, self._playset(), cached_only=True)

    def _playset(self):
        """The launcher's enabled mods for the install (playset_names), so the country list
        names a mod's countries as the mod does; None when it cannot be read."""
        try:
            from . import paths, playset_names

            user = next((d for d in paths.game_dirs() if (d / "dlc_load.json").is_file()), None)
            return playset_names.user_playset(self.install, user)
        except Exception:  # noqa: BLE001 - the base game's list stands
            return None

    # --- save / start / status ----------------------------------------------

    def problems(self) -> list[str]:
        return self.setup.problems(self.environ)

    def save(self) -> Path:
        return self.setup.save(self.path)

    def start(self) -> StartResult:
        problems = self.problems()
        if problems:
            return StartResult(False, problems)
        self.save()
        plan, pid = self.launcher(self.setup)
        self.launched = (plan.log_path, pid)
        return StartResult(True, [], pid, plan.log_path)

    def status(self) -> list[PlayerStatus]:
        rows = {p.tag: p for p in self.registry.players()}
        out = []
        for p in self.setup.players:
            row = rows.get(p.tag)
            out.append(PlayerStatus(p.tag, _words(row.status) if row else "not started"))
        return out

    def log_tail(self, lines: int = 8) -> list[str]:
        return setup_model.tail(self.launched[0], lines) if self.launched else []


def _words(status: str) -> str:
    return {"waiting": "waiting for the game to start", "running": "playing",
            "finished": "finished", "stopped": "stopped", "failed": "stopped with an error",
            "starting": "starting"}.get(status, status)


# --- the window ----------------------------------------------------------------------------

TELEMETRY_CHOICES = ("", "1", "2", "3", "4", "6", "8", "12", "24", "48", "72", "168")


class SetupWindow:                                              # pragma: no cover - needs a display
    """The window. With ``play`` (a play_model.Backend) it opens on the Play tab and the developer
    tabs are built only when asked for; without, it is the developer window."""

    def __init__(self, controller: SetupController | None, settings=None, play=None):
        import tkinter as tk
        from tkinter import ttk

        self.c = controller
        self.tk, self.ttk = tk, ttk
        self.root = tk.Tk()
        self.root.title("HOI4 vs AI")
        self.selected: str | None = None
        self._loading = False
        self.settings = settings
        self.developer = False
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True)
        self.play = None
        if play is not None:
            self.play = PlayPane(self, play)
            self.tabs.add(self.play.frame, text="Play")
            self.play.fit()
        else:
            self.root.geometry("1040x800")
            self.show_developer()

    def show_developer(self) -> None:
        """The native and paid-API tabs, built the first time they are asked for."""
        from .settings_gui import build_tabs
        from .settings_model import SettingsModel

        if self.developer:
            self.tabs.select(self.quick)
            return
        self.developer = True
        self.c = self.c or SetupController()
        self.settings = self.settings if self.settings is not None else SettingsModel()
        self.quick = self.ttk.Frame(self.tabs)
        self.tabs.add(self.quick, text="Native mode")
        self._build()
        self.advanced = build_tabs(self.tabs, self.settings)
        self._reload_players()
        self.tabs.select(self.quick)
        self.root.after(2000, self._tick)

    # layout ------------------------------------------------------------------

    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        outer = ttk.Frame(self.quick, padding=10)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Pick the countries an AI will play beside you, and what it uses to "
                              "think. Nothing starts until you press Start.",
                  wraplength=900).pack(anchor="w")

        top = ttk.Frame(outer)
        top.pack(fill="both", expand=True, pady=8)

        pick = ttk.LabelFrame(top, text="1. Choose countries", padding=6)
        pick.pack(side="left", fill="y")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self._fill_countries())
        ttk.Label(pick, text="Search by name or tag" if self.c.countries
                  else "Type a country tag (three letters, like POL)").pack(anchor="w")
        entry = ttk.Entry(pick, textvariable=self.search)
        entry.pack(fill="x")
        entry.bind("<Return>", lambda _e: self._add_typed())
        self.country_list = tk.Listbox(pick, width=30, height=12, exportselection=False)
        self.country_list.pack(fill="y", expand=True, pady=4)
        self.country_list.bind("<Double-Button-1>", lambda _e: self._add_selected())
        ttk.Button(pick, text="Add to the AI's countries", command=self._add_selected).pack(fill="x")
        ttk.Label(pick, text="Your own country (so the AI never takes it)").pack(anchor="w", pady=(8, 0))
        self.mine = tk.StringVar(value=self.c.setup.my_country)
        mine = ttk.Entry(pick, textvariable=self.mine, width=8)
        mine.pack(anchor="w")
        self.mine.trace_add("write", lambda *_: self.c.set_options(
            my_country=self.mine.get().strip().upper()))
        self._fill_countries()

        mid = ttk.LabelFrame(top, text="2. The AI's countries", padding=6)
        mid.pack(side="left", fill="both", expand=True, padx=8)
        self.players = tk.Listbox(mid, height=5, exportselection=False)
        self.players.pack(fill="x")
        self.players.bind("<<ListboxSelect>>", lambda _e: self._select())
        ttk.Button(mid, text="Remove selected", command=self._remove).pack(anchor="e", pady=2)

        self.detail = ttk.Frame(mid)
        self.detail.pack(fill="both", expand=True)
        labels = {c.label: c.key for c in setup_model.CHOICES}
        self.label_to_key = labels
        self.key_to_label = {v: k for k, v in labels.items()}
        self.v_model_kind = tk.StringVar()
        self.v_model = tk.StringVar()
        self.v_url = tk.StringVar()
        self.v_cap = tk.StringVar()
        self.v_price_in = tk.StringVar()
        self.v_price_out = tk.StringVar()
        d = self.detail
        ttk.Label(d, text="Thinks with").grid(row=0, column=0, sticky="w")
        self.kind_box = ttk.Combobox(d, textvariable=self.v_model_kind, state="readonly",
                                     values=list(labels), width=40)
        self.kind_box.grid(row=0, column=1, sticky="we", pady=2)
        self.kind_box.bind("<<ComboboxSelected>>", lambda _e: self._kind_changed())
        ttk.Label(d, text="Model").grid(row=1, column=0, sticky="w")
        self.model_box = ttk.Combobox(d, textvariable=self.v_model, width=40)
        self.model_box.grid(row=1, column=1, sticky="we", pady=2)
        self.url_label = ttk.Label(d, text="Address of your local model")
        self.url_entry = ttk.Entry(d, textvariable=self.v_url)
        self.url_label.grid(row=2, column=0, sticky="w")
        self.url_entry.grid(row=2, column=1, sticky="we", pady=2)
        self.cap_label = ttk.Label(d, text="Spend limit (US dollars)")
        self.cap_entry = ttk.Entry(d, textvariable=self.v_cap, width=10)
        self.cap_label.grid(row=3, column=0, sticky="w")
        self.cap_entry.grid(row=3, column=1, sticky="w", pady=2)
        self.price_label = ttk.Label(d, text="Price per million tokens, in / out ($)")
        price = ttk.Frame(d)
        ttk.Entry(price, textvariable=self.v_price_in, width=8).pack(side="left")
        ttk.Entry(price, textvariable=self.v_price_out, width=8).pack(side="left", padx=4)
        self.price_frame = price
        self.price_label.grid(row=4, column=0, sticky="w")
        price.grid(row=4, column=1, sticky="w", pady=2)
        ttk.Label(d, text="Starting instruction").grid(row=5, column=0, sticky="nw")
        self.instruction = tk.Text(d, height=4, width=48, wrap="word")
        self.instruction.grid(row=5, column=1, sticky="we", pady=2)
        ttk.Label(d, text='e.g. "go alt-history Germany and ally the UK" or "go communist"',
                  foreground="#666").grid(row=6, column=1, sticky="w")
        d.columnconfigure(1, weight=1)
        for var in (self.v_model, self.v_url, self.v_cap, self.v_price_in, self.v_price_out):
            var.trace_add("write", lambda *_: self._store())
        self.instruction.bind("<<Modified>>", lambda _e: self._instruction_edited())

        keys = ttk.LabelFrame(outer, text="3. Keys (only for the paid choices; never shown again once saved)",
                              padding=6)
        keys.pack(fill="x")
        self.key_vars: dict[str, tuple] = {}
        for col, key in enumerate(("anthropic", "openai", "google")):
            frame = ttk.Frame(keys)
            frame.grid(row=0, column=col, padx=6, sticky="w")
            ttk.Label(frame, text=setup_model.BY_KEY[key].label).pack(anchor="w")
            var = tk.StringVar()
            ttk.Entry(frame, textvariable=var, show="*", width=26).pack(side="left")
            state = ttk.Label(frame, width=14)
            state.pack(side="left", padx=4)
            ttk.Button(frame, text="Forget", width=7,
                       command=lambda k=key: (self.c.remove_key(k), self._key_states())).pack(side="left")
            self.key_vars[key] = (var, state)
        self._key_states()

        opts = ttk.LabelFrame(outer, text="4. Options", padding=6)
        opts.pack(fill="x", pady=6)
        s = self.c.setup
        self.v_launch = tk.BooleanVar(value=s.launch_game)
        self.v_keep = tk.BooleanVar(value=s.keep_running)
        self.v_tele = tk.StringVar(value="" if s.telemetry_hours is None else str(s.telemetry_hours))
        self.v_until = tk.StringVar(value=s.until)
        self.v_dir = tk.StringVar(value=s.game_dir or (str(self.c.install) if self.c.install else ""))
        ttk.Checkbutton(opts, text="Start the game for me in debug mode", variable=self.v_launch,
                        command=self._options).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(opts, text="Keep going when I restart the game", variable=self.v_keep,
                        command=self._options).grid(row=0, column=1, sticky="w", padx=12)
        ttk.Label(opts, text="Game reports every (hours)").grid(row=0, column=2, padx=(12, 2))
        ttk.Combobox(opts, textvariable=self.v_tele, values=TELEMETRY_CHOICES, width=5).grid(row=0, column=3)
        ttk.Label(opts, text="Stop at date").grid(row=1, column=0, sticky="e", pady=4)
        ttk.Entry(opts, textvariable=self.v_until, width=12).grid(row=1, column=1, sticky="w")
        ttk.Label(opts, text="Game folder").grid(row=1, column=2, sticky="e")
        ttk.Entry(opts, textvariable=self.v_dir, width=40).grid(row=1, column=3, columnspan=2, sticky="we")
        ttk.Button(opts, text="Browse...", command=self._browse).grid(row=1, column=5, padx=4)
        for var in (self.v_tele, self.v_until, self.v_dir):
            var.trace_add("write", lambda *_: self._options())

        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        ttk.Button(bar, text="Save", command=self._save).pack(side="left")
        ttk.Button(bar, text="Start", command=self._start).pack(side="left", padx=6)
        ttk.Button(bar, text="Open chat window", command=self._chat).pack(side="left")
        ttk.Button(bar, text="Close (runs keep going)", command=self.root.destroy).pack(side="right")
        self.message = ttk.Label(outer, wraplength=900, foreground="#a00")
        self.message.pack(anchor="w", pady=2)
        self.status = tk.Text(outer, height=7, state="disabled")
        self.status.pack(fill="x")

    # actions -----------------------------------------------------------------

    def _say(self, text: str, bad: bool = True) -> None:
        self.message.configure(text=text, foreground="#a00" if bad else "#060")

    def _fill_countries(self) -> None:
        self.country_list.delete(0, "end")
        for tag, name in self.c.search(self.search.get()):
            self.country_list.insert("end", f"{tag}  {name}" if name != tag else tag)

    def _add_typed(self) -> None:
        self._add(self.search.get())

    def _add_selected(self) -> None:
        picked = self.country_list.curselection()
        if picked:
            self._add(self.country_list.get(picked[0]).split()[0])
        elif self.search.get().strip():
            self._add(self.search.get())

    def _add(self, tag: str) -> None:
        try:
            self.c.add_player(tag)
        except ValueError as exc:
            self._say(str(exc))
            return
        self._say("")
        self._reload_players(select=tag.strip().upper())

    def _remove(self) -> None:
        if self.selected:
            self.c.remove_player(self.selected)
            self.selected = None
            self._reload_players()

    def _reload_players(self, select: str | None = None) -> None:
        self.players.delete(0, "end")
        for p in self.c.setup.players:
            name = self.c.name_of(p.tag)
            kind = self.key_to_label[p.provider].split(" (")[0]
            self.players.insert("end", f"{p.tag}  {name}  -  {kind}")
        tags = [p.tag for p in self.c.setup.players]
        if select in tags:
            self.players.selection_set(tags.index(select))
        elif tags and not self.selected:
            self.players.selection_set(0)
        self._select()

    def _select(self) -> None:
        picked = self.players.curselection()
        tags = [p.tag for p in self.c.setup.players]
        self.selected = tags[picked[0]] if picked and picked[0] < len(tags) else None
        self._loading = True
        try:
            if self.selected is None:
                for var in (self.v_model_kind, self.v_model, self.v_url, self.v_cap,
                            self.v_price_in, self.v_price_out):
                    var.set("")
                self.instruction.delete("1.0", "end")
                return
            p = self.c.player(self.selected)
            choice = setup_model.BY_KEY[p.provider]
            self.v_model_kind.set(self.key_to_label[p.provider])
            self.model_box.configure(values=list(choice.models))
            self.v_model.set(p.model)
            self.v_url.set(p.base_url)
            self.v_cap.set("" if p.max_usd is None else f"{p.max_usd:g}")
            self.v_price_in.set("" if p.usd_per_m_input is None else f"{p.usd_per_m_input:g}")
            self.v_price_out.set("" if p.usd_per_m_output is None else f"{p.usd_per_m_output:g}")
            self.instruction.delete("1.0", "end")
            self.instruction.insert("1.0", p.instruction)
            self.instruction.edit_modified(False)
            self._show_fields(choice)
        finally:
            self._loading = False

    def _show_fields(self, choice) -> None:
        def show(widgets, on):
            for w in widgets:
                w.grid() if on else w.grid_remove()
        show((self.url_label, self.url_entry), choice.needs_url)
        show((self.cap_label, self.cap_entry, self.price_label, self.price_frame), choice.paid)

    def _kind_changed(self) -> None:
        if not self.selected or self._loading:
            return
        self.c.set_provider(self.selected, self.label_to_key[self.v_model_kind.get()])
        self._reload_players(select=self.selected)

    def _num(self, text: str) -> float | None:
        try:
            return float(text) if text.strip() else None
        except ValueError:
            return None

    def _store(self) -> None:
        if self._loading or not self.selected:
            return
        self.c.update_player(self.selected, model=self.v_model.get(), base_url=self.v_url.get(),
                             max_usd=self._num(self.v_cap.get()),
                             usd_per_m_input=self._num(self.v_price_in.get()),
                             usd_per_m_output=self._num(self.v_price_out.get()))

    def _instruction_edited(self) -> None:
        if self.instruction.edit_modified() and self.selected and not self._loading:
            self.c.update_player(self.selected, instruction=self.instruction.get("1.0", "end").strip())
        self.instruction.edit_modified(False)

    def _options(self) -> None:
        hours = self.v_tele.get().strip()
        self.c.set_options(launch_game=self.v_launch.get(), keep_running=self.v_keep.get(),
                           telemetry_hours=int(hours) if hours.isdigit() else None,
                           until=self.v_until.get().strip(), game_dir=self.v_dir.get().strip())

    def _browse(self) -> None:
        from tkinter import filedialog

        chosen = filedialog.askdirectory(title="Hearts of Iron IV folder")
        if chosen:
            self.v_dir.set(chosen)

    def _take_keys(self) -> None:
        for key, (var, _state) in self.key_vars.items():
            if var.get().strip():
                self.c.set_key(key, var.get())
                var.set("")                       # a saved key is never shown again
        self._key_states()

    def _key_states(self) -> None:
        words = {"saved": "saved (hidden)", "environment": "found on this PC", "missing": "not set"}
        for key, (_var, state) in self.key_vars.items():
            state.configure(text=words[self.c.key_status(key)])

    def _save(self) -> None:
        self._take_keys()
        self._options()
        try:
            path = self.c.save()
        except OSError as exc:
            self._say(f"Could not save: {exc.strerror or exc}")
            return
        self._say(f"Saved to {path}", bad=False)

    def _start(self) -> None:
        self._take_keys()
        self._options()
        result = self.c.start()
        if not result.ok:
            self._say(" ".join(result.problems))
            return
        self._say("Started. You can close this window; the AI keeps playing.", bad=False)

    def _chat(self) -> None:
        from .chat_gui import ChatModel, ChatWindow, default_model

        model: ChatModel = default_model(background=True)
        ChatWindow(model, master=self.root)

    def _tick(self) -> None:
        lines = [f"{s.tag}: {s.text}" for s in self.c.status()]
        tail = self.c.log_tail()
        if tail:
            lines += ["", "Latest from the run:"] + tail
        self.status.configure(state="normal")
        self.status.delete("1.0", "end")
        self.status.insert("end", "\n".join(lines))
        self.status.configure(state="disabled")
        self.root.after(2000, self._tick)


# --- the Play tab ------------------------------------------------------------------------------

SAME = "Default"
#: what the window offers for --team-turns
TEAM_TURNS = ("3", "6", "12", "30")


class PlayPane:                                                 # pragma: no cover - needs a display
    """The widgets of the Play tab. Everything it decides is in play_model; everything slow (the
    checks, reading the mods' countries) runs off the window's thread and comes back through a
    queue, so the window keeps answering."""

    def __init__(self, window, backend):
        import tkinter as tk
        from tkinter import font, ttk

        self.window, self.backend, self.tk, self.ttk = window, backend, tk, ttk
        self.root = window.root
        self.base = backend.defaults()
        self.choices = backend.load()
        self.areas = play_model.areas()
        self.countries: list[tuple[str, str]] = []
        self.games = backend.earlier()
        self.run = backend.running()
        self.checks: list | None = None
        self.loading_countries = 0
        self.run_log = None
        self._inbox: queue.Queue = queue.Queue()
        self._filling = False
        self._instructions: dict = {}
        self._wrapped: list = []
        self.title_font = font.nametofont("TkDefaultFont").copy()
        self.title_font.configure(size=self.title_font.cget("size") + 5, weight="bold")

        self.frame = ttk.Frame(window.tabs)
        self.canvas = tk.Canvas(self.frame, highlightthickness=0, borderwidth=0)
        bar = ttk.Scrollbar(self.frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        # Play and what the session says stay at the bottom, in sight at any size and scaling
        self.dock = ttk.Frame(self.frame, padding=(14, 4, 14, 10))
        self.dock.pack(side="bottom", fill="x")
        self.dock.columnconfigure(0, weight=1)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.page = ttk.Frame(self.canvas, padding=14)
        self._page_id = self.canvas.create_window(0, 0, window=self.page, anchor="nw")
        self.page.bind("<Configure>", lambda _e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._resized)
        self.root.bind_all("<MouseWheel>", self._wheel)
        self._next_poll = None
        self.frame.bind("<Destroy>", lambda e: self._next_poll and e.widget is self.frame
                        and self.root.after_cancel(self._next_poll))
        self._build()
        self.refresh_countries()
        self.recheck()
        self._poll()

    # layout ------------------------------------------------------------------

    def _wrap(self, parent, **options):
        """A label whose lines follow the window's width."""
        label = self.ttk.Label(parent, justify="left", wraplength=600, **options)
        self._wrapped.append(label)
        return label

    def _resized(self, event) -> None:
        self.canvas.itemconfigure(self._page_id, width=event.width)
        for label in self._wrapped:
            label.configure(wraplength=max(event.width - 90, 200))

    def _wheel(self, event) -> None:
        if str(event.widget).startswith(str(self.page)) and event.widget.winfo_class() not in (
                "Listbox", "Text", "TCombobox"):
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _build(self) -> None:
        tk, ttk, page = self.tk, self.ttk, self.page
        page.columnconfigure(0, weight=1)
        ttk.Label(page, text="Play against an AI player", font=self.title_font).grid(sticky="w")
        self.check_box = ttk.Frame(page)
        self.check_box.grid(sticky="we", pady=(6, 6))
        self.check_box.columnconfigure(0, weight=1)

        self.earlier_row = ttk.Frame(page)
        self.earlier_row.grid(sticky="we", pady=(0, 6))
        self.earlier_row.columnconfigure(1, weight=1)
        ttk.Label(self.earlier_row, text="Continue a game").grid(row=0, column=0, padx=(0, 8))
        self.earlier_box = ttk.Combobox(self.earlier_row, state="readonly")
        self.earlier_box.grid(row=0, column=1, sticky="we")
        self.earlier_box.bind("<<ComboboxSelected>>", lambda _e: self._pick_earlier())

        pick = ttk.Frame(page)
        pick.grid(sticky="we")
        pick.columnconfigure((0, 1), weight=1, uniform="side")
        self.search, self.lists, self.chosen = {}, {}, {}
        for column, (side, title, mode) in enumerate((("me", "1. You play", "browse"),
                                                      ("ai", "2. The AI plays", "multiple"))):
            box = ttk.LabelFrame(pick, text=title, padding=6)
            box.grid(row=0, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (6, 0))
            box.columnconfigure(0, weight=1)
            var = tk.StringVar()
            var.trace_add("write", lambda *_: self._fill_lists())
            ttk.Label(box, text="Search by name").grid(row=0, column=0, sticky="w")
            ttk.Entry(box, textvariable=var, width=18).grid(row=1, column=0, columnspan=2, sticky="we")
            listbox = tk.Listbox(box, height=7, width=18, selectmode=mode, exportselection=False,
                                 activestyle="none")
            scroll = ttk.Scrollbar(box, orient="vertical", command=listbox.yview)
            listbox.configure(yscrollcommand=scroll.set)
            listbox.grid(row=2, column=0, sticky="nsew", pady=(4, 2))
            scroll.grid(row=2, column=1, sticky="ns", pady=(4, 2))
            listbox.bind("<<ListboxSelect>>", lambda _e, s=side: self._selected(s))
            chosen = ttk.Label(box, wraplength=260, justify="left")
            chosen.grid(row=3, column=0, columnspan=2, sticky="w")
            box.bind("<Configure>", lambda e, w=chosen: w.configure(wraplength=max(e.width - 20, 120)))
            self.search[side], self.lists[side], self.chosen[side] = var, listbox, chosen

        self.loading = self._wrap(page)
        self.loading.grid(sticky="w")

        self.again = ttk.Frame(page)
        self.again.grid(sticky="w", pady=(4, 0))
        self.v_new = tk.BooleanVar(value=False)
        self._wrap(self.again, text="A game with these countries is saved.").pack(anchor="w")
        ttk.Radiobutton(self.again, text="Continue it (choose Continue or Load in the game)",
                        variable=self.v_new, value=False).pack(anchor="w")
        ttk.Radiobutton(self.again, text="Start a new game (the old one is kept aside)",
                        variable=self.v_new, value=True).pack(anchor="w")

        dock = self.dock
        row = ttk.Frame(dock)
        row.grid(sticky="we", pady=(4, 4))
        style = ttk.Style(self.root)
        style.configure("Play.TButton", font=self.title_font, padding=(28, 6))
        self.play_button = ttk.Button(row, text="Play", style="Play.TButton", command=self.press_play)
        self.play_button.pack(side="left")
        self.cancel_button = ttk.Button(row, text="Cancel", command=self.press_cancel)
        toggles = ttk.Frame(row)
        toggles.pack(side="right", padx=(24, 0))
        self.more_button = ttk.Button(toggles, text="More options", command=self.toggle_more)
        self.more_button.pack(side="left")
        self.details_button = ttk.Button(toggles, text="Show details", command=self.toggle_details)
        self.details_button.pack(side="left", padx=8)

        self.status = self._wrap(dock)
        self.status.grid(sticky="w", pady=2)
        self.bar = ttk.Progressbar(dock, mode="indeterminate")
        self.bar.grid(sticky="we")
        self.bar.grid_remove()

        self.details = tk.Text(page, height=12, width=40, wrap="word", state="disabled")
        self.more = ttk.Frame(page)
        self._build_more()
        self._fill_earlier()
        self._after_choice()

    def _build_more(self) -> None:
        tk, ttk, more, c, base = self.tk, self.ttk, self.more, self.choices, self.base
        more.columnconfigure(0, weight=1)
        game = ttk.LabelFrame(more, text="The game", padding=8)
        game.grid(sticky="we", pady=(8, 0))
        game.columnconfigure(1, weight=1)
        self.v_start = tk.StringVar(value=c.start or base["start"])
        ttk.Label(game, text="Start date").grid(row=0, column=0, sticky="w", padx=(0, 10))
        dates = ttk.Frame(game)
        dates.grid(row=0, column=1, sticky="w")
        for year in play_model.STARTS:
            ttk.Radiobutton(dates, text=year, variable=self.v_start, value=year).pack(side="left",
                                                                                     padx=(0, 10))
        self.v_vanilla = tk.BooleanVar(value=c.vanilla)
        ttk.Label(game, text="Mods").grid(row=1, column=0, sticky="nw")
        mods = ttk.Frame(game)
        mods.grid(row=1, column=1, sticky="w")
        self.mods_radio = ttk.Radiobutton(mods, text="My playset", variable=self.v_vanilla, value=False,
                                          command=self.refresh_countries)
        self.mods_radio.pack(anchor="w")
        self.mods_names = self._wrap(mods, foreground="#555555")
        self.mods_names.pack(anchor="w", padx=(22, 0))
        ttk.Radiobutton(mods, text="No mods (vanilla and the AI's mod)", variable=self.v_vanilla,
                        value=True, command=self.refresh_countries).pack(anchor="w")
        self.v_load = tk.BooleanVar(value=c.load_last_save)
        ttk.Checkbutton(game, text="Load my last save by itself", variable=self.v_load).grid(
            row=2, column=1, sticky="w")

        ai = ttk.LabelFrame(more, text="The AI player", padding=8)
        ai.grid(sticky="we", pady=(8, 0))
        ai.columnconfigure(1, weight=1)
        rows = 0

        def combo(label, values, value, parent=ai):
            nonlocal rows
            var = tk.StringVar(value=value)
            ttk.Label(parent, text=label).grid(row=rows, column=0, sticky="w", padx=(0, 10), pady=1)
            ttk.Combobox(parent, textvariable=var, values=values, state="readonly", width=30).grid(
                row=rows, column=1, sticky="w", pady=1)
            rows += 1
            return var

        self.v_model = combo("Model for planning", play_model.MODELS, c.model or base["model"])
        self.v_chat = combo("Model for chat", play_model.MODELS, c.chat_model or base["chat_model"])
        self.v_roles = {role: combo(f"Model: {label.lower()}", (SAME, *play_model.MODELS),
                                    c.role_models.get(role, SAME))
                        for role, label in play_model.ROLE_JOBS}
        self.team_words = dict(play_model.TEAM)
        self.v_team = combo("Who plays an AI country", list(self.team_words.values()),
                            self.team_words[c.team])
        self.v_turns = combo("Team: specialists' turns a month", TEAM_TURNS,
                             str(c.team_turns or base["team_turns"]))
        self.talk_words = dict(play_model.TALK)
        self.v_talk = combo("How much it talks", list(self.talk_words.values()),
                            self.talk_words.get(c.talk or base["talk"], "Normal"))
        self.pause_words = dict(play_model.PAUSE)
        self.v_pause = combo("Pausing the game", list(self.pause_words.values()),
                             self.pause_words[c.pause or base["pause"]])
        self.v_direct = tk.BooleanVar(value=c.direct)
        self.v_debrief = tk.BooleanVar(value=c.debrief)
        self.v_spectate = tk.BooleanVar(value=c.spectate)
        self.v_ticks = tk.BooleanVar(value=c.uncertain_ticks)
        for text, var in (("Let it give orders directly (the command DLL)", self.v_direct),
                          ("Tell me afterwards what it was doing", self.v_debrief),
                          ("Show me what AI countries say to each other", self.v_spectate),
                          ("Show AI countries' answers as uncertain in the diplomacy window",
                           self.v_ticks)):
            ttk.Checkbutton(ai, text=text, variable=var).grid(row=rows, column=0, columnspan=2,
                                                              sticky="w")
            rows += 1

        self._build_delegate(more)

        self.tell_box = ttk.LabelFrame(more, text="Instructions for the AI (optional)", padding=8)
        self.tell_box.grid(sticky="we", pady=(8, 0))
        self.tell_box.columnconfigure(1, weight=1)

        areas = ttk.LabelFrame(more, text="What the AI player handles", padding=8)
        areas.grid(sticky="we", pady=(8, 0))
        areas.columnconfigure(1, weight=1)
        rows = 0
        self.v_levels = {}
        for domain, title, levels in self.areas:
            now = c.levels.get(domain) or base["levels"][domain]
            now = now if now in levels else base["levels"][domain]
            self.v_levels[domain] = combo(title, [play_model.LEVELS[lv] for lv in levels],
                                          play_model.LEVELS[now], parent=areas)
        ttk.Button(areas, text="Back to the defaults", command=self.reset_levels).grid(
            row=rows, column=1, sticky="w", pady=(6, 0))
        ttk.Button(more, text="Developer settings", command=self.window.show_developer).grid(
            sticky="w", pady=(8, 0))

    def _build_delegate(self, more) -> None:
        """Parts of the person's own country for a model. One that cannot be handed over is there
        too, greyed out, with the reason."""
        tk, ttk = self.tk, self.ttk
        box = ttk.LabelFrame(more, text="Let an AI run part of your country", padding=8)
        box.grid(sticky="we", pady=(8, 0))
        box.columnconfigure(1, weight=1)
        self._wrap(box, text="You keep the rest and can take any part back while you play: write "
                             "\"take back air\" in the chat.").grid(columnspan=2, sticky="w")
        self.v_own = tk.StringVar()
        ttk.Label(box, text="Your country").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(4, 4))
        own = ttk.Combobox(box, textvariable=self.v_own, values=play_model.OWN[:2], state="readonly",
                           width=30)
        own.grid(row=1, column=1, sticky="w", pady=(4, 4))
        own.bind("<<ComboboxSelected>>", lambda _e: self.pick_own())
        self.v_delegate, self.delegate_rows = {}, {}
        for row, area in enumerate(self.backend.delegable(bool(self.v_direct.get())), 2):
            var = tk.BooleanVar(value=area.ok and area.name in self.choices.delegate)
            tick = ttk.Checkbutton(box, text=area.title, variable=var, command=self.show_own)
            tick.grid(row=row, column=0, sticky="nw", padx=(0, 10))
            why = ttk.Label(box, foreground="#555555", justify="left", wraplength=360)
            why.grid(row=row, column=1, sticky="w")
            self.v_delegate[area.name], self.delegate_rows[area.name] = var, (tick, why)
        box.bind("<Configure>", lambda e: [w.configure(wraplength=max(
            e.width - max(t.winfo_reqwidth() for t, _w in self.delegate_rows.values()) - 50, 160))
            for _t, w in self.delegate_rows.values()])
        self.v_direct.trace_add("write", lambda *_: self.show_delegable())
        self.show_delegable()

    def pick_own(self) -> None:
        """"I do everything" or "Standard helpers": the ticks follow, and can still be changed."""
        rows = self.backend.delegable(bool(self.v_direct.get()))
        on = play_model.standard_helpers(rows) if self.v_own.get() == play_model.OWN_HELPERS else []
        for name, var in self.v_delegate.items():
            var.set(name in on)
        self.show_own()

    def show_own(self) -> None:
        rows = self.backend.delegable(bool(self.v_direct.get()))
        self.v_own.set(play_model.own_words([a for a, v in self.v_delegate.items() if v.get()], rows))

    def show_delegable(self) -> None:
        for area in self.backend.delegable(bool(self.v_direct.get())):
            tick, why = self.delegate_rows[area.name]
            tick.state(["!disabled"] if area.ok else ["disabled"])
            if not area.ok:
                self.v_delegate[area.name].set(False)
            words = area.words().split(": ", 1)
            why.configure(text=words[1][:1].upper() + words[1][1:] if len(words) > 1 else "")
        self.show_own()

    def fit(self) -> None:
        """A first size that holds the page without scrolling where the screen allows."""
        self.root.update_idletasks()
        width = max(self.page.winfo_reqwidth() + 40, int(self.root.winfo_fpixels("7.5i")))
        # room for the checks' lines, which arrive after the window is up
        height = self.page.winfo_reqheight() + self.dock.winfo_reqheight() + int(
            self.root.winfo_fpixels("1.3i"))
        self.root.geometry(f"{min(width, int(self.root.winfo_screenwidth() * 0.9))}x"
                           f"{min(height, int(self.root.winfo_screenheight() * 0.86))}")

    def _scroll_to(self, widget) -> None:
        """What was just opened, brought into sight (it opens below the fold)."""
        self.root.update_idletasks()
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self.canvas.yview_moveto(max(widget.winfo_y() - 40, 0) / max(self.page.winfo_height(), 1))

    def toggle_more(self) -> None:
        if self.more.winfo_manager():
            self.more.grid_remove()
            self.more_button.configure(text="More options")
        else:
            self.more.grid(row=50, column=0, sticky="we")
            self.more_button.configure(text="Fewer options")
            self._scroll_to(self.more)

    def toggle_details(self) -> None:
        if self.details.winfo_manager():
            self.details.grid_remove()
            self.details_button.configure(text="Show details")
        else:
            self.details.grid(row=49, column=0, sticky="we", pady=(6, 0))
            self.details_button.configure(text="Hide details")
            self._scroll_to(self.details)
            if self.run or self.run_log:
                self._write_details(self.run or self.run_log)

    # work off the window's thread ---------------------------------------------

    def _background(self, work, done) -> None:
        def go():
            try:
                value, error = work(), None
            except Exception as exc:  # noqa: BLE001 - said in the window
                value, error = None, exc
            self._inbox.put(lambda: done(value, error))

        threading.Thread(target=go, daemon=True).start()

    def _poll(self) -> None:
        while True:
            try:
                self._inbox.get_nowait()()
            except queue.Empty:
                break
        self._show_run()
        self._next_poll = self.root.after(500, self._poll)

    def busy(self) -> bool:
        return self.loading_countries > 0 or self.checks is None

    def recheck(self) -> None:
        self.checks = None
        self._show_checks()
        game = self.choices.game_dir

        def done(value, error):
            if error is not None:
                from .prereqs import WARN, Check

                value = [Check("check", WARN, f"This PC could not be checked: {error}")]
            self.checks = value
            self._show_checks()

        self._background(lambda: self.backend.checks(self.backend.game_dir(game)), done)

    def _show_checks(self) -> None:
        ttk = self.ttk
        for child in self.check_box.winfo_children():
            child.destroy()
        self._wrapped = [w for w in self._wrapped if w.winfo_exists()]
        if self.checks is None:
            ttk.Label(self.check_box, text="Checking this PC...").grid(sticky="w")
        else:
            found = [c for c in self.checks if c.level != "ok"]
            for c in found:
                colour = "#a00000" if c.level == "problem" else "#7a5200"
                text = c.text + (f"\nFix: {c.fix}" if c.fix else "")
                self._wrap(self.check_box, text=text, foreground=colour).grid(sticky="w", pady=2)
            if not found:
                ttk.Label(self.check_box, text="This PC is ready.", foreground="#006000").grid(sticky="w")
            else:
                buttons = ttk.Frame(self.check_box)
                buttons.grid(sticky="w")
                ttk.Button(buttons, text="Check again", command=self.recheck).pack(side="left")
                if any(c.key == "game" and c.level == "problem" for c in found):
                    ttk.Button(buttons, text="Choose the game folder", command=self._browse).pack(
                        side="left", padx=8)
        width = self.canvas.winfo_width()
        if width > 1:
            for label in self._wrapped:
                if label.winfo_exists():
                    label.configure(wraplength=max(width - 90, 200))
        self._after_choice()

    def _browse(self) -> None:
        from tkinter import filedialog

        chosen = filedialog.askdirectory(title="The Hearts of Iron IV folder (with hoi4.exe)")
        if chosen:
            self.choices.game_dir = chosen
            self.recheck()
            self.refresh_countries()

    def refresh_countries(self) -> None:
        """The countries for the chosen mods: what is known at once, then read in full."""
        vanilla = bool(self.v_vanilla.get()) if hasattr(self, "v_vanilla") else self.choices.vanilla
        game = self.choices.game_dir
        self.loading_countries += 1
        turn = self.loading_countries_turn = getattr(self, "loading_countries_turn", 0) + 1
        self.loading.configure(text="Reading the countries of your mods. The first time can take "
                                    "a few minutes.")
        self.loading.grid()

        def quick():
            where = self.backend.game_dir(game)
            names = self.backend.mods(where)
            known = self.backend.countries(where, vanilla, cached_only=True)
            self._inbox.put(lambda: show(known, names, turn))
            return self.backend.countries(where, vanilla)

        def show(countries, names, for_turn):
            if for_turn == self.loading_countries_turn:
                self.countries = countries
                self.mods_names.configure(text=names)
                self.mods_radio.configure(text="My playset" if names else "My playset (no mods on)")
                self._fill_lists()
                self._fill_earlier()

        def done(value, error):
            self.loading_countries -= 1
            if turn != self.loading_countries_turn:
                return
            self.loading.grid_remove()
            if error is not None:
                self.loading.configure(text=f"The countries could not be read: {error}")
                self.loading.grid()
            else:
                show(value, self.mods_names.cget("text"), turn)
            self._after_choice()

        self._background(quick, done)

    # choices -----------------------------------------------------------------

    def name_of(self, tag: str) -> str:
        return dict(self.countries).get(tag) or tag

    def _fill_lists(self) -> None:
        self._filling = True
        try:
            for side, listbox in self.lists.items():
                hits = setup_model.filter_countries(self.countries, self.search[side].get(), limit=2000)
                hits = sorted(hits, key=lambda kv: kv[0] == kv[1])      # unnamed tags last
                listbox.delete(0, "end")
                picked = [self.choices.me] if side == "me" else self.choices.ais
                for index, (tag, name) in enumerate(hits):
                    listbox.insert("end", f"{name} ({tag})" if name != tag else tag)
                    if tag in picked:
                        listbox.selection_set(index)
                        listbox.see(index)
                listbox.shown = [tag for tag, _ in hits]
        finally:
            self._filling = False
        self._after_choice()

    def _selected(self, side: str) -> None:
        if self._filling:
            return
        listbox = self.lists[side]
        shown = getattr(listbox, "shown", [])
        now = [shown[i] for i in listbox.curselection()]
        if side == "me":
            self.choices.me = now[0] if now else ""
        else:
            # countries chosen earlier and hidden by the search stay chosen
            self.choices.ais = [t for t in self.choices.ais if t not in shown or t in now] + [
                t for t in now if t not in self.choices.ais]
        self._after_choice()

    def _after_choice(self) -> None:
        if not hasattr(self, "play_button"):
            return
        c = self.choices
        self.chosen["me"].configure(text=self.name_of(c.me) if c.me else "Nothing chosen yet")
        self.chosen["ai"].configure(text=", ".join(map(self.name_of, c.ais)) if c.ais
                                    else "Nothing chosen yet (click one or more)")
        if play_model.same_matchup(self.games, c.me, c.ais):
            self.again.grid()
        else:
            self.again.grid_remove()
            self.v_new.set(False)
        self._fill_tell()
        blocked = any(x.level == "problem" for x in self.checks or [])
        ready = not (self.run and self.run.alive()) and self.checks is not None and not blocked
        self.play_button.state(["!disabled"] if ready and not c.problems() else ["disabled"])
        if not (self.run and self.run.alive()) and self.run is None:
            self.status.configure(text=" ".join(c.problems()) if c.problems() else "Ready. Press Play.")

    def _fill_tell(self) -> None:
        if not hasattr(self, "tell_box"):
            return
        ais = list(self.choices.ais)
        shown = [(tag, self.name_of(tag)) for tag in ais]
        if shown == getattr(self, "_told", None):
            return
        self._told = shown
        for tag, var in self._instructions.items():
            self.choices.tell[tag] = var.get()
        for child in self.tell_box.winfo_children():
            child.destroy()
        self._instructions = {}
        if not ais:
            self.ttk.Label(self.tell_box, text="Choose the AI's countries first.").grid(sticky="w")
        for row, tag in enumerate(ais):
            var = self.tk.StringVar(value=self.choices.tell.get(tag, ""))
            self.ttk.Label(self.tell_box, text=self.name_of(tag)).grid(row=row, column=0, sticky="w",
                                                                      padx=(0, 8))
            self.ttk.Entry(self.tell_box, textvariable=var, width=30).grid(row=row, column=1,
                                                                           sticky="we", pady=1)
            self._instructions[tag] = var

    def _fill_earlier(self) -> None:
        if not self.games:
            self.earlier_row.grid_remove()
            return
        import time

        self.earlier_box.configure(values=[
            f"{self.name_of(g.me)} against {', '.join(map(self.name_of, g.ais))}  "
            f"({time.strftime('%d %b %H:%M', time.localtime(g.when))})" for g in self.games])
        self.earlier_box.set("Choose an earlier game")

    def _pick_earlier(self) -> None:
        game = self.games[self.earlier_box.current()]
        self.choices.me, self.choices.ais = game.me, list(game.ais)
        self.v_new.set(False)
        self.v_start.set("")                        # the saved plans know their bookmark
        self.search["me"].set("")
        self.search["ai"].set("")
        self._fill_lists()

    def reset_levels(self) -> None:
        for domain, var in self.v_levels.items():
            var.set(play_model.LEVELS[self.base["levels"][domain]])

    def collect(self) -> play_model.Choices:
        """The window as a Choices (``new`` and all)."""
        words = {v: k for k, v in play_model.LEVELS.items()}
        talk = {v: k for k, v in self.talk_words.items()}
        pause = {v: k for k, v in self.pause_words.items()}
        tell = dict(self.choices.tell)
        tell.update({tag: var.get() for tag, var in self._instructions.items()})
        saved = play_model.same_matchup(self.games, self.choices.me, self.choices.ais)
        start = self.v_start.get()
        if saved and not self.v_new.get():
            start = ""                              # a continued game keeps its bookmark
        elif start == self.base["start"] and not saved:
            start = ""

        def changed(value, key):
            return "" if value == self.base[key] else value

        turns = int(self.v_turns.get())
        return replace(
            self.choices, team=self.v_team.get() == self.team_words[True],
            delegate=[a for a, v in self.v_delegate.items() if v.get()],
            team_turns=0 if turns == self.base["team_turns"] else turns,
            start=start, new=bool(self.v_new.get()), vanilla=bool(self.v_vanilla.get()),
            model=changed(self.v_model.get(), "model"),
            chat_model=changed(self.v_chat.get(), "chat_model"),
            role_models={r: v.get() for r, v in self.v_roles.items() if v.get() != SAME},
            levels={d: words[v.get()] for d, v in self.v_levels.items()
                    if words[v.get()] != self.base["levels"][d]},
            talk=changed(talk[self.v_talk.get()], "talk"),
            pause=changed(pause[self.v_pause.get()], "pause"), tell=tell,
            direct=bool(self.v_direct.get()), debrief=bool(self.v_debrief.get()),
            spectate=bool(self.v_spectate.get()), uncertain_ticks=bool(self.v_ticks.get()),
            load_last_save=bool(self.v_load.get()))

    # running -----------------------------------------------------------------

    def press_play(self) -> None:
        choices = self.collect()
        problems = choices.problems()
        if problems:
            self.status.configure(text=" ".join(problems))
            return
        try:
            self.backend.save(choices)
            self.run = self.backend.start(play_model.argv(choices, self.base))
        except Exception as exc:  # noqa: BLE001 - said in the window
            self.status.configure(text=f"It could not start: {exc}")
            return
        self.play_button.state(["disabled"])
        self._show_run()

    def press_cancel(self) -> None:
        run = self.run
        if run is None or self.backend.game_running():
            self.status.configure(text="Quit the game to end the session.")
            return
        self.cancel_button.state(["disabled"])
        self.status.configure(text="Stopping and putting your settings back...")
        self.run = None

        def done(value, error):
            self.cancel_button.state(["!disabled"])
            self._after_choice()
            self.status.configure(text=value if error is None else f"Could not stop: {error}")

        self._background(run.cancel, done)
        self.bar.stop()
        self.bar.grid_remove()
        self.cancel_button.pack_forget()

    def _show_run(self) -> None:
        run = self.run
        if run is None:
            return
        got = run.progress()
        over = got.stage in ("done", "failed") and not run.alive()
        self.status.configure(text=got.text + ("" if over or got.stage == "playing" else
                                               " You can close this window; it goes on."))
        if over:
            self.bar.stop()
            self.bar.grid_remove()
            self.cancel_button.pack_forget()
            self.games = self.backend.earlier()
            self._fill_earlier()
            if self.games:
                self.earlier_row.grid()
            self.run = None
            text = self.status.cget("text")
            self._after_choice()
            self.status.configure(text=text)
            self.run_log = run
        else:
            self.run_log = run
            self.play_button.state(["disabled"])
            if got.stage == "playing":
                self.bar.stop()
                self.bar.grid_remove()
                self.cancel_button.pack_forget()
            else:
                if not self.bar.winfo_manager():
                    self.bar.grid()
                    self.bar.start(12)
                if not self.cancel_button.winfo_manager():
                    self.cancel_button.pack(side="left", padx=10)
        if self.details.winfo_manager():
            self._write_details(run)

    def _write_details(self, run) -> None:
        text = run.text(20_000)
        if getattr(self, "_shown_log", None) == text:
            return
        self._shown_log = text
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("end", text)
        self.details.see("end")
        self.details.configure(state="disabled")


def sharp_text() -> None:                                       # pragma: no cover - Windows
    """Tell Windows the window draws itself at the screen's own scaling (100 to 200 percent), so
    it is not stretched into a blur. Before the first window."""
    import sys

    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def run() -> int:                                               # pragma: no cover - needs a display
    import tkinter

    sharp_text()
    try:
        window = SetupWindow(None, play=play_model.Backend())
    except tkinter.TclError as exc:
        print(f"setup: no display to open a window on ({exc}). "
              "Use `hoi4-harness play-ai` in a terminal.")
        return 1
    except Exception as exc:
        # started from the desktop shortcut there is no console: say it in a box
        _say_in_a_box(f"HOI4 vs AI could not open: {type(exc).__name__}: {exc}\n\n"
                      "Run Install.cmd again, or `hoi4-harness check` to see why.")
        raise
    window.root.mainloop()
    return 0


def _say_in_a_box(text: str) -> None:                           # pragma: no cover - needs a display
    try:
        from tkinter import messagebox

        messagebox.showerror("HOI4 vs AI", text)
    except Exception:  # noqa: BLE001 - nothing to show it on: the caller raises
        pass
