# simple-claude-tabs

Bookmark tabs at the edge of your screen, one for each open [Claude Code](https://code.claude.com) session. See which one is thinking, which one has finished and which one needs you, and click to jump to it.

![Demo: tabs change color as sessions finish or need input, then get clicked, linked, renamed and moved](demo.gif)

## Colors

| Color | Meaning |
|---|---|
| Purple | Thinking |
| Pale yellow | Finished, and you haven't looked yet. Turns grey once you focus that terminal. |
| Rust | Waiting for you: a permission or a question |
| Grey | Idle, nothing new |

The tab for the terminal you're in sticks out a little. Small loops join sessions that belong together. Sessions in the same folder, or in a folder inside it, are joined automatically.

## Using it

- **Click** a tab to bring its terminal forward, including the right tab inside a terminal window.
- **Double-click** to rename it. An empty name brings back the automatic one.
- **Drag a tab onto another** to link them. If they're already linked, this unlinks the one you dragged.
- **Drag the dotted handle** on top to move the strip up or down. Scrolling over the tabs also works.
- **Click the ×** on the handle to close the strip. Your sessions keep running.
- **Hover** for the session's full name, folder and time in its current state.
- **Right-click** to rename, unlink, switch screen edges or close.

## Install

Needs Linux with X11 and Python 3. On Debian or Ubuntu:

```sh
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0
git clone https://github.com/xiaziyna/simple-claude-tabs
/usr/bin/python3 simple-claude-tabs/claude_tabs.py
```

To start it when you log in, run this from the folder that contains `simple-claude-tabs`:

```sh
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/claude-tabs.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Claude tabs
Exec=/usr/bin/python3 "$PWD/simple-claude-tabs/claude_tabs.py"
EOF
```

Delete that file to stop it.

## How it works

Claude Code keeps a small status file for each open session in `~/.claude/sessions`. The strip reads those once a second and never changes them. It makes no network requests. Your labels, links and position are saved in `~/.config/claude-tabs/state.json`.

## Limits

- Tested on XFCE with xfce4-terminal and Claude Code 2.1.358. Other terminals need to set `WINDOWID` for clicking to work.
- Wayland isn't supported.
- The status files aren't a documented interface, so a Claude Code update could break this.
- It finds a tab inside a terminal window by its title, stepping through with `Ctrl+PageDown`. Sessions with identical names in one window can be confused.
- Only sessions on the same computer are shown.

Run the tests with `/usr/bin/python3 test_logic.py`.

This is an unofficial project, not made by Anthropic.
