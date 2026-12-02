# List Layout

```{image} _static/list_layout_main_view.png
:alt: Linux Show Player - List Layout
:align: center
```

<br>
The List Layout, organize the cues in a (single) list, and provide a sidebar
to monitor and control running cues.

## How to use

### Live and Selection mode

List Layout can operate in two modes, "live" (the default), and "selection".

* In live mode only one cue will be highlighted, this is referred as "current cue". 
The list will scroll to keep the cue visible and centered.<br>
* Enabling selection mode allow to select multiple cues using the standard `[CTRL]` and `[SHIFT]` modifiers, 
the "current cue" will be the last selected.

Selection mode can be toggled via `Layout > Selection` or `[CTRL+SHIFT+E]`.

### Current cue

The current cue is highlighted by the left arrow icon and a different color:

```{image} _static/list_layout_current_cue.png
:alt: Linux Show Player - Current cue
:align: center
```

It can be played by using the `GO` button or `[Space]` (can be changed in the layout options).

To change the current cue, directional keys `⬆️` `⬇️` can be used to go up and down into the list,
alternatively you can click on the cue to make it the current one.

### Cues Editing

Cue properties are edited in the [inspector](editing_cues.md), the
panel docked below the cue layout. Selecting a cue binds the
inspector to it; toggle the panel with `View > Show Inspector` or
``[F4]``.

Cues can be selected/deselected with `Right-Click > Select`, `CTRL+Space` or
`CTRL+Click`

### Cue Groups

Group cues and their children are displayed as a tree hierarchy. Groups show an expand/collapse
arrow that hides or reveals child cues. See [Group Cue](cues/action_cues.md#group-cue) for
details on creating groups and their playback modes.

* **Collapse/expand:** Click the arrow on a group row
* **Collapse all:** `Layout > Collapse all groups` or ``[CTRL+SHIFT+[]``
* **Expand all:** `Layout > Expand all groups` or ``[CTRL+SHIFT+]]``
* **Auto-expand on play:** Groups automatically expand when they start playing (configurable)
* Collapse state is saved with the session

A coloured outline is drawn around each group's children to make the
group boundary visible at a glance:

* **Green** — Parallel group
* **Orange** — Playlist group

### Move and Copy Cues

* **Move:** cues can be moved with a simple `Drag&Drop`
* **Copy:** cues can be copied using `CTRL+Drag&Drop`

## Top Panel

* **Top left:** we can find the `GO` button, this will execute the current cue and move forward;
* **Top center:** name and description of the current cue are displayed here;
* **Top right:** a set of buttons that allow to stop, pause, restart, interrupt and fade all the cues.

## Left Panel

All the cues are shown here in a list-like view, the following column are shown:

* The cue icon, color coded to indicate the current state<br>
    ![stopped](_static/icons/led-off.svg){.align-middle} Stopped<br>
    ![running](_static/icons/led-running.svg){.align-middle} Running<br>
    ![paused](_static/icons/led-pause.svg){.align-middle} Paused<br>
    ![error](_static/icons/led-error.svg){.align-middle} Error<br>
* **#:** The cue index
* **Cue:** The cue name
* **Pre wait:** Pre wait indicator
* **Action:** Cue time indicator
* **Post wait:** Post wait indicator
* The last column show an icon for the "next-action" (what should be done after "post wait")<br>
    ![running](_static/icons/cue-select-next.svg){.align-middle} Select next<br>
    ![paused](_static/icons/cue-trigger-next.svg){.align-middle} Trigger next<br>

Columns can be reorder via `Drag&Drop`, or toggled via `Right-Click` on the header, some columns cannot be hidden. You must save the show to persist this changes.

### Right Panel

Running cues are shown here:

```{image} _static/list_layout_right_panel.png
:alt: Linux Show Player - Right panel
```

A set of buttons is provided to stop, pause/restart, interrupt and fade each cue,
when the action is supported.<br>
A seek-bar, showing the audio waveform, allow to change the current playing position.

A **left-edge colour stripe** mirrors the cue's chosen colour (set on
the Appearance section of the inspector), making it easy to spot
which cue is playing at a glance.

A **volume indicator** can be displayed next to each running cue,
showing its current level in dB. Toggle it from
`Layout > Show volume indicators` (per show), or set the default for
new sessions in the layout preferences.

### Hibernating cues

Cues paused via Fade & Stop's *Hibernate* action stay in the right
panel as a compact, dimmed widget — visually distinct from a normal
paused cue. This makes hibernated cues easy to find when it's time to
resume them with Fade & Resume. See [Fade & Stop](cues/action_cues.md#fade--stop)
for details.

### Disabled cues

Cues with their *Enabled* checkbox unticked render dimmed in the cue
list. They are skipped by `GO`, by *next-action* / *trigger-after*
chains, by standby advance, and by group playback. See
[Enabled](cues/index.md#enabled) for the full behaviour.

## Layout Options

In the application settings (`File > Preferences`) various options are provided:

### Default behaviours

This can be changed per-show via the `Layout` menu.

* **Show dB-Meters:** show/hide the db-meters for running cues (right panel)
* **Show volume indicators:** show/hide the live dB level next to running cues (right panel)
* **Show accurate time:** show/hide tens of seconds for running cues (right panel)
* **Show seek-bars:** show/hide seek bars for running cues (right panel)
* **Auto-select next cue:** if enabled the next cue will be selected automatically
* **Enable selection mode:** if enabled "selection" mode will be active by default
* **Auto-expand groups on play:** if enabled, group cues automatically expand when they start playing

### Behaviours

* **Use waveform seek-bars:** if disabled a "plain" progress bar will be displayed instead of the audio waveform
* **Go key disabled while playing:** if enabled the `GO` keyboard shortcut will be ignored when some cue is playing
* **Go Key:** define up to 4 key-combinations that can be used to execute the current cue,
  to do so, double-click the edit-area, then enter your keys combinations
* **Go Action:** the action `GO` will trigger on the current cue

### Use fade

When disabled, the corresponding buttons on the top right panel will not execute a fades.


```{image}  _static/list_layout_settings.png
:alt: Linux Show Player - List Layout settings
:align: center
```