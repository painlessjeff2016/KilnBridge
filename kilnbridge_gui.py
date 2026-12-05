"""Optional desktop dialogs; no Tk dependency until a dialog is opened."""
SLOTS = (1, 2, 3, 4)


def validate_mapping(filaments, slots, present, mapping, extended=False):
    if present is None or set(mapping) != set(filaments):
        raise ValueError("All tools and loaded lanes must be verified")
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Each tool must use a distinct lane")
    result = {}
    for tool, lane in mapping.items():
        kind, color = filaments[tool]
        have_kind, have_color = slots.get(lane, ("", None))
        if lane not in SLOTS or lane not in present:
            raise ValueError(f"Lane {lane} is not loaded")
        if not kind or kind.strip().upper() != have_kind.strip().upper():
            raise ValueError(f"T{tool}: lane {lane} material does not match")
        if color is None or have_color is None:
            raise ValueError("Unknown filament colour")
        if extended and color != have_color:
            raise ValueError("Extended tools require exact colours")
        result[tool] = (lane, 0, 0.0 if color == have_color else 255.0)
    return result


def validate_initial(lines, slots, present, initial):
    import kilnbridge as k
    plan = k.manual_swap_plan(lines, initial)
    if set(initial) != set(SLOTS) or any(t is None for t in initial.values()):
        raise ValueError("Four verified initial spools are required")
    filaments = {t: (kind, k.parse_color(color))
                 for t, (kind, color) in plan["filaments"].items()}
    picks = validate_mapping({t: filaments[t] for t in initial.values()},
                             slots, present,
                             {t: s for s, t in initial.items()}, True)
    return picks


def _root():
    try:
        import tkinter as tk
        from tkinter import ttk, messagebox
        root = tk.Tk()
    except Exception as exc:
        raise ValueError("Cannot open KilnBridge GUI; install python3-tk and use a desktop session: " + str(exc)) from exc
    root.title("KilnBridge — filament assignment")
    return root, tk, ttk, messagebox


def _describe(pair):
    kind, color = pair
    return (kind or "?") + " " + ("#%02X%02X%02X" % color if color is not None else "?")


def _choose(title, rows, validator, warning):
    root, tk, ttk, msg = _root()
    root.title(title)
    frame = ttk.Frame(root, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text=warning, wraplength=620).pack(anchor="w", pady=(0, 12))
    fields = {}
    for key, label, choices, default in rows:
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text=label, width=28).pack(side="left")
        labels = {f"{i} — {text}": i for i, text in choices}
        var = tk.StringVar(value=next((x for x,v in labels.items() if v == default), ""))
        ttk.Combobox(row, textvariable=var, values=list(labels), state="readonly",
                     width=36).pack(side="right", fill="x", expand=True)
        fields[key] = (var, labels)
    result = []
    def accept():
        try:
            values = {key: labels[var.get()] for key, (var, labels) in fields.items()}
            validator(values)
        except (ValueError, KeyError) as exc:
            msg.showerror("Invalid assignment", str(exc) or "Select every lane", parent=root)
            return
        result.append(values)
        root.destroy()
    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", pady=(14,0))
    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="Continue", command=accept).pack(side="right", padx=8)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    if not result:
        raise ValueError("Filament assignment cancelled; G-code unchanged")
    return result[0]


def select_mapping(filaments, slots, present, extended=False):
    if present is None:
        raise ValueError("Loaded lanes cannot be verified")
    rows = []
    for tool, want in filaments.items():
        choices = [(s, _describe(slots.get(s, ("", None)))) for s in SLOTS if s in present]
        exact = [s for s, _ in choices if slots.get(s) == want]
        default = tool+1 if tool+1 in exact else (exact[0] if exact else None)
        rows.append((tool, f"T{tool} — {_describe(want)}", choices, default))
    return _choose("KilnBridge — assign tools", rows,
                   lambda m: validate_mapping(filaments, slots, present, m, extended),
                   "Choose a distinct loaded lane for each tool. Ordinary tools may intentionally use different colours, but materials must match. Extended tools require exact colours.")


def select_initial(lines, slots, present):
    import kilnbridge as k
    plan = k.manual_swap_plan(lines)
    filaments = {t: (kind, k.parse_color(color))
                 for t, (kind, color) in plan["filaments"].items()}
    rows = []
    for s in SLOTS:
        choices = [(t, _describe(f)) for t,f in filaments.items()]
        exact = [t for t,f in filaments.items() if slots.get(s) == f]
        rows.append((s, f"Lane {s} — {_describe(slots.get(s, ('', None)))}",
                     choices, exact[0] if len(exact) == 1 else None))
    return _choose("KilnBridge — initial spools", rows,
                   lambda m: validate_initial(lines, slots, present, m),
                   "Experimental manual swaps. All four initial spools must already be loaded and match exactly. If necessary, cancel, load and register the correct spools, then export again.")


def confirm_plan(plan_text):
    root, tk, ttk, msg = _root()
    root.title("KilnBridge — confirm manual swaps")
    frame = ttk.Frame(root, padding=15)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Experimental: supervise every exchange. Never replace the active lane. Update Spoolman and confirm at each pause.", wraplength=700).pack(anchor="w")
    area = ttk.Frame(frame)
    area.pack(fill="both", expand=True, pady=10)
    text = tk.Text(area, width=90, height=22, wrap="word")
    scroll = ttk.Scrollbar(area, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    text.insert("1.0", plan_text)
    text.configure(state="disabled")
    accepted = []
    def accept():
        accepted.append(True)
        root.destroy()
    ttk.Button(frame, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(frame, text="Confirm schedule", command=accept).pack(side="right", padx=8)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    if not accepted:
        raise ValueError("Manual swap schedule cancelled; G-code unchanged")
